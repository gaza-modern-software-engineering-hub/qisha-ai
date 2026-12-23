"""v1.20: turn the frozen result files into the tab-separated tables of the release. Standard library only; no new numbers are computed here.
    python -I -B scripts/v120_tables.py [--synthetic]"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ML-handover-v1.20"


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return "%.4f" % v
    return str(v)


def write(path, header, rows):
    lines = ["\t".join(header)] + ["\t".join(fmt(x) for x in r) for r in rows]
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return len(rows)


def metric_cells(m):
    b = m.get("budgets", {})
    cal = m.get("calibration") or {}
    cells = [m.get("within_ap"), m.get("within_auroc"), m.get("pooled_ap"), (m.get("pooled_ap_ci") or [None, None])[0], (m.get("pooled_ap_ci") or [None, None])[1], m.get("pooled_auroc"), m.get("brier"),
             cal.get("slope"), cal.get("joint_intercept"), m.get("coverage"), m.get("abstention"), m.get("within_lift_at_budget")]
    for k in sorted(b):
        cells += [b[k]["precision"], b[k]["recall"], b[k]["f1"], b[k]["alert_rate"]]
    return cells


METRIC_HEAD = ["within_module_AP", "within_module_AUROC", "pooled_AP", "pooled_AP_CI_low", "pooled_AP_CI_high", "pooled_AUROC", "brier", "calibration_slope", "calibration_intercept", "coverage", "abstention_rate", "within_lift_at_budget"]


def main():
    syn = sys.argv[1:] == ["--synthetic"]
    src = ROOT / "verification" / "l2" / "v120" / ("synthetic" if syn else "") / "oulad_xai_v1.20.json"
    res = json.loads(src.read_text(encoding="utf-8"))
    out = OUT / ("synthetic_tables" if syn else "")
    out.mkdir(parents=True, exist_ok=True)
    budgets = sorted(str(x) for x in json.loads((ROOT / "contracts" / "research-v120-oulad.json").read_text(encoding="utf-8"))["budgets"])
    bhead = []
    for b in budgets:
        bhead += ["precision@%s" % b, "recall@%s" % b, "f1@%s" % b, "alert_rate@%s" % b]
    counts = {}
    # importance
    rows, srows = [], []
    for season, S in sorted(res["seasons"].items()):
        for key, e in sorted(S["explain"].items()):
            if "features" not in e:
                continue
            rep, fset, model = key.split("|")
            for feat, v in sorted(e["features"].items()):
                rows.append([season, rep, fset, model, "feature", feat, v.get("perm_global_mean"), v.get("perm_global_sd_across_folds"), v.get("perm_within_module_mean"), v.get("module_reliance"), v.get("impurity_mean")])
            for gname, v in sorted((e.get("groups") or {}).items()):
                rows.append([season, rep, fset, model, "group", gname, v.get("perm_global_mean"), v.get("perm_global_sd_across_folds"), v.get("perm_within_module_mean"), v.get("module_reliance"), None])
            st = e.get("stability") or {}
            srows.append([season, rep, fset, model, e.get("chosen_C"), json.dumps(st, sort_keys=True)])
    counts["Feature_Importance_and_Stability.tsv"] = write(out / "Feature_Importance_and_Stability.tsv", ["season", "representation", "feature_set", "model", "level", "feature_or_group", "permutation_AP_drop_global", "sd_across_folds", "permutation_AP_drop_within_module", "module_reliance_global_minus_within", "impurity_importance_or_blank"], rows)
    # linear model effects
    lrows = []
    for season, S in sorted(res["seasons"].items()):
        for key, e in sorted(S["explain"].items()):
            if not key.endswith("|LR") or "features" not in e:
                continue
            rep, fset, model = key.split("|")
            for feat, v in sorted(e["features"].items()):
                lrows.append([season, rep, fset, feat, v.get("std_coef_mean"), v.get("std_coef_sd"), v.get("sign_agreement"), v.get("direction_unstable"), v.get("odds_ratio_per_sd"), v.get("prob_change_per_sd"), v.get("linear_shap_mean_abs")])
    counts["Linear_Model_Effects.tsv"] = write(out / "Linear_Model_Effects.tsv", ["season", "representation", "feature_set", "feature", "standardized_coefficient_mean", "sd_across_folds", "sign_agreement_across_folds", "direction_unstable", "odds_ratio_per_SD", "average_probability_change_per_SD", "mean_abs_linear_shapley_logit"], lrows)
    counts["Explanation_Stability_Summary.tsv"] = write(out / "Explanation_Stability_Summary.tsv", ["season", "representation", "feature_set", "model", "chosen_C", "stability_json"], srows)
    # delay
    drows = []
    for season, S in sorted(res["seasons"].items()):
        for key, m in sorted(S["delay"]["results"].items()):
            lag, rep, fset, model = key.split("|")
            d = S["delay"]["degradation"].get(key, {})
            drows.append([season, lag, rep, fset, model, m.get("n_features")] + metric_cells(m) + [d.get("within_ap_loss_vs_lag0"), d.get("pooled_ap_loss_vs_lag0"), (d.get("ci") or [None, None])[0], (d.get("ci") or [None, None])[1], d.get("common_rows")])
    # budgets are appended after the fixed metric cells: fix the header accordingly
    head = ["season", "reporting_delay", "representation", "feature_set", "model", "n_features"] + METRIC_HEAD + bhead + ["within_AP_loss_vs_lag0", "pooled_AP_loss_vs_lag0", "pooled_loss_CI_low", "pooled_loss_CI_high", "aligned_rows"]
    counts["Reporting_Delay_Results.tsv"] = write(out / "Reporting_Delay_Results.tsv", head, drows)
    # missing features
    mrows = []
    for season, S in sorted(res["seasons"].items()):
        for key, m in sorted(S["missing"].items()):
            if "|" not in key:
                mrows.append([season, "", key, json.dumps(m, sort_keys=True)] + [None] * (len(METRIC_HEAD) + 4 * len(budgets)))
                continue
            model, scen = key.split("|", 1)
            mrows.append([season, model, scen, m.get("treatment")] + metric_cells(m))
    counts["Missing_Feature_Robustness.tsv"] = write(out / "Missing_Feature_Robustness.tsv", ["season", "model", "scenario", "treatment"] + METRIC_HEAD + bhead, mrows)
    # data quality
    qrows = []
    for season, S in sorted(res["seasons"].items()):
        for key, v in sorted(S["data_quality"].items()):
            qrows.append([season, key.split("|")[0], key.split("|")[1], v.get("within_ap_trained_and_tested_on_SUM_ALL_ROWS"), v.get("within_ap_tested_on_policy"), v.get("loss"), v.get("mean_abs_score_change"), v.get("rows_present_in_policy_snapshot")])
    counts["Data_Quality_Robustness.tsv"] = write(out / "Data_Quality_Robustness.tsv", ["season", "model", "alternative_row_policy", "within_AP_baseline_policy", "within_AP_on_alternative_policy_same_model", "loss", "mean_abs_score_change", "share_rows_present"], qrows)
    # main results and primary
    rrows = []
    for season, S in sorted(res["seasons"].items()):
        for key, m in sorted(S["cv"]["results"].items()):
            parts = key.split("|")
            rrows.append([season, key] + metric_cells(m))
    counts["Model_Performance_v1.20.tsv"] = write(out / "Model_Performance_v1.20.tsv", ["season", "variant"] + METRIC_HEAD + bhead, rrows)
    prow = []
    for season, S in sorted(res["seasons"].items()):
        for k, v in sorted(S["cv"]["primary"].items()):
            prow.append([season, k, v["a"], v["b"], v["within_ap_difference"], v["ci"][0], v["ci"][1], v["p"], v["holm_p"], v["resamples"]])
        for k, v in sorted(S["cv"]["differences_vs_H"].items()):
            prow.append([season, "secondary:" + k, "", "", v["within_ap_difference"], v["ci"][0], v["ci"][1], v["p"], "", ""])
    counts["Primary_Comparisons_v1.20.tsv"] = write(out / "Primary_Comparisons_v1.20.tsv", ["season", "comparison", "a", "b", "within_AP_difference", "CI_low", "CI_high", "p", "Holm_p_over_four_primary_tests", "resamples"], prow)
    # module identity
    prows = []
    for season, S in sorted(res["seasons"].items()):
        for k, v in sorted(S["cv"]["module_probe_sets"].items()):
            prows.append([season, "feature_set", k, v["balanced_accuracy"], v["chance"]])
        for f, v in sorted(S["cv"]["module_probe_single_feature"].items()):
            for rep in ("raw", "binned"):
                prows.append([season, "single_feature", "%s|%s" % (rep, f), v.get(rep), (1.0 / len(S["cv"]["prevalence_by_module"])) if S["cv"].get("prevalence_by_module") else None])
        for k, v in sorted(S["lomo"].items()):
            prows.append([season, "leave_one_module_out_weighted_AP", k, v.get("weighted_ap"), None])
    counts["Module_Proxy_Table.tsv"] = write(out / "Module_Proxy_Table.tsv", ["season", "kind", "name", "value", "chance_or_blank"], prows)
    # shift and transfer
    trows = []
    for k, v in sorted(res["shift"]["transfer"].items()):
        trows.append([k, v.get("train_rows"), v.get("test_rows"), v.get("within_ap_on_shared_modules"), v.get("pooled_ap")])
    counts["Cross_Season_Transfer.tsv"] = write(out / "Cross_Season_Transfer.tsv", ["transfer", "train_rows", "test_rows", "within_AP_shared_modules", "pooled_AP"], trows)
    frows = [[f, v.get("psi_shared_modules"), v.get("ks_shared_modules"), v.get("missing_rate_B"), v.get("missing_rate_J")] for f, v in sorted(res["shift"]["features"].items())]
    counts["Domain_Shift_Indicators.tsv"] = write(out / "Domain_Shift_Indicators.tsv", ["feature", "PSI_shared_modules", "KS_shared_modules", "missing_rate_B", "missing_rate_J"], frows)
    print(json.dumps(counts, indent=1))
    return 0


def uci_and_skill():
    """UCI 697 and skill tables from their result files (run after those scripts)."""
    n = {}
    u = json.loads((ROOT / "verification" / "l2" / "v120" / "uci697_v1.20.json").read_text(encoding="utf-8"))
    rows = []
    for k, v in sorted(u["sets"].items()):
        s, m = k.split("|")
        b = v["budgets"]
        rows.append([s, m, v["n_raw_features"], v["ap"], v["ap_ci"][0], v["ap_ci"][1], v["auroc"], v.get("brier"), v.get("calibration_slope")] + [x for bb in sorted(b) for x in (b[bb]["precision"], b[bb]["recall"], b[bb]["f1"])])
    for k, v in sorted(u["baselines"].items()):
        rows.append([k, "baseline", "", v["ap"], v["ap_ci"][0], v["ap_ci"][1], v["auroc"], v.get("brier"), v.get("calibration_slope")] + [x for bb in sorted(v["budgets"]) for x in (v["budgets"][bb]["precision"], v["budgets"][bb]["recall"], v["budgets"][bb]["f1"])])
    bh = []
    for b in sorted(u["baselines"]["prevalence"]["budgets"]):
        bh += ["precision@%s" % b, "recall@%s" % b, "f1@%s" % b]
    n["UCI697_Progression_Results.tsv"] = write(OUT / "UCI697_Progression_Results.tsv", ["feature_set", "model", "n_raw_features", "AP", "AP_CI_low", "AP_CI_high", "AUROC", "brier", "calibration_slope"] + bh, rows)
    erows = []
    for k, e in sorted(u["explain"].items()):
        s, m = k.split("|")
        for f, d in sorted(e["perm_drop_mean"].items(), key=lambda x: -x[1]):
            erows.append([s, m, f, d, (e.get("linear_shap_mean_abs_by_raw_feature") or {}).get(f)])
    n["UCI697_Feature_Importance.tsv"] = write(OUT / "UCI697_Feature_Importance.tsv", ["feature_set", "model", "feature", "permutation_AP_drop", "mean_abs_linear_shapley_logit"], erows)
    sk = json.loads((ROOT / "verification" / "l2" / "v120" / "skill_v1.20.json").read_text(encoding="utf-8"))
    srows = []
    for ds in ("d08", "sblar"):
        for name, v in sorted(sk[ds]["skills"].items()):
            if v["status"] != "AVAILABLE":
                srows.append([ds, name, "UNAVAILABLE"] + [None] * 14)
                continue
            gd = [x for kk, x in v.items() if kk.startswith("group_difference")][0]
            c = v["cohort_all"]
            srows.append([ds, name, "AVAILABLE", c["n"], c["mean_gain"], c["ci95_bootstrap"][0], c["ci95_bootstrap"][1], c["standardized_change_dz"], c["improved"], c["declined"], gd["difference"], gd["ci95_bootstrap"][0], gd["ci95_bootstrap"][1],
                          gd["permutation_p"], v["pretest_adjusted"]["adjusted_group_difference_in_post"], (v["normalized_gain"] or {}).get("mean")])
    n["Skill_Gain_Results.tsv"] = write(OUT / "Skill_Gain_Results.tsv", ["dataset", "skill", "status", "pairs", "mean_gain", "CI_low", "CI_high", "standardized_change_dz", "improved", "declined", "group_gain_difference_(experimental-control)", "diff_CI_low", "diff_CI_high",
                                                                          "permutation_p", "pretest_adjusted_difference", "mean_normalized_gain_or_blank"], srows)
    print(json.dumps(n, indent=1))


if __name__ == "__main__":
    if sys.argv[1:] == ["--extra"]:
        uci_and_skill()
        sys.exit(0)
    sys.exit(main())
