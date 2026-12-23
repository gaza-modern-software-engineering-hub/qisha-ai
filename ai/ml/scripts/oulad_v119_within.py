"""v1.19 stage 1 (research venv): within-module evaluation with module-neutral features. EXPLORATORY, 2013 development only.
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v119_within.py --synthetic | --freeze | --real"""
import json
import sys
import time
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, balanced_accuracy_score, roc_auc_score
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import GroupKFold, cross_val_predict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import oulad_v118_experiments as ex  # noqa: E402  (nested CV, snapshot loading verified against the manifests)
import research_v118 as rv  # noqa: E402
import within_module as wm  # noqa: E402

OUT = ROOT / "verification" / "l2" / "v119"
CONFIG = ROOT / "contracts" / "research-v119-within.json"
FREEZE = OUT / "protocol_freeze.json"
FROZEN_FILES = ["ML-handover-v1.19/Within_Module_Protocol_v1.19.md", "contracts/research-v119-within.json", "pipeline/l2/oulad/within_module.py",
                "scripts/oulad_v119_within.py", "scripts/oulad_v118_experiments.py", "pipeline/l2/oulad/research_v118.py", "pipeline/l2/oulad/features_v12.py",
                "verification/l2/v118/snapshot_manifests_v1.18.json"]


def matrix(rows, features, ranked):
    if not ranked:
        return ex.matrix(rows, features)
    mod = [r["module"] for r in rows]
    return np.array([wm.rank_within([r["f"][k] for r in rows], mod) for k in features], dtype=float).T


def within(y, p, mod, budget):
    ap, auc, lift = {}, {}, {}
    for m in sorted(set(mod)):
        i = mod == m
        pos = int(y[i].sum())
        if min(pos, int(i.sum()) - pos) < 10:
            continue
        ap[m] = (float(average_precision_score(y[i], p[i])), pos)
        auc[m] = (float(roc_auc_score(y[i], p[i])), pos)
        lift[m] = (rv.at_budget(p[i].tolist(), y[i].tolist(), budget)["lift"], pos)
    return {"ap": wm.weighted_by_positives(ap), "auroc": wm.weighted_by_positives(auc), "lift_at_budget": wm.weighted_by_positives(lift),
            "by_module": {m: {"ap": ap[m][0], "auroc": auc[m][0], "positives": ap[m][1]} for m in ap}}


def weighted_ap(y, p, mod):
    return wm.weighted_by_positives({m: (average_precision_score(y[mod == m], p[mod == m]), int(y[mod == m].sum())) for m in set(mod) if y[mod == m].sum() > 0})


def module_probe(X, mod, learners):
    """How well the module can be guessed from the features (grouped CV, balanced accuracy)."""
    X = np.where(np.isnan(X), -1.0, X)
    pred = cross_val_predict(HistGradientBoostingClassifier(max_iter=60, max_leaf_nodes=15, random_state=0, early_stopping=False), X, mod, cv=GroupKFold(3), groups=learners)
    return {"balanced_accuracy": float(balanced_accuracy_score(mod, pred)), "chance": 1 / len(set(mod))}


def run(cfg, out_dir, data=None):
    seed = cfg["seed"]
    result = {"label": "SYNTHETIC_MACHINERY_CHECK" if data is not None else "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "holdout_read": False, "seasons": {}}
    for season in cfg["seasons"]:
        S = result["seasons"][season] = {}
        for variant in cfg["variants"]:
            rows = ex.load(season, variant, data)
            y = np.array([r["y"] for r in rows])
            mod = np.array([r["module"] for r in rows])
            learners = [r["learner"] for r in rows]
            splits = rv.nested_splits(learners, y.tolist(), cfg["outer_folds"], cfg["inner_folds"], seed)
            V = S[variant] = {"n": len(y), "positives": int(y.sum()), "results": {}, "module_probe": {}}
            oof = {}
            for rep in cfg["representations"]:
                V["module_probe"][rep] = module_probe(matrix(rows, cfg["feature_sets"]["C_combined"], rep != "raw"), mod, learners)
                for sname, feats in cfg["feature_sets"].items():
                    X = matrix(rows, feats, rep != "raw")
                    for mname, grid in cfg["models"].items():
                        p, _flag, _chosen = ex.nested(X, y, splits, mname, grid, seed)
                        oof[(rep, sname, mname)] = p
                        V["results"]["%s|%s|%s" % (rep, sname, mname)] = dict(within(y, p, mod, cfg["budget"]), pooled_ap=float(average_precision_score(y, p)))
                        print(season, variant, rep, sname, mname, "within AP %.4f" % V["results"]["%s|%s|%s" % (rep, sname, mname)]["ap"], flush=True)
            boot = ex.resamples(learners, cfg["bootstrap_resamples"], seed)
            V["differences_vs_H"] = {}
            for (rep, sname, mname), p in oof.items():
                if sname == "H_historical":
                    continue
                base = oof[(rep, "H_historical", mname)]
                d = [weighted_ap(y[i], p[i], mod[i]) - weighted_ap(y[i], base[i], mod[i]) for i in boot]
                V["differences_vs_H"]["%s|%s|%s" % (rep, sname, mname)] = {"within_ap_difference": weighted_ap(y, p, mod) - weighted_ap(y, base, mod), "ci": ex.interval(d)}
    key = "%s|C_combined|%s" % (cfg["primary_representation"], cfg["primary_model"])
    result["criterion_met"] = all(result["seasons"][s][cfg["variants"][0]]["differences_vs_H"][key]["ci"][0] > 0 for s in cfg["seasons"])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "within_module_v1.19.json").write_bytes((json.dumps(result, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    return result


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    mode = sys.argv[1:]
    if mode == ["--synthetic"]:
        small = dict(cfg, bootstrap_resamples=30, models={"LR": {"C": [1.0]}, "HGB": {"learning_rate": [0.1], "max_leaf_nodes": [7], "max_iter": [20]}})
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
