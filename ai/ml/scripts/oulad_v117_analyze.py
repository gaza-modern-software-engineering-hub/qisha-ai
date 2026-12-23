"""v1.17 diagnostics, step 2 (research venv: numpy, pandas, scikit-learn). EXPLORATORY, DEVELOPMENT DATA ONLY (2013 learners of the v1.16 development matrices).
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v117_analyze.py
Reads the restricted per-enrollment cache (step 1) and the v1.16 development matrices. Never reads a 2014 row, never touches the consumed holdout, custody or ledger.
Every model fit here is labelled EXPLORATORY: features were listed before looking, nothing is selected or claimed as confirmatory, no threshold is adopted.
Writes aggregate-only outputs (small cells suppressed) to verification/l2/v117/; learner-level tables stay in research-RESTRICTED/v117/."""
import json
import math
import pickle
import sys
import warnings
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "research-RESTRICTED" / "v117"
OUT = ROOT / "verification" / "l2" / "v117"
CUT, MINCELL, SEED = 28, 10, 2026
RNG = np.random.default_rng(SEED)


def jdump(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_bytes((json.dumps(obj, indent=1, sort_keys=True, default=lambda o: o.item() if hasattr(o, "item") else str(o)) + "\n").encode("utf-8"))


def supp(n):
    return n if n >= MINCELL else "<%d" % MINCELL


def load_dev(season):
    d = json.load(open(ROOT / "research-RESTRICTED" / ("season-" + season) / "dev" / "research" / "dev-matrix.json", encoding="utf-8"))
    return pd.DataFrame({"learner": d["learners"], "f_act": [r["F-T01-ACT-DAYS"] for r in d["rows"]], "f_sub": [r["F-T01-SUBMITTED"] for r in d["rows"]], "y": d["y"], "fold": d["folds"]})


def feats(e, W=CUT, lag=0):
    """Features of one enrollment as visible on day W - lag (a record dated d is visible when d + lag <= W)."""
    lim = W - lag
    days = {d: c for d, c in e["days"].items() if d <= lim}
    reg = e["reg"]
    f = {}
    ge = [d for d in days if reg is None or d >= reg]
    f["act_days_ge_reg"], f["act_days_all"] = len(ge), len(days)
    subs = [s for s in e["subs"] if s[1] is not None and s[1] <= lim and s[2] == 0]
    f["submitted"] = len(subs)
    tot = sum(days.values())
    f["clicks_total"] = tot
    pos = {d: c for d, c in days.items() if d >= 1}
    f["clicks_pre"] = sum(c for d, c in days.items() if d < 1)
    wk = [sum(c for d, c in pos.items() if 7 * i < d <= 7 * (i + 1)) for i in range(4)]
    for i in range(4):
        f["clicks_wk%d" % (i + 1)] = wk[i] if lim >= 7 * (i + 1) - 6 else np.nan
    f["active_weeks"] = sum(1 for i in range(4) if wk[i] > 0)
    f["mean_clicks_per_active_day"] = (tot / len(days)) if days else np.nan
    f["sites"] = e["sites"] if lag == 0 else np.nan
    f["types"] = len(e["types"]) if lag == 0 else np.nan
    act_pos = sorted(pos)
    if act_pos:
        gaps = [b - a - 1 for a, b in zip(act_pos, act_pos[1:])] + [act_pos[0] - 1, lim - act_pos[-1]]
        f["max_gap"], f["days_since_last"] = max(gaps), lim - act_pos[-1]
    else:
        f["max_gap"], f["days_since_last"] = np.nan, np.nan
    early, late = wk[0] + wk[1], wk[2] + wk[3]
    f["late_minus_early"] = (late - early) if (early + late) > 0 else np.nan
    f["clicks_cv"] = float(np.std(list(days.values())) / np.mean(list(days.values()))) if len(days) > 1 else np.nan
    f["reg_day"] = reg if reg is not None else np.nan
    f["obs_days"] = (lim - max(reg, 0)) if reg is not None else np.nan
    return f


def assess_feats(e, assessments, lag=0):
    lim = CUT - lag
    due = [i for i, a in assessments.items() if a["module"] == e["module"] and a["date"] is not None and a["date"] <= lim]
    done = {s[0]: s for s in e["subs"] if s[1] is not None and s[1] <= lim and s[2] == 0}
    sd = [done[i] for i in due if i in done]
    f = {"assess_due": len(due), "submitted_due": len(sd)}
    f["sub_rate"] = (len(sd) / len(due)) if due else np.nan
    delays = [done[i][1] - assessments[i]["date"] for i in due if i in done]
    f["ontime"] = sum(1 for x in delays if x <= 0) if due else np.nan
    f["mean_delay"] = (sum(delays) / len(delays)) if delays else np.nan
    sc = [done[i][3] for i in done if done[i][3] is not None]
    f["early_score"] = (sum(sc) / len(sc)) if sc else np.nan
    return f


def build(season):
    agg = pickle.load(open(CACHE / ("agg-%s.pkl" % season), "rb"))
    A = agg["assessments"]
    recs = []
    for k, e in agg["enrollments"].items():
        e["module"] = k[0]
        r = {"module": k[0], "learner": k[2], "key": "%s.%s.%s" % k, "reg": e["reg"], "unreg": e["unreg"], "length": e["length"],
             "fr": (e["info"] or {}).get("final_result")}
        r["y_pipeline"] = 1 if (e["unreg"] is not None and e["unreg"] > CUT) else 0
        r.update(feats(e))
        r.update(assess_feats(e, A))
        recs.append(r)
    return pd.DataFrame(recs), agg


def match_cohort(season, df):
    """Attach the v1.16 development matrix: the cohort is DEFINED by it (learner, F-T01-ACT-DAYS, F-T01-SUBMITTED, label), verified one-to-one."""
    dev = load_dev(season)
    pool = defaultdict(list)
    for i, r in df.iterrows():
        pool[r["learner"]].append(i)
    chosen, miss = [], 0
    for _, d in dev.iterrows():
        cand = pool.get(str(d["learner"]), [])
        hit = None
        for j in cand:
            r = df.loc[j]
            unknown = pd.isna(d["f_act"])  # v1.16 represents "no activity row" as unknown: the rebuild must show zero active days for it
            if (r["y_pipeline"] == d["y"]) and (r["submitted"] == d["f_sub"]) and ((unknown and r["act_days_all"] == 0) or (not unknown and r["act_days_ge_reg"] == d["f_act"])):
                hit = j
                break
        if hit is None:
            for j in cand:  # fall back to the alternative definition of an active day
                r = df.loc[j]
                if r["y_pipeline"] == d["y"] and r["submitted"] == d["f_sub"] and (not pd.isna(d["f_act"])) and r["act_days_all"] == d["f_act"]:
                    hit = j
                    break
        if hit is None:
            miss += 1
            continue
        pool[str(d["learner"])].remove(hit)
        chosen.append((hit, d))
    out = df.loc[[c[0] for c in chosen]].copy().reset_index(drop=True)
    out["fold"] = [int(c[1]["fold"]) for c in chosen]
    out["y"] = [int(c[1]["y"]) for c in chosen]
    out["f_act_v116"] = [c[1]["f_act"] for c in chosen]
    return out, {"dev_rows": int(len(dev)), "matched": int(len(chosen)), "unmatched": int(miss)}


def boot_ci(y, p, groups, fn, n=300):
    ug = np.unique(groups)
    idx = {g: np.where(groups == g)[0] for g in ug}
    vals = []
    for _ in range(n):
        s = RNG.choice(ug, len(ug), replace=True)
        ii = np.concatenate([idx[g] for g in s])
        if y[ii].min() == y[ii].max():
            continue
        vals.append(fn(y[ii], p[ii]))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def models():
    return {"LR": lambda: make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(), LogisticRegression(C=1.0, max_iter=500, random_state=SEED)),
            "HGB": lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=150, min_samples_leaf=40, random_state=SEED),
            "RF": lambda: make_pipeline(SimpleImputer(strategy="median", add_indicator=True), RandomForestClassifier(n_estimators=200, min_samples_leaf=20, n_jobs=1, random_state=SEED)),
            "ET": lambda: make_pipeline(SimpleImputer(strategy="median", add_indicator=True), ExtraTreesClassifier(n_estimators=200, min_samples_leaf=20, n_jobs=1, random_state=SEED))}


def oof(df, cols, mk):
    X, y, fold = df[cols].to_numpy(dtype=float), df["y"].to_numpy(), df["fold"].to_numpy()
    p = np.zeros(len(df))
    for f in sorted(set(fold)):
        tr, va = fold != f, fold == f
        m = mk()
        m.fit(X[tr], y[tr])
        p[va] = m.predict_proba(X[va])[:, 1]
    return p


def main():
    res = {"label": "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "holdout_read": False, "seed": SEED, "min_cell": MINCELL}
    figs = {}
    for season in "BJ":
        df, agg = build(season)
        E = {"%s.%s.%s" % k: v for k, v in agg["enrollments"].items()}
        dev, mrep = match_cohort(season, df)
        S = {"cohort_match": mrep}
        y = dev["y"].to_numpy()
        n = len(dev)
        S["n"], S["positives"], S["prevalence"] = n, int(y.sum()), float(y.mean())
        dev["zero_obs"] = (dev["act_days_ge_reg"] == 0).astype(int)
        S["v116_unknown_act_days"] = int(dev["f_act_v116"].isna().sum())
        S["act_days_zero_in_my_rebuild"] = int(dev["zero_obs"].sum())
        # ---- coverage: does this module-presentation record any activity in the window for other learners?
        cov = dev.groupby("module").apply(lambda g: float((g["act_days_all"] > 0).mean()))
        dev["module_cov"] = dev["module"].map(cov)
        cat = np.where(dev["reg"].isna(), "UNKNOWN", np.where(dev["reg"] > CUT, "NOT_APPLICABLE", np.where(dev["act_days_ge_reg"] > 0, "POSITIVE_OBSERVED_ACTIVITY",
                       np.where(dev["module_cov"] < 0.5, "COVERAGE_UNCERTAIN", "ZERO_OBSERVED_ACTIVITY"))))
        dev["zcat"] = cat
        z = {}
        for c, g in dev.groupby("zcat"):
            z[c] = {"n": supp(len(g)), "share": len(g) / n, "withdrawal_rate": (float(g["y"].mean()) if len(g) >= MINCELL else None)}
        S["activity_semantics"] = z
        S["module_activity_coverage"] = {m: {"n": supp(int((dev["module"] == m).sum())), "share_with_any_activity_rows": float(v)} for m, v in cov.items()}
        # missingness as a predictor (development, descriptive): AP of the indicator alone and AUROC
        ind = dev["zero_obs"].to_numpy()
        S["zero_activity_indicator_alone"] = {"ap": float(average_precision_score(y, ind)), "auroc": float(roc_auc_score(y, ind)), "prevalence": float(y.mean()),
                                              "share_zero": float(ind.mean()), "rate_if_zero": float(y[ind == 1].mean()) if ind.sum() >= MINCELL else None,
                                              "rate_if_active": float(y[ind == 0].mean())}
        # ---- EDA
        S["by_module"] = {m: {"n": supp(len(g)), "prevalence": (float(g["y"].mean()) if len(g) >= MINCELL else None)} for m, g in dev.groupby("module")}
        reg_bins = pd.cut(dev["reg"], [-1000, -90, -30, 0, 28, 10000]).value_counts().sort_index()
        S["registration_day_bins"] = {str(k): supp(int(v)) for k, v in reg_bins.items()}
        late = dev[dev["unreg"].notna() & (dev["y"] == 1)]
        S["withdrawal_day_quartiles_among_positives"] = [float(x) for x in late["unreg"].quantile([0.25, 0.5, 0.75])] if len(late) >= MINCELL else None
        num_cols = ["act_days_ge_reg", "submitted", "clicks_total", "mean_clicks_per_active_day", "sites", "active_weeks", "max_gap", "days_since_last", "late_minus_early",
                    "clicks_cv", "reg_day", "obs_days", "assess_due", "submitted_due", "sub_rate", "ontime", "mean_delay", "early_score"]
        S["feature_summaries"] = {c: {"missing_share": float(dev[c].isna().mean()), "median": float(dev[c].median()) if dev[c].notna().any() else None,
                                      "p90": float(dev[c].quantile(0.9)) if dev[c].notna().any() else None} for c in num_cols}
        S["spearman_with_label"] = {c: (float(dev[[c, "y"]].corr(method="spearman").iloc[0, 1]) if dev[c].notna().sum() > 50 and dev[c].nunique() > 1 else None) for c in num_cols}
        cm = dev[["act_days_ge_reg", "clicks_total", "sites", "active_weeks", "submitted", "submitted_due", "obs_days"]].corr(method="spearman")
        S["redundancy_spearman"] = {a: {b: float(cm.loc[a, b]) for b in cm.columns if a < b and abs(cm.loc[a, b]) >= 0.8} for a in cm.index}
        S["duplicate_sensitivity"] = {"mean_share_of_active_days_with_several_source_rows": float(np.mean([sum(1 for v in E[k]["rows_per_day"].values() if v > 1) / max(1, len(E[k]["rows_per_day"])) for k in dev["key"]]))}
        # ---- exploratory comparison of feature sets (group-isolated folds of v1.16)
        S0 = ["f_act_v116", "submitted"]
        dev["f_act_zero_as_observed"] = dev["act_days_ge_reg"]
        dev["no_activity_flag"] = dev["zero_obs"]
        D13 = ["clicks_total", "mean_clicks_per_active_day", "sites", "types", "active_weeks", "clicks_wk1", "clicks_wk2", "clicks_wk3", "clicks_wk4", "late_minus_early", "max_gap", "days_since_last", "clicks_cv"]
        sets = {"S0_v116_two_features": S0,
                "S1_plus_missingness_semantics": ["f_act_zero_as_observed", "submitted", "no_activity_flag"],
                "S2_plus_engagement": ["f_act_zero_as_observed", "submitted", "no_activity_flag"] + D13,
                "S3_plus_assessment_behaviour": ["f_act_zero_as_observed", "submitted", "no_activity_flag"] + D13 + ["assess_due", "submitted_due", "sub_rate", "ontime", "mean_delay"],
                "S4_plus_registration_exposure": ["f_act_zero_as_observed", "submitted", "no_activity_flag"] + D13 + ["assess_due", "submitted_due", "sub_rate", "ontime", "mean_delay", "reg_day", "obs_days"],
                "S6_S4_plus_early_score_ASSUMPTION": ["f_act_zero_as_observed", "submitted", "no_activity_flag"] + D13 + ["assess_due", "submitted_due", "sub_rate", "ontime", "mean_delay", "reg_day", "obs_days", "early_score"]}
        mod = pd.get_dummies(dev["module"], prefix="mod").astype(float)
        dev = pd.concat([dev, mod], axis=1)
        sets["S5_S4_plus_module_NON_PORTABLE"] = sets["S4_plus_registration_exposure"] + list(mod.columns)
        groups = dev["learner"].to_numpy()
        comp = {}
        for sname, cols in sets.items():
            for mname, mk in models().items():
                p = oof(dev, cols, mk)
                comp["%s|%s" % (sname, mname)] = {"ap": float(average_precision_score(y, p)), "ap_ci": boot_ci(y, p, groups, average_precision_score), "auroc": float(roc_auc_score(y, p)),
                                                  "auroc_ci": boot_ci(y, p, groups, roc_auc_score), "n_features": len(cols)}
                if sname == "S4_plus_registration_exposure" and mname in ("HGB", "LR"):
                    figs.setdefault(season, {})[mname] = p
        S["exploratory_feature_set_comparison"] = {"note": "development out-of-fold on the v1.16 learner-isolated folds; fixed small settings, no tuning; 24 comparisons per season: descriptive, NOT a selection, NOT evidence of external generalisation", "prevalence_ap": float(y.mean()), "results": comp}
        # ---- alert utility on development OOF (calibration of the question: how many learners must be flagged?)
        ref_cols = sets["S0_v116_two_features"]
        rows_u = {}
        for label, cols, mname in (("v116_features_HGB", ref_cols, "HGB"), ("v116_features_LR", ref_cols, "LR"), ("S4_HGB", sets["S4_plus_registration_exposure"], "HGB")):
            p = oof(dev, cols, models()[mname])
            order = np.argsort(-p)
            u = {}
            for k in (0.05, 0.10, 0.20, 0.30):
                kk = max(1, int(round(k * n)))
                top = y[order[:kk]]
                u["top_%d_pct" % int(k * 100)] = {"precision": float(top.mean()), "recall": float(top.sum() / y.sum()), "lift": float(top.mean() / y.mean())}
            f1_best = 0
            thr_best = None
            for t in np.unique(np.quantile(p, np.linspace(0, 0.99, 100))):
                pred = p >= t
                tp = int((pred & (y == 1)).sum())
                if pred.sum() == 0:
                    continue
                prec, rec = tp / pred.sum(), tp / y.sum()
                f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0
                if f1 > f1_best:
                    f1_best, thr_best, share = f1, float(t), float(pred.mean())
            u["f1_optimal_threshold"] = {"f1": f1_best, "alert_share": share, "threshold": thr_best}
            u["flag_everyone_f1"] = float(2 * y.mean() / (1 + y.mean()))
            rows_u[label] = u
        S["alert_utility_development_oof"] = rows_u
        # ---- availability sensitivity remediation: per-season visibility, eligibility, common cohort
        lag_rep = {}
        base_keys = list(dev["key"])
        ag = E
        for lag in (0, 7, 14):
            vis = tot = 0
            for k in base_keys:
                for d in ag[k]["days"]:
                    tot += 1
                    vis += 1 if d + lag <= CUT else 0
            elig = sum(1 for k in base_keys if ag[k]["reg"] is not None and ag[k]["reg"] + lag <= CUT)
            lag_rep["lag_%d" % lag] = {"activity_event_days_in_window": tot, "visible_by_day28": vis, "visible_share": vis / tot if tot else None,
                                       "enrollments_with_registration_visible": elig, "denominator": n}
        S["sensitivity_per_season_visibility"] = {"scope": "development cohort of THIS season only", "lags": lag_rep}
        common = {}
        for lag in (0, 7, 14):
            rows = []
            for k in base_keys:
                e = ag[k]
                e["module"] = k.split(".")[0]
                f = feats(e, lag=lag)
                f.update(assess_feats(e, agg["assessments"], lag=lag))
                rows.append(f)
            F = pd.DataFrame(rows)
            F["f_act"] = F["act_days_ge_reg"]
            F["y"], F["fold"] = y, dev["fold"].to_numpy()
            F["no_activity_flag"] = (F["act_days_ge_reg"] == 0).astype(int)
            F["f_sub"] = F["submitted"]
            for mname in ("LR", "HGB"):
                p = oof(F, ["f_act", "f_sub", "no_activity_flag"], models()[mname])
                common.setdefault("lag_%d" % lag, {})[mname + "_two_features_plus_flag"] = {"ap": float(average_precision_score(y, p)), "ap_ci": boot_ci(y, p, groups, average_precision_score), "n": n}
        S["sensitivity_common_cohort_refit"] = {"note": "the SAME %d enrollments under every lag (common cohort), re-fitted with scikit-learn on features visible at day 28-lag; new v1.17 diagnostic, separate from the v1.16 sensitivity files" % n, "results": common}
        res[season] = S
        dev.drop(columns=[c for c in dev.columns if c.startswith("mod_")]).to_pickle(CACHE / ("dev-table-%s.pkl" % season))
        print(season, "done", n, flush=True)
    jdump("exploratory_diagnostics_v1.17.json", res)
    print("written")


if __name__ == "__main__":
    sys.exit(main())
