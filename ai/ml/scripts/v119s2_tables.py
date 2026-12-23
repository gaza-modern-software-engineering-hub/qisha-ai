"""Builds the stage-2 result tables from the two result files (no new computation). Standard library only.
    python -I -B scripts/v119s2_tables.py <out_dir>"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V = ROOT / "verification" / "l2" / "v119s2"


def r4(x):
    return "" if x is None else ("%.4f" % x if isinstance(x, float) else str(x))


def write(path, rows):
    assert len({len(r) for r in rows}) == 1
    Path(path).write_text("\n".join("\t".join(str(x) for x in r) for r in rows) + "\n", encoding="utf-8", newline="\n")


def main(out):
    out = Path(out)
    ms = [["dataset", "target", "unit_or_task", "window_or_lag", "representation", "feature_set", "model", "within_group_ap", "within_group_auroc", "pooled_auroc", "pooled_ap", "lift_top10pct_within", "baseline_set", "ap_difference_within", "ci_low", "ci_high", "p", "holm_p", "multiplicity_family", "status"]]
    am = [["dataset", "unit_or_task", "window_or_lag", "representation", "feature_set", "model", "within_group_ap", "pooled_ap", "pooled_ap_ci_low", "pooled_ap_ci_high", "pooled_auroc", "brier", "calibration_slope", "precision_at_10pct", "recall_at_10pct", "positives_covered_by_groups", "seconds"]]
    if (V / "oulad_robust_v1.19s2.json").exists():
        r = json.loads((V / "oulad_robust_v1.19s2.json").read_text(encoding="utf-8"))
        prim = r["primary_comparison"]["key"]
        for s, S in r["seasons"].items():
            for lag, L in S.items():
                for k, x in L["results"].items():
                    rep, fs, m = k.split("|")
                    d = L["differences_vs_H"].get(k)
                    if d is None:
                        base = [""] * 6
                    else:
                        isprim = lag == "lag0-SUM_ALL_ROWS" and k == prim
                        dd = L["primary"] if isprim else d
                        base = ["H_historical", r4(dd.get("difference", d["within_ap_difference"])), r4(dd["ci"][0]), r4(dd["ci"][1]), r4(dd["p"]), r4(r["primary_comparison"]["seasons"][s]["holm_p"] if isprim else d.get("holm_p_secondary_family"))]
                    fam = "primary (Holm over 2 seasons)" if d is not None and lag == "lag0-SUM_ALL_ROWS" and k == prim else ("secondary, descriptive" if d is not None else "")
                    ms.append(["OULAD 2013 %s" % s, "T01 withdrawal after the cut-off", s, lag, rep, fs, m, r4(x["ap"]), r4(x["auroc"]), "", r4(x["pooled_ap"])] + [r4(x["lift_at_budget"])] + base + [fam, "EXPLORATORY_DEVELOPMENT"])
    if (V / "upv_v1.19s2.json").exists():
        u = json.loads((V / "upv_v1.19s2.json").read_text(encoding="utf-8"))
        pk = u["primary_comparison"]["key"]
        for t, T in u["tasks"].items():
            win, name = t.split("|")
            for k, x in T["results"].items():
                if k.startswith("SKIPPED"):
                    ms.append(["UPV 2018/2021/2022", "institutional dropout (label A/B, polarity assumed)", name, win, "", k.split("|")[1], "", "", "", "", "", "", "", "", "", "", "", "", "", "NOT_RUN: " + x["reason"]])
                    continue
                rep, fs, m = k.split("|")
                d = T["differences_vs_S"].get(k)
                base = [""] * 6
                fam = ""
                if d is not None:
                    pc = u["primary_comparison"]["tasks"].get("%s|%s" % (win, name))
                    if pc is not None and k == pk:
                        base = [d["baseline"], r4(pc["difference"]), r4(pc["ci"][0]), r4(pc["ci"][1]), r4(pc["within_p"]), r4(pc["holm_p"])]
                        fam = "primary (Holm over 3 within-year tests)"
                    else:
                        base = [d["baseline"], r4(d["within_ap_difference"]), "", "", r4(d["pooled_p"]), r4(d.get("pooled_holm_p_secondary_family"))]
                        fam = "secondary, descriptive (p and Holm are for the POOLED AP difference)"
                ms.append(["UPV %s" % name, "institutional dropout (label A/B, polarity assumed)", name, win, rep, fs, m, r4(x["ap"]), "", r4(x["auroc"]), r4(x["pooled_ap"]), r4(x["lift_at_budget"])] + base + [fam, "EXPLORATORY_SEPARATE_OBJECTIVE"])
                b = x["budgets"].get("0.1", {})
                am.append(["UPV", name, win, rep, fs, m, r4(x["ap"]), r4(x["pooled_ap"]), r4(x["pooled_ap_ci"][0]), r4(x["pooled_ap_ci"][1]), r4(x["auroc"]), r4(x["brier"]), r4(x["calibration"].get("slope")), r4(b.get("precision")), r4(b.get("recall")), r4(x["share_of_positives_in_evaluated_groups"]), x["seconds"]])
    if (V / "oulad_robust_v1.19s2.json").exists():
        for s, S in r["seasons"].items():
            for lag, L in S.items():
                for k, x in L["results"].items():
                    rep, fs, m = k.split("|")
                    am.append(["OULAD", s, lag, rep, fs, m, r4(x["ap"]), r4(x["pooled_ap"]), "", "", "", "", "", "", "", "", x["seconds"]])
    write(out / "Multi_Source_Experiment_Results.tsv", ms)
    write(out / "Advanced_Model_Comparison.tsv", am)
    print("rows", len(ms) - 1, len(am) - 1)


if __name__ == "__main__":
    main(sys.argv[1])
