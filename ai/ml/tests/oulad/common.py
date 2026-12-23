import copy
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "oulad"))
sys.path.insert(0, str(ROOT / "tests" / "oulad"))
import adapter as ad  # noqa: E402
import season  # noqa: E402
import workflow as wf  # noqa: E402
import make_synthetic as ms  # noqa: E402

FULL = dict(availability_lag_days=0, clock_assumed=True, activity_coverage_assumed=True, submission_coverage_assumed=True,
            followup_coverage_assumed=True, label_available_lag_days=0, calendar_verified=True)
SUPPORT = {"min_dev_positives": 5, "min_dev_negatives": 5, "min_fold_positives": 1, "min_fold_negatives": 3, "min_holdout_positives": 5, "min_holdout_negatives": 5}


def tmpdir(test):
    d = Path(tempfile.mkdtemp(prefix="qisha_oulad_"))
    test.addCleanup(shutil.rmtree, d, True)
    return d


def synthetic(test, tables=None, **kw):
    d = tmpdir(test)
    ms.write(d / "data", tables)
    return d


def run(test, **over):
    d = synthetic(test)
    kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=11, min_cell=5)
    kw.update(over)
    return d, wf.run(d / "data", d / "work", **kw)


def run_full(test, **over):
    """Custodian-side build including the holdout (tests of the restricted side only)."""
    d = synthetic(test)
    kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=11, min_cell=5)
    kw.update(over)
    return d, wf._run_full(d / "data", d / "work", **kw)


TL = {"fit_day": 250, "lock_day": 300, "eval_day": 700}
MODEL_CONFIG = {"candidate_grid": {"M2-logistic": [{"C": 1.0, "class_weight": None}, {"C": 1.0, "class_weight": "balanced"}],
                                   "M3-tree": [{"max_depth": 2, "min_leaf": 5, "class_weight": "balanced"}]},  # SYNTHETIC_CONFIG, never an operational default
                "rule": {"feature": "F-T01-ACT-DAYS", "op": "<=", "value": 3}, "calibration": "platt", "threshold_rule": "max_f1_on_development_oof",
                "bootstrap": {"dev_resamples": 40, "dev_tail": 0.05, "eval_resamples": 60, "eval_tail": 0.05, "eval_bins": 5, "seed": 4},
                "comparison_criteria": "highest_dev_oof_ap_with_clustered_interval_above_prevalence"}
LOCK_SUPPORT = {"min_dev_positives": 3, "min_dev_negatives": 3, "min_fold_positives": 1, "min_fold_negatives": 1, "min_holdout_positives": 3, "min_holdout_negatives": 3}


def protocol(res, support=None, **kw):
    p = {"mode": "retrospective_portability", "season": "B", "hypothesis_id": "H-SYN-B", "baseline_id": "M0-prevalence", "metrics": ["average_precision", "brier"],
         "threshold_policy": "fixed_on_validation_fold_before_lock", "calibration_set": "validation_fold", "selection_set": "validation_fold",
         "feature_allowlist": list(season.OULAD_FEATURES), "excluded_features": list(season.OULAD_EXCLUDED), "seed": res["design"]["seed"], "timeline": dict(TL),
         "design_sha256": res["design"]["design_sha256"], "support": dict(support or LOCK_SUPPORT), "availability_policy_sha256": "a" * 64,
         "stopping_rules": ["stop_if_support_not_met"], "model_config": copy.deepcopy(MODEL_CONFIG)}
    p.update(kw)
    return p
