"""v1.17 model audit: parity of the project's standard-library models M2-M5 against scikit-learn on SYNTHETIC fixtures only (no real data).
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v117_model_parity.py
Exact equality is NOT expected between legitimately different algorithms; the check separates (a) convex M2, which must agree closely, from (b) trees and ensembles,
where ranking quality and calibration summaries are compared and runtime/memory are measured. Edge cases are exercised as well. Output: verification/l2/v117/model_parity_v1.17.json"""
import json
import math
import sys
import time
import tracemalloc
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import models as pm  # noqa: E402

OUT = ROOT / "verification" / "l2" / "v117"
SEED = 2026


def fixture(n, seed, miss=0.12, signal=0.6):
    rng = np.random.default_rng(seed)
    a = rng.poisson(8, n).astype(float)
    b = rng.poisson(1.5, n).astype(float)
    c = rng.normal(0, 1, n)
    z = -1.6 + signal * (-(a - 8) / 4.0) + 0.5 * (-(b - 1.5)) + 0.3 * c
    y = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(int)
    rows = [{"a": (None if rng.random() < miss else float(a[i])), "b": float(b[i]), "c": float(c[i])} for i in range(n)]
    return rows, y


def prep(rows, ytr_n):
    feats = ["a", "b", "c"]
    pre = pm.fit_preprocessor(rows[:ytr_n], feats)
    return pm.transform(pre, rows[:ytr_n]), pm.transform(pre, rows[ytr_n:])


def metrics(y, p):
    return {"ap": float(average_precision_score(y, p)), "auroc": float(roc_auc_score(y, p)), "brier": float(brier_score_loss(y, np.clip(p, 0, 1)))}


def compare(rows, y, ntr, name, params, ref_fn, repeats=1):
    Xtr, Xte = prep(rows, ntr)
    ytr, yte = y[:ntr].tolist(), y[ntr:]
    t0 = time.perf_counter()
    tracemalloc.start()
    m = pm.fit_model(name, Xtr, ytr, params, SEED)
    p = np.array(pm.predict_proba(m, Xte))
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    tp = time.perf_counter() - t0
    refs = []
    for r in range(repeats):
        t1 = time.perf_counter()
        q = ref_fn(r).fit(np.array(Xtr), np.array(ytr)).predict_proba(np.array(Xte))[:, 1]
        refs.append((q, time.perf_counter() - t1))
    q = refs[0][0]
    out = {"project": metrics(yte, p), "reference": metrics(yte, q), "project_seconds": round(tp, 3), "reference_seconds": round(refs[0][1], 4), "project_peak_mb": round(peak / 1e6, 1),
           "spearman_between_scores": float(spearmanr(p, q)[0]), "max_abs_probability_difference": float(np.max(np.abs(p - q))), "mean_abs_probability_difference": float(np.mean(np.abs(p - q))),
           "reference_ap_range_over_%d_seeds" % repeats: [float(min(average_precision_score(yte, r[0]) for r in refs)), float(max(average_precision_score(yte, r[0]) for r in refs))]}
    return out


def main():
    res = {"label": "SYNTHETIC_PARITY_AUDIT", "real_data_used": False, "sklearn": __import__("sklearn").__version__, "numpy": np.__version__, "cases": {}}
    rows, y = fixture(2200, 11)
    ntr = 1500
    for cw in (None, "balanced"):
        for C in (0.1, 1.0, 10.0):
            res["cases"]["M2_C%s_%s" % (C, cw)] = compare(rows, y, ntr, "M2-logistic", {"C": C, "class_weight": cw},
                                                         lambda r, C=C, cw=cw: LogisticRegression(C=C, class_weight=cw, penalty="l2", solver="lbfgs", max_iter=2000, tol=1e-10))
    for depth, leaf, cw in ((2, 50, None), (3, 50, None), (3, 20, "balanced")):
        res["cases"]["M3_d%d_l%d_%s" % (depth, leaf, cw)] = compare(rows, y, ntr, "M3-tree", {"max_depth": depth, "min_leaf": leaf, "class_weight": cw},
                                                                   lambda r, d=depth, l=leaf, cw=cw: DecisionTreeClassifier(max_depth=d, min_samples_leaf=l, class_weight=cw, random_state=SEED))
    res["cases"]["M4_100_d3_l50"] = compare(rows, y, ntr, "M4-forest", {"n_estimators": 100, "max_depth": 3, "min_leaf": 50, "class_weight": None},
                                            lambda r: RandomForestClassifier(n_estimators=100, max_depth=3, min_samples_leaf=50, random_state=SEED + r, n_jobs=1), repeats=5)
    res["cases"]["M5_50_d2_lr0.1_l50"] = compare(rows, y, ntr, "M5-boosting", {"n_estimators": 50, "max_depth": 2, "learning_rate": 0.1, "min_leaf": 50, "class_weight": None},
                                                lambda r: GradientBoostingClassifier(n_estimators=50, max_depth=2, learning_rate=0.1, min_samples_leaf=50, random_state=SEED + r), repeats=3)
    # weak-signal regime similar to the real study (AUROC about 0.58)
    rows2, y2 = fixture(2200, 12, signal=0.12)
    weak = {}
    for nm, prm, mk in (("M2-logistic", {"C": 1.0, "class_weight": "balanced"}, lambda r: LogisticRegression(C=1.0, class_weight="balanced", max_iter=2000)),
                        ("M5-boosting", {"n_estimators": 50, "max_depth": 2, "learning_rate": 0.1, "min_leaf": 50, "class_weight": None}, lambda r: GradientBoostingClassifier(n_estimators=50, max_depth=2, learning_rate=0.1, min_samples_leaf=50, random_state=SEED))):
        weak[nm] = compare(rows2, y2, ntr, nm, prm, mk)
    res["weak_signal_regime"] = weak
    # scaling of runtime with n (M3 depth 3): evidence for the quadratic split search
    sc = {}
    for n in (500, 1000, 2000, 4000):
        r_, y_ = fixture(n + 200, 13)
        Xtr, _ = prep(r_, n)
        t0 = time.perf_counter()
        pm.fit_model("M3-tree", Xtr, y_[:n].tolist(), {"max_depth": 3, "min_leaf": 50, "class_weight": None}, SEED)
        sc[str(n)] = round(time.perf_counter() - t0, 2)
    res["m3_runtime_seconds_by_training_rows"] = sc
    # edge cases
    edge = {}
    for label, make in (("single_class", lambda: ([[0.0, 1.0]] * 20, [0] * 20)), ("constant_feature", lambda: ([[1.0, 1.0]] * 30, [0, 1] * 15)),
                        ("one_row", lambda: ([[1.0, 2.0]], [1]))):
        X_, y_ = make()
        for nm, prm in (("M2-logistic", {"C": 1.0, "class_weight": "balanced"}), ("M3-tree", {"max_depth": 2, "min_leaf": 1, "class_weight": None}),
                        ("M5-boosting", {"n_estimators": 5, "max_depth": 2, "learning_rate": 0.1, "min_leaf": 1, "class_weight": None})):
            try:
                m = pm.fit_model(nm, X_, y_, prm, SEED)
                p = pm.predict_proba(m, X_)
                edge["%s|%s" % (label, nm)] = {"result": "ok", "finite": bool(all(math.isfinite(v) for v in p)), "range": [float(min(p)), float(max(p))]}
            except Exception as err:  # the refusal text is a fixed code, no value
                edge["%s|%s" % (label, nm)] = {"result": "refused_or_error", "type": type(err).__name__, "code": str(err)[:60]}
    res["edge_cases"] = edge
    # determinism: same inputs, same seed -> same output
    Xtr, Xte = prep(rows, ntr)
    a = pm.predict_proba(pm.fit_model("M4-forest", Xtr, y[:ntr].tolist(), {"n_estimators": 20, "max_depth": 3, "min_leaf": 50, "class_weight": None}, SEED), Xte)
    b = pm.predict_proba(pm.fit_model("M4-forest", Xtr, y[:ntr].tolist(), {"n_estimators": 20, "max_depth": 3, "min_leaf": 50, "class_weight": None}, SEED), Xte)
    res["determinism_same_seed_identical"] = a == b
    # platt calibration on a deliberately overconfident score
    pr = np.clip(np.array(pm.predict_proba(pm.fit_model("M2-logistic", Xtr, y[:ntr].tolist(), {"C": 1.0, "class_weight": "balanced"}, SEED), Xte)), 1e-6, 1 - 1e-6)
    cal = pm.fit_platt(pr.tolist(), y[ntr:].tolist())
    q = np.array(pm.apply_calibration(cal, pr.tolist()))
    res["balanced_weights_vs_platt_brier"] = {"uncalibrated_balanced_brier": float(brier_score_loss(y[ntr:], pr)), "after_platt_on_same_rows_brier": float(brier_score_loss(y[ntr:], q)),
                                              "note": "Platt fitted on the evaluation rows here: an upper bound on the improvement, shown only to demonstrate that class weights alone distort probabilities"}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "model_parity_v1.17.json").write_bytes((json.dumps(res, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    print("written")


if __name__ == "__main__":
    sys.exit(main())
