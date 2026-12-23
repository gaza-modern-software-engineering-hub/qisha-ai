"""v1.18 experiments (research venv). EXPLORATORY, 2013 development cohorts only; the consumed 2014 holdout is never read.
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v118_experiments.py --synthetic     # machinery check, no real data
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v118_experiments.py --freeze        # freeze protocol, configuration, dictionary and code
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v118_experiments.py --real          # refused unless the frozen content is unchanged
Aggregates go to verification/l2/v118/; out-of-fold predictions per learner stay in research-RESTRICTED/v118/."""
import hashlib
import json
import random
import sys
import time
import warnings
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import ParameterGrid
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "oulad"))
import features_v12 as fx  # noqa: E402
import research_v118 as rv  # noqa: E402

warnings.filterwarnings("ignore")
OUT = ROOT / "verification" / "l2" / "v118"
RES = ROOT / "research-RESTRICTED" / "v118"
CONFIG = ROOT / "contracts" / "research-v118-experiments.json"
FREEZE = OUT / "protocol_freeze.json"
FROZEN_FILES = ["ML-handover-v1.18/Revised_Research_Protocol_v1.18.md", "contracts/research-v118-experiments.json", "pipeline/l2/oulad/features_v12.py",
                "pipeline/l2/oulad/activity_state.py", "pipeline/l2/oulad/research_v118.py", "scripts/oulad_v118_experiments.py", "scripts/oulad_v118_snapshots.py",
                "verification/l2/v118/snapshot_manifests_v1.18.json", "verification/l2/v118/feature_dictionary_v1.2.sha256"]


def estimator(name, params, seed):
    if name == "LR":
        return make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(), LogisticRegression(max_iter=5000, **params))
    if name == "DT":
        return make_pipeline(SimpleImputer(strategy="median", add_indicator=True), DecisionTreeClassifier(random_state=seed, **params))
    if name == "RF":
        return make_pipeline(SimpleImputer(strategy="median", add_indicator=True), RandomForestClassifier(random_state=seed, n_jobs=2, max_features="sqrt", **params))
    return HistGradientBoostingClassifier(random_state=seed, early_stopping=False, **params)


def matrix(rows, features):
    return np.array([[np.nan if r["f"][k] is None else r["f"][k] for k in features] for r in rows], dtype=float)


def observed(X):
    return ~np.isnan(X).all(axis=0)


def f1_threshold(p, y):
    order = np.argsort(-p, kind="stable")
    sp, sy = p[order], y[order]
    tp = np.cumsum(sy)
    last = np.r_[sp[1:] != sp[:-1], True]  # only cut between different scores
    f1 = 2 * tp / (np.arange(1, len(y) + 1) + sy.sum())
    return float(sp[last][np.argmax(f1[last])])


def nested(X, y, splits, name, grid, seed):
    """Out-of-fold probabilities and decisions. Parameters and threshold come from inner folds of the outer training rows only."""
    X = X[:, observed(X)]  # a column with no value at all (a week hidden by a delay) carries nothing and breaks some estimators
    prob, flag, chosen = np.zeros(len(y)), np.zeros(len(y), dtype=int), []
    for train, test, pairs in splits:
        best = None
        for params in ParameterGrid(grid):
            inner = np.full(len(y), np.nan)
            for a, b in pairs:
                m = estimator(name, params, seed)
                m.fit(X[a], y[a])
                inner[b] = m.predict_proba(X[b])[:, 1]
            score = average_precision_score(y[train], inner[train])
            if best is None or score > best[0]:
                best = (score, params, inner[train])
        m = estimator(name, best[1], seed)
        m.fit(X[train], y[train])
        prob[test] = m.predict_proba(X[test])[:, 1]
        flag[test] = prob[test] >= f1_threshold(best[2], y[train])
        chosen.append(best[1])
    return prob, flag, chosen


def calibration(p, y):
    z = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6))).reshape(-1, 1)
    m = LogisticRegression(C=1e6, max_iter=5000).fit(z, y)
    return {"joint_intercept": float(m.intercept_[0]), "slope": float(m.coef_[0][0]), "mean_predicted_minus_prevalence": float(p.mean() - y.mean())}


def resamples(learners, n, seed):
    groups = {}
    for i, g in enumerate(learners):
        groups.setdefault(g, []).append(i)
    members = list(groups.values())
    rng = np.random.default_rng(seed)
    return [np.concatenate([members[j] for j in rng.integers(0, len(members), len(members))]) for _ in range(n)]


def interval(values):
    return [float(np.quantile(values, 0.025)), float(np.quantile(values, 0.975))]


def metrics(y, p, flag, boot, budgets):
    tp, fp = int(((flag == 1) & (y == 1)).sum()), int(((flag == 1) & (y == 0)).sum())
    fn, tn = int(((flag == 0) & (y == 1)).sum()), int(((flag == 0) & (y == 0)).sum())
    precision, recall = tp / (tp + fp) if tp + fp else 0.0, tp / (tp + fn) if tp + fn else 0.0
    return {"ap": float(average_precision_score(y, p)), "ap_ci": interval([average_precision_score(y[i], p[i]) for i in boot]),
            "auroc": float(roc_auc_score(y, p)), "brier": float(brier_score_loss(y, p)), "calibration": calibration(p, y),
            "threshold_view": {"precision": precision, "recall": recall, "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
                               "tp": tp, "fp": fp, "fn": fn, "tn": tn, "alert_rate": (tp + fp) / len(y)},
            "budgets": {str(b): rv.at_budget(p.tolist(), y.tolist(), b) for b in budgets}, "coverage": 1.0, "abstention": 0.0}


def paired(y, p, ref, boot):
    d = [average_precision_score(y[i], p[i]) - average_precision_score(y[i], ref[i]) for i in boot]
    return {"ap_difference": float(average_precision_score(y, p) - average_precision_score(y, ref)), "ci": interval(d)}


def features_of(groups):
    return [f for g in groups for f in fx.GROUPS[g]]


def load(season, variant, data):
    if data is not None:
        return data[(season, variant)]
    rows = json.loads((RES / ("snapshot-%s-%s.json" % (season, variant))).read_text(encoding="utf-8"))
    want = json.loads((OUT / "snapshot_manifests_v1.18.json").read_text(encoding="utf-8"))["%s-%s" % (season, variant)]
    lag, policy = variant.split("-", 1)
    got = fx.manifest(fx.config(lag=int(lag[3:]), policy=policy), [(r["key"], r["state"], r["f"]) for r in rows], want["source_sha256"])
    labels = hashlib.sha256("".join("%s:%d;" % (r["key"], r["y"]) for r in rows).encode()).hexdigest()
    if (got["matrix_sha256"], got["config_sha256"], labels) != (want["matrix_sha256"], want["config_sha256"], want["labels_sha256"]):
        raise rv.Refused("snapshot_does_not_match_frozen_manifest:%s-%s" % (season, variant))
    return rows


def run(cfg, out_dir, data=None, keep=None):
    seed, log = cfg["seed"], []
    result = {"label": "SYNTHETIC_MACHINERY_CHECK" if data is not None else "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "holdout_read": False, "seasons": {}}
    for season in cfg["seasons"]:
        rows = load(season, cfg["reference_variant"], data)
        y = np.array([r["y"] for r in rows])
        learners = [r["learner"] for r in rows]
        splits = rv.nested_splits(learners, y.tolist(), cfg["outer_folds"], cfg["inner_folds"], seed)
        boot = resamples(learners, cfg["bootstrap_resamples"], seed)
        base = np.zeros(len(y))
        for train, test, _pairs in splits:
            base[test] = y[train].mean()
        S = result["seasons"][season] = {"n": len(y), "positives": int(y.sum()), "prevalence": float(y.mean()), "experiments": {}, "sensitivity": {}, "transfer": {}}
        S["E0_prevalence"] = {"ap": float(y.mean()), "brier": float(brier_score_loss(y, base))}
        oof = {}
        for ename, groups in cfg["experiments"].items():
            feats = features_of(groups)
            X = matrix(rows, feats)
            for mname, grid in cfg["models"].items():
                t = time.time()
                p, flag, chosen = nested(X, y, splits, mname, grid, seed)
                oof[(ename, mname)] = p
                r = metrics(y, p, flag, boot, cfg["alert_budgets"])
                r.update(n_features=len(feats), all_missing_dropped=[k for k, ok in zip(feats, observed(X)) if not ok], seconds=round(time.time() - t, 1), chosen_parameters=chosen, missing_share=float(np.isnan(X).mean()))
                S["experiments"]["%s|%s" % (ename, mname)] = r
                log.append([season, ename, mname, r["ap"]])
                print(season, ename, mname, "AP %.4f" % r["ap"], flush=True)
        for (ename, mname), p in oof.items():
            r = S["experiments"]["%s|%s" % (ename, mname)]
            r["versus_E1"] = paired(y, p, oof[("E1_historical", mname)], boot)
            r["versus_prevalence_ap"] = r["ap"] - float(y.mean())
        sens = cfg["sensitivity"]
        for variants, experiments in ((sens["variants_activity_lag"], sens["experiments_lag"]), (sens["variants_duplicates"], sens["experiments_duplicates"])):
            for variant in variants:
                vrows = load(season, variant, data)
                keys = {r["key"] for r in vrows}
                common = [i for i, r in enumerate(rows) if r["key"] in keys]  # paired on the enrollments eligible under both
                index = {r["key"]: r for r in vrows}
                aligned = [index[rows[i]["key"]] for i in common]
                yy = y[common]
                gg = [learners[i] for i in common]
                sp = rv.nested_splits(gg, yy.tolist(), cfg["outer_folds"], cfg["inner_folds"], seed)
                for ename in experiments:
                    for mname in sens["models"]:
                        feats = features_of(cfg["experiments"][ename])
                        pv, _f, _c = nested(matrix(aligned, feats), yy, sp, mname, cfg["models"][mname], seed)
                        pr, _f, _c = nested(matrix([rows[i] for i in common], feats), yy, sp, mname, cfg["models"][mname], seed)
                        S["sensitivity"]["%s|%s|%s" % (variant, ename, mname)] = {"n": len(common), "dropped": len(rows) - len(common), "ap": float(average_precision_score(yy, pv)),
                                                                                "reference_ap_same_rows": float(average_precision_score(yy, pr)),
                                                                                "missing_share": float(np.isnan(matrix(aligned, feats)).mean())}
                        print(season, variant, ename, mname, flush=True)
        old = [i for i, r in enumerate(rows) if r.get("in_v116_dev", True)]  # historical cohort of v1.16, for comparison only
        yo, go = y[old], [learners[i] for i in old]
        spo = rv.nested_splits(go, yo.tolist(), cfg["outer_folds"], cfg["inner_folds"], seed)
        for ename in cfg["transfer"]["experiments"]:
            for mname in sens["models"]:
                po, _f, _c = nested(matrix([rows[i] for i in old], features_of(cfg["experiments"][ename])), yo, spo, mname, cfg["models"][mname], seed)
                S["sensitivity"]["v116cohort|%s|%s" % (ename, mname)] = {"n": len(old), "prevalence": float(yo.mean()), "ap": float(average_precision_score(yo, po)),
                                                                       "auroc": float(roc_auc_score(yo, po))}
        modules = sorted({r["module"] for r in rows})
        mod = np.array([r["module"] for r in rows])
        for ename in cfg["transfer"]["experiments"]:
            X = matrix(rows, features_of(cfg["experiments"][ename]))
            for mname in cfg["transfer"]["models"]:
                per = {}
                for m in modules:
                    train, test = np.where(mod != m)[0], np.where(mod == m)[0]
                    held = {learners[i] for i in test}
                    train = [i for i in train if learners[i] not in held]
                    if min(y[test].sum(), (1 - y[test]).sum()) < 10:
                        continue
                    model = estimator(mname, next(iter(ParameterGrid(cfg["models"][mname]))), seed)  # first grid point, fixed in advance
                    keep_cols = observed(X[train])
                    model.fit(X[train][:, keep_cols], y[train])
                    pm = model.predict_proba(X[test][:, keep_cols])[:, 1]
                    per[m] = {"auroc": float(roc_auc_score(y[test], pm)), "ap": float(average_precision_score(y[test], pm)), "prevalence": float(y[test].mean()), "mean_predicted": float(pm.mean())}
                S["transfer"]["leave_one_module_out|%s|%s" % (ename, mname)] = {"modules": per, "mean_auroc": float(np.mean([v["auroc"] for v in per.values()]))}
        if keep is not None:
            keep.mkdir(parents=True, exist_ok=True)
            np.savez(keep / ("oof-%s.npz" % season), y=y, **{"%s__%s" % k: v for k, v in oof.items()})
    if set(cfg["seasons"]) == {"B", "J"}:
        tr, te = load("B", cfg["reference_variant"], data), load("J", cfg["reference_variant"], data)
        held = {r["learner"] for r in te}
        tr = [r for r in tr if r["learner"] not in held]
        result["train_2013B_test_2013J"] = {}
        for ename in cfg["transfer"]["experiments"]:
            feats = features_of(cfg["experiments"][ename])
            for mname in cfg["transfer"]["models"]:
                model = estimator(mname, next(iter(ParameterGrid(cfg["models"][mname]))), seed)
                Xtr = matrix(tr, feats)
                keep_cols = observed(Xtr)
                model.fit(Xtr[:, keep_cols], np.array([r["y"] for r in tr]))
                yy = np.array([r["y"] for r in te])
                p = model.predict_proba(matrix(te, feats)[:, keep_cols])[:, 1]
                result["train_2013B_test_2013J"]["%s|%s" % (ename, mname)] = {"n_train": len(tr), "n_test": len(te), "ap": float(average_precision_score(yy, p)),
                                                                             "auroc": float(roc_auc_score(yy, p)), "prevalence": float(yy.mean()), "mean_predicted": float(p.mean())}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "experiments_v1.18.json").write_bytes((json.dumps(result, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    return result


def synthetic(cfg):
    rng = random.Random(1)
    data = {}
    variants = [cfg["reference_variant"]] + cfg["sensitivity"]["variants_activity_lag"] + cfg["sensitivity"]["variants_duplicates"]
    for season in cfg["seasons"]:
        rows = []
        for i in range(400):
            risk = rng.random()
            f = {k: (None if rng.random() < 0.03 else risk * rng.random() + rng.random()) for k in fx.IDS}
            rows.append({"in_v116_dev": i % 10 != 0, "key": "%s%d" % (season, i), "learner": "%s%d" % (season, i // 1), "module": "M%d" % (i % 3), "y": int(rng.random() < 0.4 * risk), "f": f})
        hidden = ("F1-WK4-DAYS", "F4-WK4-CLICKS", "F3-LATE")  # entirely unknown under a delay, as in the real snapshots
        for v in variants:
            data[(season, v)] = [dict(r, f=dict(r["f"], **{k: None for k in hidden})) for r in rows] if v.startswith("lag14") else rows
    return data


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    mode = sys.argv[1:]
    if mode == ["--synthetic"]:
        small = dict(cfg, bootstrap_resamples=50, models={"LR": {"C": [1.0]}, "HGB": {"learning_rate": [0.1], "max_leaf_nodes": [7], "max_iter": [20]},
                                                        "DT": {"max_depth": [2]}, "RF": {"n_estimators": [10]}})
        run(small, OUT / "synthetic", data=synthetic(small))
    elif mode == ["--freeze"]:
        rv.freeze(ROOT, FROZEN_FILES, FREEZE, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        print("frozen")
    elif mode == ["--real"]:
        rv.require_frozen(ROOT, FROZEN_FILES, FREEZE)
        run(cfg, OUT, keep=RES)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
