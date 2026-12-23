"""Library-vs-reference numerical comparison for M2 (logistic regression), v1.11. Run INSIDE the research environment (it needs scikit-learn there):
    <research-venv>/python -I -B scripts/run_library_vs_reference.py
Synthetic data only (a fixed seed). Reference = the standard-library implementation in pipeline/l2/training/models.py; library = scikit-learn LogisticRegression
with the same C and class weight. Compared on the SAME rows: |ROC-AUC difference|, |AP difference| and the Spearman rank correlation of the scores.
Tolerances (ENGINEERING-PROPOSED, not an owner decision; the owner/protocol may tighten or loosen them): the two solvers minimise the same convex penalised
log-loss, so scores should agree to optimisation tolerance; 1e-3 on AUC/AP and 0.999 rank correlation are generous enough for different solvers and strict
enough to catch a wrong penalty convention or class-weight convention (which move AUC/AP by >1e-2 on this data). If sklearn is absent the result is NOT_RUN."""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import models as md  # noqa: E402
import research_env as renv  # noqa: E402

TOL = {"max_metric_diff": 1e-3, "min_rank_corr": 0.999}


def data(n=400, seed=11):
    rng = random.Random(seed)
    X, y = [], []
    for _ in range(n):
        a, b = rng.gauss(0, 1), rng.gauss(0, 1)
        z = 0.9 * a - 0.6 * b + rng.gauss(0, 0.8)
        X.append([a, b])
        y.append(1 if z > 0.3 else 0)
    return X, y


def main():
    X, y = data()
    cut = 300
    res = {"scope": "SYNTHETIC_COMPARISON_NOT_A_RESEARCH_RESULT", "tolerances_engineering_proposed": TOL, "cases": []}
    for C, cw in ((1.0, None), (1.0, "balanced"), (0.1, None)):
        m = md.fit_model("M2-logistic", X[:cut], y[:cut], {"C": C, "class_weight": cw}, 1)
        ref = md.predict_proba(m, X[cut:])
        lib = renv.sklearn_logistic_scores(X[:cut], y[:cut], X[cut:], C, cw)
        res["cases"].append(dict({"C": C, "class_weight": cw}, **renv.compare(ref, lib, y[cut:], TOL["max_metric_diff"], TOL["min_rank_corr"])))
    res["status"] = "NOT_RUN" if all(c["status"] == "NOT_RUN" for c in res["cases"]) else ("PASS" if all(c["status"] == "PASS" for c in res["cases"]) else "FAIL")
    res["python"] = sys.version.split()[0]
    print(json.dumps(res, indent=1, sort_keys=True))
    out = ROOT / "verification" / "l2" / "library-vs-reference-v1.11.json"
    out.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return 0 if res["status"] in ("PASS", "NOT_RUN") else 1


if __name__ == "__main__":
    sys.exit(main())
