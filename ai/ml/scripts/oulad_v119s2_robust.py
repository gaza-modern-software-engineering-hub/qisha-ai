"""v1.19 stage 2 (research venv): fold-safe, module-robust evaluation on the OULAD 2013 development data. EXPLORATORY, not confirmatory.
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v119s2_robust.py --synthetic | --freeze | --real
Resolves V119-01..04 of the stage-2 brief: module-proxy measurement, inductive (fold-fitted) versus transductive binning, 0/7/14-day delay, Holm-adjusted comparisons."""
import json
import sys
import time
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score
from sklearn.model_selection import ParameterGrid, ParameterSampler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import oulad_v118_experiments as ex  # noqa: E402  (verified snapshot loading, estimators, bootstrap)
import oulad_v119_within as w  # noqa: E402  (within-module metrics and module probe, frozen in stage 1)
import research_v118 as rv  # noqa: E402
import robust_features as rf  # noqa: E402

OUT = ROOT / "verification" / "l2" / "v119s2"
CONFIG = ROOT / "contracts" / "research-v119s2-oulad.json"
FREEZE = OUT / "protocol_freeze_oulad.json"
PART = OUT / "partial"  # one aggregate file per season and lag: an interrupted run resumes (added in a recorded re-freeze; results do not depend on it)
FROZEN_FILES = ["ML-handover-v1.19-stage2/Revised_Evaluation_Protocol.md", "contracts/research-v119s2-oulad.json", "contracts/research-v119s2-upv.json",
                "pipeline/l2/oulad/robust_features.py", "scripts/oulad_v119s2_robust.py", "scripts/oulad_v119_within.py", "scripts/oulad_v118_experiments.py",
                "pipeline/l2/oulad/research_v118.py", "pipeline/l2/oulad/features_v12.py", "pipeline/l2/oulad/within_module.py", "verification/l2/v118/snapshot_manifests_v1.18.json"]


def wap(y, p, g, minimum=10):
    """Within-group AP weighted by positives over groups with at least `minimum` positives AND negatives: the SAME estimand as w.within (review finding)."""
    parts = {}
    for m in set(g):
        i = g == m
        pos = int(y[i].sum())
        if pos >= minimum and int(i.sum()) - pos >= minimum:
            parts[m] = (average_precision_score(y[i], p[i]), pos)
    return w.wm.weighted_by_positives(parts) if parts else float("nan")


def grids(cfg, seed):
    out = {"LR": [{"C": [c]} for c in cfg["models"]["LR"]["C"]]}
    draws = list(ParameterSampler(cfg["models"]["HGB"]["space"], n_iter=cfg["models"]["HGB"]["draws"], random_state=seed))
    out["HGB"] = [{k: [v] for k, v in d.items()} for d in draws]
    return out


def fold_matrix(X, mod, fit_idx, apply_idx, bins):
    cols = []
    fm = [mod[i] for i in fit_idx]
    am = [mod[i] for i in apply_idx]
    for j in range(X.shape[1]):
        edges = rf.fit_edges([None if np.isnan(v) else float(v) for v in X[fit_idx, j]], fm, bins)
        cols.append(rf.transform([None if np.isnan(v) else float(v) for v in X[apply_idx, j]], am, edges, bins))
    return np.array(cols, dtype=float).T


def nested_binned(X, y, mod, splits, name, grid, seed, transductive, bins):
    prob = np.zeros(len(y))
    for train, test, pairs in splits:
        best = None
        for params in ParameterGrid(grid):
            inner = np.full(len(y), np.nan)
            for a, b in pairs:
                fit = np.concatenate([train, test]) if transductive else np.asarray(a)  # transductive: the whole cohort of the outer fold, no labels
                Xa, Xb = fold_matrix(X, mod, fit, np.asarray(a), bins), fold_matrix(X, mod, fit, np.asarray(b), bins)
                m = ex.estimator(name, params, seed)
                m.fit(Xa, y[a])
                inner[b] = m.predict_proba(Xb)[:, 1]
            score = average_precision_score(y[train], inner[train])
            if best is None or score > best[0]:
                best = (score, params)
        fit = np.concatenate([train, test]) if transductive else np.asarray(train)
        Xt, Xe = fold_matrix(X, mod, fit, np.asarray(train), bins), fold_matrix(X, mod, fit, np.asarray(test), bins)
        m = ex.estimator(name, best[1], seed)
        m.fit(Xt, y[train])
        prob[test] = m.predict_proba(Xe)[:, 1]
    return prob


def full_binned(X, mod, bins):
    return fold_matrix(X, mod, np.arange(len(mod)), np.arange(len(mod)), bins)


def run(cfg, out_dir, data=None):
    seed, bins = cfg["seed"], cfg["bins"]
    G = grids(cfg, seed)
    result = {"label": "SYNTHETIC_MACHINERY_CHECK" if data is not None else "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "holdout_read": False, "seasons": {}}
    for season in cfg["seasons"]:
        S = result["seasons"][season] = {}
        for lag in cfg["lags"]:
            variant = "lag%d-SUM_ALL_ROWS" % lag
            cp = PART / ("oulad-%s-%s-%s.json" % (season, variant, rv.file_sha(FREEZE)[:12] if FREEZE.exists() else "nofreeze"))
            if data is None and cp.exists():
                S[variant] = json.loads(cp.read_text(encoding="utf-8"))
                print("resumed", season, variant, flush=True)
                continue
            rows = ex.load(season, variant, data)
            y = np.array([r["y"] for r in rows])
            mod = [r["module"] for r in rows]
            modarr = np.array(mod)
            learners = [r["learner"] for r in rows]
            splits = rv.nested_splits(learners, y.tolist(), cfg["outer_folds"], cfg["inner_folds"], seed)
            L = S[variant] = {"n": len(y), "positives": int(y.sum()), "results": {}, "module_probe": {}, "differences_vs_H": {}}
            oof = {}
            for rep in cfg["representations_by_lag"][str(lag)]:
                for sname, feats in cfg["feature_sets"].items():
                    X = ex.matrix(rows, feats)
                    if not np.any(~np.isnan(X).all(axis=0)) and sname != "H_historical":
                        continue
                    for mname in cfg["models"]["names"]:
                        t = time.time()
                        if rep == "raw":
                            p = ex.nested(X, y, splits, mname, G[mname], seed)[0]
                        else:
                            p = nested_binned(X, y, mod, splits, mname, G[mname], seed, rep == "binned_transductive", bins)
                        key = "%s|%s|%s" % (rep, sname, mname)
                        oof[key] = p
                        L["results"][key] = dict(w.within(y, p, modarr, cfg["budget"]), pooled_ap=float(average_precision_score(y, p)), seconds=round(time.time() - t, 1))
                        print(season, variant, key, "within AP %.4f" % L["results"][key]["ap"], flush=True)
                if lag == 0:
                    Xc = ex.matrix(rows, cfg["feature_sets"]["C_combined"])
                    Xp = Xc if rep == "raw" else full_binned(Xc, mod, bins)
                    L["module_probe"][rep] = {"matrix": w.module_probe(Xp, modarr, learners)}
                    if rep != "binned_transductive":
                        L["module_probe"][rep]["per_feature"] = {f: w.module_probe(Xp[:, [j]], modarr, learners)["balanced_accuracy"] for j, f in enumerate(cfg["feature_sets"]["C_combined"])}
            boot = ex.resamples(learners, cfg["bootstrap_resamples"], seed)
            for key, p in oof.items():
                rep, sname, mname = key.split("|")
                if sname == "H_historical":
                    continue
                base = oof["%s|H_historical|%s" % (rep, mname)]
                d = [x for x in (wap(y[i], p[i], modarr[i]) - wap(y[i], base[i], modarr[i]) for i in boot) if x == x]
                L["differences_vs_H"][key] = {"within_ap_difference": float(wap(y, p, modarr) - wap(y, base, modarr)), "ci": ex.interval(d), "p": rf.bootstrap_p(d)}
                if lag == 0 and key == cfg["primary_comparison"]["key"]:
                    big = ex.resamples(learners, cfg["primary_resamples"], seed + 99)
                    dd = [x for x in (wap(y[i], p[i], modarr[i]) - wap(y[i], base[i], modarr[i]) for i in big) if x == x]
                    L["primary"] = {"difference": L["differences_vs_H"][key]["within_ap_difference"], "ci": ex.interval(dd), "p": rf.bootstrap_p(dd), "resamples": len(dd)}
            if data is None:
                PART.mkdir(parents=True, exist_ok=True)
                cp.write_text(json.dumps(L, sort_keys=True), encoding="utf-8")
    prim = cfg["primary_comparison"]
    keys = ["%s" % prim["key"]]
    praw = [result["seasons"][s]["lag0-SUM_ALL_ROWS"]["primary"]["p"] for s in cfg["seasons"]]
    padj = rf.holm(praw)
    result["primary_comparison"] = {"key": keys[0], "lag": 0, "seasons": {s: {"p": praw[i], "holm_p": padj[i], "difference": result["seasons"][s]["lag0-SUM_ALL_ROWS"]["primary"]["difference"],
                                                                          "ci": result["seasons"][s]["lag0-SUM_ALL_ROWS"]["primary"]["ci"]} for i, s in enumerate(cfg["seasons"])}}
    sec = [(s, v, k) for s in cfg["seasons"] for v in result["seasons"][s] for k in result["seasons"][s][v]["differences_vs_H"] if not (v == "lag0-SUM_ALL_ROWS" and k == keys[0])]
    sadj = rf.holm([result["seasons"][s][v]["differences_vs_H"][k]["p"] for s, v, k in sec])
    for (s, v, k), a in zip(sec, sadj):
        result["seasons"][s][v]["differences_vs_H"][k]["holm_p_secondary_family"] = a
    result["secondary_family_size"] = len(sec)
    result["primary_criterion_met"] = all(x["holm_p"] < 0.05 and x["ci"][0] > 0 for x in result["primary_comparison"]["seasons"].values())
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "oulad_robust_v1.19s2.json").write_bytes((json.dumps(result, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    return result


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    mode = sys.argv[1:]
    if mode == ["--synthetic"]:
        small = dict(cfg, bootstrap_resamples=30, models=dict(cfg["models"], LR={"C": [1.0]}, HGB=dict(cfg["models"]["HGB"], draws=2, space={"learning_rate": [0.1], "max_leaf_nodes": [7], "max_iter": [20]})))
        full = ex.synthetic(dict(json.loads(ex.CONFIG.read_text(encoding="utf-8")), seasons=cfg["seasons"]))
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
