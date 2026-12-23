"""v1.20 (research venv): explainability, module-proxy, robustness and transfer experiments on the OULAD 2013 development data. EXPLORATORY, not confirmatory.
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v120_xai.py --synthetic | --freeze | --real
Aggregates only are written (no learner-level record). The consumed 2014 holdout is never read. Explanations describe model behaviour, not causes."""
import json
import sys
import time
import warnings
from pathlib import Path

import numpy as np
from scipy.stats import ks_2samp
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import ParameterGrid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "xai"))
import explain as xp  # noqa: E402
import oulad_v118_experiments as ex  # noqa: E402
import oulad_v119_within as w  # noqa: E402
import oulad_v119s2_robust as r2  # noqa: E402
import research_v118 as rv  # noqa: E402
import robust_features as rf  # noqa: E402

warnings.filterwarnings("ignore")
OUT = ROOT / "verification" / "l2" / "v120"
CONFIG = ROOT / "contracts" / "research-v120-oulad.json"
FREEZE = OUT / "protocol_freeze_oulad_xai.json"
PART = OUT / "partial"
FROZEN_FILES = ["ML-handover-v1.20/Revised_Evaluation_Protocol_v1.20.md", "contracts/research-v120-oulad.json", "pipeline/l2/xai/explain.py", "scripts/oulad_v120_xai.py",
                "scripts/oulad_v119s2_robust.py", "scripts/oulad_v119_within.py", "scripts/oulad_v118_experiments.py", "pipeline/l2/oulad/robust_features.py",
                "pipeline/l2/oulad/research_v118.py", "pipeline/l2/oulad/features_v12.py", "pipeline/l2/oulad/within_module.py", "verification/l2/v118/snapshot_manifests_v1.18.json"]
NAN = float("nan")


# ---------------------------------------------------------------- helpers
def apq(y, p):
    return float(average_precision_score(y, p)) if 0 < int(y.sum()) < len(y) else NAN


def wap_safe(y, p, mod):
    v = r2.wap(y, p, mod)
    return float(v)


def prep(X, modl, fit_idx, apply_idx, rep, bins):
    if rep == "raw":
        return X[apply_idx]
    return r2.fold_matrix(X, modl, fit_idx, apply_idx, bins)


def grid_of(cfg, name):
    return list(ParameterGrid(cfg["models"][name]["grid"]))


def run_cv(X, y, modl, splits, name, cfg, rep, keep=False):
    """Nested learner-grouped CV; parameters (logistic C only) chosen on inner folds of the outer TRAINING rows; binning fitted on training rows only."""
    seed, bins = cfg["seed"], cfg["bins"]
    prob, folds = np.zeros(len(y)), []
    grid = grid_of(cfg, name)
    for train, test, pairs in splits:
        train, test = np.asarray(train), np.asarray(test)
        best = grid[0]
        if len(grid) > 1:
            top = None
            for params in grid:
                inner = np.full(len(y), np.nan)
                for a, b in pairs:
                    a, b = np.asarray(a), np.asarray(b)
                    m = ex.estimator(name, params, seed)
                    m.fit(prep(X, modl, a, a, rep, bins), y[a])
                    inner[b] = m.predict_proba(prep(X, modl, a, b, rep, bins))[:, 1]
                s = average_precision_score(y[train], inner[train])
                if top is None or s > top:
                    top, best = s, params
        Xt, Xe = prep(X, modl, train, train, rep, bins), prep(X, modl, train, test, rep, bins)
        m = ex.estimator(name, best, seed)
        m.fit(Xt, y[train])
        prob[test] = m.predict_proba(Xe)[:, 1]
        if keep:
            folds.append({"model": m, "train": train, "test": test, "Xt": Xt, "Xe": Xe, "params": best})
    return prob, folds


def block(y, p, mod, cfg, boot=None, covered=None):
    try:
        wi = w.within(y, p, mod, cfg["budget"])
    except ValueError:
        wi = {"ap": NAN, "auroc": NAN, "lift_at_budget": NAN, "by_module": {}}
    out = {"within_ap": wi["ap"], "within_auroc": wi["auroc"], "within_lift_at_budget": wi["lift_at_budget"], "by_module": wi["by_module"], "pooled_ap": apq(y, p),
           "pooled_auroc": float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else NAN, "budgets": {}}
    if p.min() >= 0 and p.max() <= 1:  # a rule score is a ranking, not a probability: no Brier score or calibration is reported for it
        out["brier"], out["calibration"] = float(brier_score_loss(y, p)), ex.calibration(p, y)
    for b in cfg["budgets"]:
        r = rv.at_budget(p.tolist(), y.tolist(), b)
        pr, rc = r["precision"], r["recall"]
        out["budgets"][str(b)] = {"alert_rate": r["alert_share"], "precision": pr, "recall": rc, "f1": (2 * pr * rc / (pr + rc)) if rc and pr + rc else 0.0}
    if boot is not None:
        out["pooled_ap_ci"] = ex.interval([apq(y[i], p[i]) for i in boot])
    if covered is not None:
        out["coverage"] = float(covered.mean())
        out["abstention"] = float(1 - covered.mean())
        out["pooled_ap_covered"] = apq(y[covered], p[covered]) if covered.sum() else NAN
    return out


def matrix_for(rows, feats):
    X = ex.matrix(rows, feats)
    keep = ex.observed(X)
    return X[:, keep], [f for f, k in zip(feats, keep) if k]


def abstain_mask(rows):
    """Declared research rule: abstain when there is no visible activity row at all (historical active days unknown). Not an institutional policy."""
    return np.array([r["f"]["F-T01-ACT-DAYS"] is not None for r in rows])


def baselines(y, X_hist, modl, splits, names, cfg):
    prev, modprev, rule = np.zeros(len(y)), np.zeros(len(y)), np.zeros(len(y))
    days = X_hist[:, names.index("F-T01-ACT-DAYS")]
    for train, test, _ in splits:
        train, test = np.asarray(train), np.asarray(test)
        prev[test] = y[train].mean()
        mt = np.array(modl)[train]
        for m in set(modl):
            sel = mt == m
            modprev[[i for i in test if modl[i] == m]] = y[train][sel].mean() if sel.any() else y[train].mean()
        med = np.nanmedian(days[train])
        rule[test] = -np.where(np.isnan(days[test]), med, days[test])  # fewer active days = higher risk; unknown is scored neutral, not zero
    return {"prevalence": prev, "module_prevalence": modprev, "rule_fewest_active_days": rule}


# ---------------------------------------------------------------- explanations
def indicator_names(model, names):
    imp = model[0] if hasattr(model, "__getitem__") else None
    if imp is not None and hasattr(imp, "indicator_") and imp.indicator_ is not None:
        return ["MISSING:" + names[i] for i in imp.indicator_.features_]
    return []


def groups_for(cfg, names):
    g = {k: [names.index(c) for c in v if c in names] for k, v in cfg["groups"].items()}
    return {"GROUP:" + k: v for k, v in g.items() if v}


def explain_folds(kind, folds, names, y, modl, cfg, with_sets):
    """Per fold: permutation importance (global and within module) for every column and column group on the HELD-OUT fold, and model-specific attributions."""
    out = {"perm_global": [], "perm_within": [], "coef": [], "shap_mean_abs": [], "ame": [], "impurity": [], "params": []}
    for f in folds:
        m, Xe, test = f["model"], f["Xe"], f["test"]
        ye, me = y[test], [modl[i] for i in test]
        rows = Xe.tolist()

        def predict(R, m=m):
            return m.predict_proba(np.array(R, dtype=float))[:, 1].tolist()
        units = {n: [i] for i, n in enumerate(names)}
        units.update(groups_for(cfg, names))
        out["perm_global"].append(xp.permutation_importance(predict, rows, ye.tolist(), lambda a, b: average_precision_score(a, b), units, cfg["perm_repeats"], cfg["seed"]))
        out["perm_within"].append(xp.permutation_importance(predict, rows, ye.tolist(), lambda a, b: average_precision_score(a, b), units, cfg["perm_repeats"], cfg["seed"], strata=me))
        out["params"].append({k: (v if not isinstance(v, np.generic) else v.item()) for k, v in f["params"].items()})
        if kind == "LR":
            imp, sc, lr = m[0], m[1], m[2]
            labels = names + indicator_names(m, names)
            coef = lr.coef_[0]
            Zt, Ze = sc.transform(imp.transform(f["Xt"])), sc.transform(imp.transform(Xe))
            mean = Zt.mean(axis=0)
            phi = coef * (Ze - mean)
            out["coef"].append({"labels": labels, "std_coef": coef.tolist(), "intercept": float(lr.intercept_[0]), "scale": sc.scale_.tolist(), "C": f["params"]["C"]})
            out["shap_mean_abs"].append(dict(zip(labels, np.abs(phi).mean(axis=0).tolist())))
            out["ame"].append(dict(zip(labels, xp.coefficient_to_probability_effect(coef.tolist(), float(lr.intercept_[0]), Ze.tolist()))))
        if kind == "RF":
            imps = m[1].feature_importances_.tolist()
            out["impurity"].append(dict(zip(names + indicator_names(m, names), imps)))
    return out


def aggregate_explanations(raw, names, cfg):
    units = list(raw["perm_global"][0].keys())
    res = {"features": {}, "groups": {}}
    for u in units:
        g = [f[u]["drop"] for f in raw["perm_global"]]
        v = [f[u]["drop"] for f in raw["perm_within"]]
        rec = {"perm_global_mean": float(np.mean(g)), "perm_global_sd_across_folds": float(np.std(g)), "perm_within_module_mean": float(np.mean(v)),
               "module_reliance": float(np.mean(g) - np.mean(v))}
        (res["groups"] if u.startswith("GROUP:") else res["features"])[u.replace("GROUP:", "")] = rec
    vec_g = [[f[n]["drop"] for n in names] for f in raw["perm_global"]]
    vec_w = [[f[n]["drop"] for n in names] for f in raw["perm_within"]]
    res["stability"] = {"perm_global": xp.stability(vec_g), "perm_within_module": xp.stability(vec_w)}
    if raw["coef"]:
        labels = raw["coef"][0]["labels"]
        allc = [[dict(zip(c["labels"], c["std_coef"])).get(l, 0.0) for l in labels] for c in raw["coef"]]
        ss = xp.sign_stability(allc)
        shap = {l: float(np.mean([f.get(l, 0.0) for f in raw["shap_mean_abs"]])) for l in labels}
        ame = {l: float(np.mean([f.get(l, 0.0) for f in raw["ame"]])) for l in labels}
        for i, l in enumerate(labels):
            tgt = res["features"].setdefault(l, {})
            tgt.update({"std_coef_mean": float(np.mean([r[i] for r in allc])), "std_coef_sd": float(np.std([r[i] for r in allc])), "sign_agreement": ss[i]["agreement"],
                        "direction_unstable": ss[i]["unstable"], "linear_shap_mean_abs": shap[l], "prob_change_per_sd": ame[l],
                        "odds_ratio_per_sd": float(np.exp(np.mean([r[i] for r in allc])))})
        res["stability"]["std_coefficients"] = xp.stability(allc)
        res["stability"]["linear_shap"] = xp.stability([[f.get(l, 0.0) for l in labels] for f in raw["shap_mean_abs"]])
        res["chosen_C"] = [c["C"] for c in raw["coef"]]
        raw_units = [[abs(a / s) for a, s in zip(c["std_coef"], c["scale"])] for c in raw["coef"]]
        std_abs = [[abs(a) for a in c["std_coef"]] for c in raw["coef"]]
        rho = [xp.spearman(a, b) for a, b in zip(raw_units, std_abs)]
        res["scaling_effect"] = {"rank_correlation_standardized_vs_raw_unit_coefficients": float(np.mean([r for r in rho if r is not None])) if any(r is not None for r in rho) else None,
                                 "note": "ranking features by coefficient depends on the unit; standardized coefficients are per one standard deviation"}
    if raw["impurity"]:
        labels = [n for n in names]
        imp_mean = [float(np.mean([f[n] for f in raw["impurity"]])) for n in labels]
        perm_mean = [res["features"][n]["perm_global_mean"] for n in labels]
        res["impurity_vs_permutation"] = {"rank_correlation": xp.spearman(imp_mean, perm_mean), "impurity_mean": dict(zip(labels, imp_mean))}
        for n in labels:
            res["features"][n]["impurity_mean"] = dict(zip(labels, imp_mean))[n]
    return res


def explain_season(rows, y, modl, splits, cfg, season):
    out = {}
    for sname in cfg["explain_sets"]:
        X, names = matrix_for(rows, cfg["feature_sets"][sname])
        for rep in cfg["explain_reps"]:
            for model in ("LR", "RF", "HGB"):
                t = time.time()
                p, folds = run_cv(X, y, modl, splits, model, cfg, rep, keep=True)
                agg = aggregate_explanations(explain_folds(model, folds, names, y, modl, cfg, sname), names, cfg)
                agg["seconds"] = round(time.time() - t, 1)
                out["%s|%s|%s" % (rep, sname, model)] = agg
                print(season, "explain", rep, sname, model, "%.0fs" % agg["seconds"], flush=True)
    X, names = matrix_for(rows, cfg["feature_sets"]["FULL"])
    cols = [[None if np.isnan(v) else float(v) for v in X[:, j]] for j in range(X.shape[1])]
    out["correlated_groups_FULL_raw"] = xp.correlated_groups(cols, names, cfg["corr_threshold"])
    out["rf_impurity_bias_check"] = noise_check(rows, y, modl, splits, cfg)
    return out


def noise_check(rows, y, modl, splits, cfg):
    """Two columns of pure noise (continuous and binary) added to the combined set: impurity importance of a random forest versus held-out permutation importance."""
    X, names = matrix_for(rows, cfg["feature_sets"]["COMB"])
    rng = np.random.default_rng(cfg["seed"])
    X2 = np.column_stack([X, rng.normal(size=len(y)), rng.integers(0, 2, size=len(y)).astype(float)])
    n2 = names + ["NOISE_CONTINUOUS", "NOISE_BINARY"]
    _, folds = run_cv(X2, y, modl, splits, "RF", cfg, "raw", keep=True)
    imp, perm = {n: [] for n in n2[-2:]}, {n: [] for n in n2[-2:]}
    real_imp = []
    for f in folds:
        fi = f["model"][1].feature_importances_
        for k, n in enumerate(n2):
            if n.startswith("NOISE"):
                imp[n].append(float(fi[k]))
        real_imp.append(float(np.mean(fi[:len(names)])))
        rows_e, ye = f["Xe"].tolist(), y[f["test"]].tolist()
        pr = xp.permutation_importance(lambda R, m=f["model"]: m.predict_proba(np.array(R, dtype=float))[:, 1].tolist(), rows_e, ye, lambda a, b: average_precision_score(a, b),
                                       {n: [n2.index(n)] for n in n2[-2:]}, cfg["perm_repeats"], cfg["seed"])
        for n in imp:
            perm[n].append(pr[n]["drop"])
    return {"impurity_mean": {n: float(np.mean(v)) for n, v in imp.items()}, "permutation_drop_mean": {n: float(np.mean(v)) for n, v in perm.items()},
            "mean_impurity_of_real_features": float(np.mean(real_imp)), "columns": n2[-2:]}


# ---------------------------------------------------------------- performance, module proxies
def cv_season(rows, y, modl, modarr, learners, splits, cfg, season):
    boot = ex.resamples(learners, cfg["bootstrap_resamples"], cfg["seed"])
    covered = abstain_mask(rows)
    res, oof = {}, {}
    Xh, nh = matrix_for(rows, cfg["feature_sets"]["H"])
    for k, p in baselines(y, Xh, modl, splits, nh, cfg).items():
        oof["baseline|%s" % k] = p
        res["baseline|%s" % k] = block(y, p, modarr, cfg, boot, covered)
    for sname in cfg["cv_sets"]:
        X, names = matrix_for(rows, cfg["feature_sets"][sname])
        for rep in cfg["cv_reps"]:
            for model in cfg["cv_models"]:
                t = time.time()
                p, _ = run_cv(X, y, modl, splits, model, cfg, rep)
                key = "%s|%s|%s" % (rep, sname, model)
                oof[key] = p
                res[key] = dict(block(y, p, modarr, cfg, boot, covered), seconds=round(time.time() - t, 1), n_features=len(names))
                print(season, key, "within AP %.4f pooled AP %.4f" % (res[key]["within_ap"], res[key]["pooled_ap"]), flush=True)
    diffs = {}
    for key, p in oof.items():
        if key.startswith("baseline") or key.split("|")[1] == "H":
            continue
        rep, sname, model = key.split("|")
        base = oof.get("%s|H|%s" % (rep, model))
        if base is not None:
            d = [x for x in (wap_safe(y[i], p[i], modarr[i]) - wap_safe(y[i], base[i], modarr[i]) for i in boot) if x == x]
            diffs[key + "|minus_H"] = {"within_ap_difference": wap_safe(y, p, modarr) - wap_safe(y, base, modarr), "ci": ex.interval(d), "p": rf.bootstrap_p(d)}
    pc = cfg["primary_comparisons"]
    big = ex.resamples(learners, cfg["primary_resamples"], cfg["seed"] + 99)
    prim = {}
    a, b = pc["P1_full_minus_comb"], pc["P2_hgb_minus_lr"]
    for name, ka, kb in (("P1_full_minus_comb", "%s|%s|%s" % (a["rep"], a["a"], a["model"]), "%s|%s|%s" % (a["rep"], a["b"], a["model"])),
                         ("P2_hgb_minus_lr", "%s|%s|%s" % (b["rep"], b["set"], b["a"]), "%s|%s|%s" % (b["rep"], b["set"], b["b"]))):
        d = [x for x in (wap_safe(y[i], oof[ka][i], modarr[i]) - wap_safe(y[i], oof[kb][i], modarr[i]) for i in big) if x == x]
        prim[name] = {"a": ka, "b": kb, "within_ap_difference": wap_safe(y, oof[ka], modarr) - wap_safe(y, oof[kb], modarr), "ci": ex.interval(d), "p": rf.bootstrap_p(d), "resamples": len(d)}
    # module identity: how well the module can be guessed from each set and each single feature
    probes = {}
    for sname in cfg["cv_sets"]:
        X, names = matrix_for(rows, cfg["feature_sets"][sname])
        for rep in ("raw", "binned"):
            Xp = X if rep == "raw" else r2.full_binned(X, modl, cfg["bins"])
            probes["%s|%s" % (rep, sname)] = w.module_probe(Xp, modarr, learners)
    X, names = matrix_for(rows, cfg["feature_sets"]["FULL"])
    single = {}
    for j, n in enumerate(names):
        single[n] = {"raw": w.module_probe(X[:, [j]], modarr, learners)["balanced_accuracy"], "binned": w.module_probe(r2.full_binned(X[:, [j]], modl, cfg["bins"]), modarr, learners)["balanced_accuracy"]}
    return {"results": res, "differences_vs_H": diffs, "primary": prim, "module_probe_sets": probes, "module_probe_single_feature": single,
            "prevalence_by_module": {m: float(y[modarr == m].mean()) for m in sorted(set(modl))}, "n": len(y), "positives": int(y.sum())}, oof


def lomo(rows, y, modl, modarr, learners, cfg, season):
    """Leave-one-module-out: train on the other modules (learners who also appear in the held-out module are removed from training), score the held-out module."""
    out = {}
    lrn = np.array(learners)
    for sname in cfg["lomo"]["sets"]:
        X, names = matrix_for(rows, cfg["feature_sets"][sname])
        for rep in cfg["lomo"]["reps"]:
            for model in cfg["lomo"]["models"]:
                per = {}
                for m in sorted(set(modl)):
                    test = np.where(modarr == m)[0]
                    if min(int(y[test].sum()), len(test) - int(y[test].sum())) < cfg["lomo"]["min_per_class"]:
                        continue
                    train = np.where((modarr != m) & ~np.isin(lrn, lrn[test]))[0]
                    fit = np.concatenate([train, test]) if rep == "binned_testcohort" else train
                    Xt = X[train] if rep == "raw" else r2.fold_matrix(X, modl, fit, train, cfg["bins"])
                    Xe = X[test] if rep == "raw" else r2.fold_matrix(X, modl, fit, test, cfg["bins"])
                    params = {"C": 1.0} if model == "LR" else grid_of(cfg, model)[0]
                    est = ex.estimator(model, params, cfg["seed"])
                    est.fit(Xt, y[train])
                    pe = est.predict_proba(Xe)[:, 1]
                    per[m] = (apq(y[test], pe), int(y[test].sum()))
                out["%s|%s|%s" % (rep, sname, model)] = {"by_module": {m: {"ap": a, "positives": n} for m, (a, n) in per.items()}, "weighted_ap": w.wm.weighted_by_positives(per) if per else NAN}
    print(season, "lomo done", flush=True)
    return out


# ---------------------------------------------------------------- delay, missing features, data quality
def delay_season(season, cfg, data, learners_ref):
    d = cfg["delay"]
    by_lag = {lag: ex.load(season, "lag%d-SUM_ALL_ROWS" % lag, data) for lag in d["lags"]}
    keys = set.intersection(*[{r["key"] for r in rows} for rows in by_lag.values()])
    aligned = {lag: sorted([r for r in rows if r["key"] in keys], key=lambda r: r["key"]) for lag, rows in by_lag.items()}
    ref = aligned[d["lags"][0]]
    y = np.array([r["y"] for r in ref])
    modl = [r["module"] for r in ref]
    modarr = np.array(modl)
    learners = [r["learner"] for r in ref]
    splits = rv.nested_splits(learners, y.tolist(), cfg["outer_folds"], cfg["inner_folds"], cfg["seed"])
    boot = ex.resamples(learners, cfg["bootstrap_resamples"], cfg["seed"])
    res, oof = {}, {}
    for lag in d["lags"]:
        covered = abstain_mask(aligned[lag])
        for sname in d["sets"]:
            X, names = matrix_for(aligned[lag], cfg["feature_sets"][sname])
            for rep in d["reps"]:
                for model in d["models"]:
                    p, _ = run_cv(X, y, modl, splits, model, cfg, rep)
                    key = "lag%d|%s|%s|%s" % (lag, rep, sname, model)
                    oof[key] = p
                    res[key] = dict(block(y, p, modarr, cfg, boot, covered), n_features=len(names))
                    print(season, "delay", key, "within AP %.4f" % res[key]["within_ap"], flush=True)
    deg = {}
    for key, p in oof.items():
        lag, rep, sname, model = key.split("|")
        if lag == "lag0":
            continue
        base = oof["lag0|%s|%s|%s" % (rep, sname, model)]
        dd = [x for x in (wap_safe(y[i], base[i], modarr[i]) - wap_safe(y[i], p[i], modarr[i]) for i in boot) if x == x]
        deg[key] = {"within_ap_loss_vs_lag0": wap_safe(y, base, modarr) - wap_safe(y, p, modarr), "ci": ex.interval(dd),
                    "pooled_ap_loss_vs_lag0": apq(y, base) - apq(y, p), "common_rows": len(y)}
    return {"results": res, "degradation": deg, "common_rows": len(y)}


def missing_season(rows, y, modl, modarr, splits, cfg, season):
    mcfg = cfg["missing"]
    X, names = matrix_for(rows, cfg["feature_sets"][mcfg["set"]])
    lms = [names.index(c) for c in cfg["lms_columns"] if c in names]
    ass = [names.index(c) for c in cfg["assessment_columns"] if c in names]
    rng = np.random.default_rng(cfg["seed"] + 7)
    partial = rng.random(len(y)) < mcfg["fraction"]
    scen = {"complete_data": (None, None, None), "assessment_missing_all": (ass, None, "nan"), "lms_missing_all": (lms, None, "nan"),
            "lms_missing_partial_rows": (lms, partial, "nan"), "assessment_missing_partial_rows": (ass, partial, "nan"),
            "assessment_zero_filled_WRONG": (ass, None, "zero"), "lms_zero_filled_WRONG": (lms, None, "zero")}
    out = {}
    for model in mcfg["models"]:
        _, folds = run_cv(X, y, modl, splits, model, cfg, "raw", keep=True)
        for sname, (cols, rowmask, how) in scen.items():
            p = np.zeros(len(y))
            cov = np.ones(len(y), dtype=bool)
            a_idx = names.index("F-T01-ACT-DAYS") if "F-T01-ACT-DAYS" in names else None
            for f in folds:
                Xe = f["Xe"].copy()
                if cols:
                    sel = np.ones(len(f["test"]), dtype=bool) if rowmask is None else rowmask[f["test"]]
                    for c in cols:
                        Xe[sel, c] = np.nan if how == "nan" else 0.0
                p[f["test"]] = f["model"].predict_proba(Xe)[:, 1]
                if a_idx is not None:
                    cov[f["test"]] = ~np.isnan(Xe[:, a_idx])  # the declared abstention rule: no visible activity value -> abstain
            out["%s|%s" % (model, sname)] = dict(block(y, p, modarr, cfg, None, cov), scenario=sname, treatment=how)
            print(season, "missing", model, sname, "within AP %.4f" % out["%s|%s" % (model, sname)]["within_ap"], flush=True)
    out["attendance_missing"] = {"status": "NOT_APPLICABLE", "reason": "OULAD has no attendance records; physical attendance is never equated with LMS activity"}
    return out


def quality_season(rows, y, modl, modarr, splits, cfg, season, data):
    q = cfg["data_quality"]
    X, names = matrix_for(rows, cfg["feature_sets"][q["set"]])
    out = {}
    alt = {pol: {r["key"]: r for r in ex.load(season, "lag0-" + pol, data)} for pol in q["policies"]}
    for model in q["models"]:
        _, folds = run_cv(X, y, modl, splits, model, cfg, "raw", keep=True)
        for pol in q["policies"]:
            p = np.full(len(y), np.nan)
            for f in folds:
                Xe = f["Xe"].copy()
                for k, i in enumerate(f["test"]):
                    a = alt[pol].get(rows[i]["key"])
                    if a is not None:
                        Xe[k] = [np.nan if a["f"][n] is None else a["f"][n] for n in names]
                p[f["test"]] = f["model"].predict_proba(Xe)[:, 1]
            base = np.zeros(len(y))
            for f in folds:
                base[f["test"]] = f["model"].predict_proba(f["Xe"])[:, 1]
            same = float(np.mean([alt[pol].get(r["key"]) is not None for r in rows]))
            out["%s|%s" % (model, pol)] = {"within_ap_trained_and_tested_on_SUM_ALL_ROWS": wap_safe(y, base, modarr), "within_ap_tested_on_policy": wap_safe(y, p, modarr),
                                          "loss": wap_safe(y, base, modarr) - wap_safe(y, p, modarr), "rows_present_in_policy_snapshot": same,
                                          "mean_abs_score_change": float(np.mean(np.abs(p - base)))}
    return out


# ---------------------------------------------------------------- shift between seasons
def psi(ref, cur, bins, eps):
    ref, cur = ref[~np.isnan(ref)], cur[~np.isnan(cur)]
    if len(ref) < 20 or len(cur) < 20 or len(np.unique(ref)) < 2:
        return None
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    a = np.histogram(ref, edges)[0] / len(ref) + eps
    b = np.histogram(cur, edges)[0] / len(cur) + eps
    return float(np.sum((b - a) * np.log(b / a)))


def shift(rows_by_season, cfg, results):
    seasons = cfg["seasons"]
    if len(seasons) < 2:
        return {}
    A, B = seasons
    ra, rb = rows_by_season[A], rows_by_season[B]
    ya, yb = np.array([r["y"] for r in ra]), np.array([r["y"] for r in rb])
    ma, mb = np.array([r["module"] for r in ra]), np.array([r["module"] for r in rb])
    shared = sorted(set(ma) & set(mb))
    out = {"shared_modules": shared, "prevalence": {A: float(ya.mean()), B: float(yb.mean())},
           "prevalence_shared_modules": {m: {A: float(ya[ma == m].mean()), B: float(yb[mb == m].mean())} for m in shared}, "features": {}, "transfer": {}}
    X_a, names = matrix_for(ra + rb, cfg["feature_sets"]["FULL"])
    Xa, Xb = X_a[:len(ra)], X_a[len(ra):]
    for j, n in enumerate(names):
        sa, sb = np.array([m in shared for m in ma]), np.array([m in shared for m in mb])
        a, b = Xa[sa, j], Xb[sb, j]
        pa, pb = a[~np.isnan(a)], b[~np.isnan(b)]
        out["features"][n] = {"psi_shared_modules": psi(a, b, cfg["drift"]["bins"], cfg["drift"]["epsilon"]), "ks_shared_modules": float(ks_2samp(pa, pb).statistic) if len(pa) > 5 and len(pb) > 5 else None,
                              "missing_rate_%s" % A: float(np.isnan(a).mean()), "missing_rate_%s" % B: float(np.isnan(b).mean())}
    allrows = ra + rb
    yy = np.concatenate([ya, yb])
    modall = [r["module"] for r in allrows]
    la, lb = np.array([r["learner"] for r in ra]), np.array([r["learner"] for r in rb])
    lall = np.concatenate([la, lb])
    season_of = np.array([A] * len(ra) + [B] * len(rb))
    for sname in ("COMB", "BEH", "FULL"):
        X, _ = matrix_for(allrows, cfg["feature_sets"][sname])
        for src, dst in ((A, B), (B, A)):
            test = np.where((season_of == dst) & np.isin(np.array(modall), shared))[0]
            train = np.where((season_of == src) & ~np.isin(lall, lall[test]))[0]
            for rep in ("raw", "binned_testcohort"):
                fit = np.concatenate([train, test]) if rep == "binned_testcohort" else train
                Xt = X[train] if rep == "raw" else r2.fold_matrix(X, modall, fit, train, cfg["bins"])
                Xe = X[test] if rep == "raw" else r2.fold_matrix(X, modall, fit, test, cfg["bins"])
                for model in ("LR", "HGB"):
                    est = ex.estimator(model, {"C": 1.0} if model == "LR" else grid_of(cfg, model)[0], cfg["seed"])
                    est.fit(Xt, yy[train])
                    pe = est.predict_proba(Xe)[:, 1]
                    try:
                        wi = w.within(yy[test], pe, np.array(modall)[test], cfg["budget"])["ap"]
                    except ValueError:
                        wi = NAN
                    cv_same = results[dst]["cv"]["results"].get("%s|%s|%s" % ("raw" if rep == "raw" else "binned_inductive", sname, model), {}).get("by_module", {})
                    out["transfer"]["%s_to_%s|%s|%s|%s" % (src, dst, rep, sname, model)] = {"within_ap_on_shared_modules": wi, "pooled_ap": apq(yy[test], pe), "train_rows": int(len(train)),
                                                                                         "test_rows": int(len(test)), "cv_within_ap_by_module_same_season": {m: cv_same[m]["ap"] for m in cv_same if m in shared}}
    print("shift done", flush=True)
    return out


# ---------------------------------------------------------------- orchestration
def run(cfg, out_dir, data=None):
    result = {"label": "SYNTHETIC_MACHINERY_CHECK" if data is not None else "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "holdout_read": False, "seasons": {}, "causal_claims": False}
    rows_by = {}
    tag = rv.file_sha(FREEZE)[:12] if FREEZE.exists() else "nofreeze"

    def cached(name, fn):
        path = PART / ("%s-%s.json" % (name, tag))
        if data is None and path.exists():
            print("resumed", name, flush=True)
            return json.loads(path.read_text(encoding="utf-8"))
        value = fn()
        if data is None:
            PART.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
        return value
    for season in cfg["seasons"]:
        rows = ex.load(season, cfg["variant"], data)
        rows_by[season] = rows
        y = np.array([r["y"] for r in rows])
        modl = [r["module"] for r in rows]
        modarr = np.array(modl)
        learners = [r["learner"] for r in rows]
        splits = rv.nested_splits(learners, y.tolist(), cfg["outer_folds"], cfg["inner_folds"], cfg["seed"])
        S = result["seasons"][season] = {}
        cvr = {}

        def do_cv():
            r, oof = cv_season(rows, y, modl, modarr, learners, splits, cfg, season)
            cvr["oof"] = oof
            return r
        S["cv"] = cached("cv-%s" % season, do_cv)
        S["explain"] = cached("explain-%s" % season, lambda: explain_season(rows, y, modl, splits, cfg, season))
        S["lomo"] = cached("lomo-%s" % season, lambda: lomo(rows, y, modl, modarr, learners, cfg, season))
        S["delay"] = cached("delay-%s" % season, lambda: delay_season(season, cfg, data, learners))
        S["missing"] = cached("missing-%s" % season, lambda: missing_season(rows, y, modl, modarr, splits, cfg, season))
        S["data_quality"] = cached("quality-%s" % season, lambda: quality_season(rows, y, modl, modarr, splits, cfg, season, data))
    result["shift"] = cached("shift", lambda: shift(rows_by, cfg, result["seasons"]))
    ps = [result["seasons"][s]["cv"]["primary"][n]["p"] for n in ("P1_full_minus_comb", "P2_hgb_minus_lr") for s in cfg["seasons"]]
    adj = rf.holm(ps)
    k = 0
    for n in ("P1_full_minus_comb", "P2_hgb_minus_lr"):
        for s in cfg["seasons"]:
            result["seasons"][s]["cv"]["primary"][n]["holm_p"] = adj[k]
            k += 1
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "oulad_xai_v1.20.json").write_bytes((json.dumps(result, indent=1, sort_keys=True, default=lambda o: o.item() if hasattr(o, "item") else str(o)) + "\n").encode("utf-8"))
    return result


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    mode = sys.argv[1:]
    if mode == ["--synthetic"]:
        small = dict(cfg, bootstrap_resamples=20, primary_resamples=30, perm_repeats=1, models={"LR": {"grid": {"C": [1.0]}}, "HGB": {"grid": {"learning_rate": [0.1], "max_leaf_nodes": [7], "max_iter": [15]}},
                                                                                        "RF": {"grid": {"n_estimators": [10], "max_depth": [3]}}},
                     cv_sets=["H", "COMB", "FULL", "STRUCT"], explain_sets=["COMB"], explain_reps=["raw"], lomo=dict(cfg["lomo"], sets=["COMB"], min_per_class=5),
                     delay=dict(cfg["delay"], sets=["H", "COMB"], reps=["raw"]))
        base = ex.synthetic(dict(json.loads(ex.CONFIG.read_text(encoding="utf-8")), seasons=cfg["seasons"]))
        full = dict(base)
        for season in cfg["seasons"]:
            for v in ("lag0-SUM_ALL_ROWS", "lag7-SUM_ALL_ROWS", "lag14-SUM_ALL_ROWS", "lag0-DROP_EXACT_DUPLICATES", "lag0-MAX_PER_SITE_DAY"):
                full[(season, v)] = base[(season, "lag14-SUM_ALL_ROWS")] if v.startswith("lag14") else base[(season, "lag0-SUM_ALL_ROWS")]
        run(small, OUT / "synthetic", data=full)
    elif mode == ["--freeze"]:
        rv.freeze(ROOT, FROZEN_FILES, FREEZE, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        print("frozen")
    elif mode == ["--real"]:
        rv.require_frozen(ROOT, FROZEN_FILES, FREEZE)
        run(cfg, OUT)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
