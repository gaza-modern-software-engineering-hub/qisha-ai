"""Executable SYNTHETIC demonstration of the full research entry point (prepare -> lock -> develop -> evaluate). Output is labelled synthetic and is
never a research result. Run:  python -I -B tests/oulad/demo_synthetic_research.py <empty output dir>"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "pipeline" / "l2" / "oulad"))
import make_synthetic as ms  # noqa: E402
import research_run as rr  # noqa: E402
from common import FULL, LOCK_SUPPORT, MODEL_CONFIG, TL  # noqa: E402

SYN_RUN = {"evidence": {}, "ctx": {"dataset_id": "SYNTHETIC-OULAD", "dataset_version": "s1"}, "request": {"mode": "SYNTHETIC_TEST"}}


def config(out):
    out = Path(out)
    return {"data_dir": str(out / "data"), "work_dir": str(out / "dev"), "custody_root": str(out / "custody"), "calendar": ms.CALENDAR, "policy": FULL, "season_code": "B",
            "k_folds": 3, "seed": 11, "min_cell": 3, "data_kind": "SYNTHETIC", "run": SYN_RUN, "protocol": str(out / "protocol.json"), "support": LOCK_SUPPORT,
            "holdout_declaration": {"analyst": "analyst-A", "controller": "controller-B"}, "lock": {"day": 300, "recorded_on": "2027-01-05"},
            "freeze": {"frozen_on": "2027-01-10"}, "evaluate": {"evaluated_on": "2027-01-12"}}


def main(out, ledger_root=None, before_evaluate=None):
    out = Path(out)
    ms.write(out / "data", ms.build(per=140, pool=900))
    cfg = config(out)
    if ledger_root is not None:
        cfg["ledger_root"] = str(ledger_root)
    info = rr.stage_prepare(cfg)
    import copy
    prot = {"mode": "retrospective_portability", "season": "B", "hypothesis_id": "H-SYN-B", "baseline_id": "M0-prevalence", "metrics": ["average_precision", "brier"],
            "threshold_policy": "fixed_on_validation_fold_before_lock", "calibration_set": "validation_fold", "selection_set": "validation_fold",
            "feature_allowlist": ["F-T01-ACT-DAYS", "F-T01-SUBMITTED"], "excluded_features": ["F-T01-REG-DAY", "F-T01-ACT-OPP", "F-T01-CTX", "F-T01-GRADE", "F-T01-ACT-EXPOSURE"],
            "seed": 11, "timeline": dict(TL), "design_sha256": info["design_sha256"], "support": LOCK_SUPPORT, "availability_policy_sha256": info["policy_sha256"],
            "stopping_rules": ["stop_if_support_not_met"], "model_config": copy.deepcopy(MODEL_CONFIG)}
    (out / "protocol.json").write_text(json.dumps(prot), encoding="utf-8")
    rr.stage_partition(cfg)
    lock = rr.stage_lock(cfg)
    dev = rr.stage_develop(cfg)
    if before_evaluate is not None:
        before_evaluate(cfg)
    rep = rr.stage_evaluate(cfg) if dev["selected"] else None
    print(json.dumps({"label": "SYNTHETIC_DEMONSTRATION_NOT_A_RESEARCH_RESULT", "lock_sha256": lock["lock_sha256"], "selected": dev["selected"],
                      "holdout": None if rep is None else {"average_precision": rep["average_precision"], "n": rep["n"], "single_use": rep["evaluation"]["single_use"]}}, sort_keys=True))
    try:
        rr.stage_evaluate(cfg)
    except Exception as e:
        print("second evaluation refused:", e)


if __name__ == "__main__":
    main(sys.argv[1])
