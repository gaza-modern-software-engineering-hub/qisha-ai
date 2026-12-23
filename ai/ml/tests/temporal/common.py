import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for sub in ("t01", "snapshot", "partition"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
import snapshot as sn  # noqa: E402
import partition as pt  # noqa: E402
import t01_target as t  # noqa: E402

SCHEMA_BYTES = (ROOT / "contracts" / "research-input.schema.json").read_bytes()
OUTCOME_BYTES = (ROOT / "contracts" / "t01" / "OutcomeSpec.md").read_bytes()
DICT_BYTES = (ROOT / "contracts" / "feature-dictionary.tsv").read_bytes()
RIGHTS = {"source_id": "SYN-SRC-1", "version": "v1", "purpose": "l2_pipeline_test", "action": "research_use", "rights_version": "RV-1",
          "authorizing_party": "SYN-PARTY", "decision": "SYNTHETIC_ONLY"}


def ev(key, typ, et, at, grain, value=None):
    return {"enrollment_key": key, "event_type": typ, "event_time": et, "available_time": at, "source_grain_key": grain, "value": value}


def ctx(learner="L1", pres="P1", **kw):
    c = {"clock_verified": True, "horizon_day": 100, "followup_coverage_verified": True, "activity_coverage_verified": True,
         "submission_coverage_verified": True, "label_available_day": 100, "presentation_key": pres, "learner_key": learner}
    c.update(kw)
    return c


def enrollment(key, wd=None, act=5):
    out = [ev(key, "registration", -3, -3, "reg"), ev(key, "vle_opportunity", 1, 1, "o1", 1), ev(key, "vle_opportunity", 2, 2, "o2", 1),
           ev(key, "vle_activity", 1, 1, "a1", act), ev(key, "assessment_submission", 4, 4, "s1", 1)]
    if wd is not None:
        out.append(ev(key, "withdrawal", wd, wd, "w"))
    return out


CAL = {"P1": {"origin": 0, "horizon_day": 100, "label_available_day": 100}, "P2": {"origin": 200, "horizon_day": 100, "label_available_day": 100},
       "P3": {"origin": 400, "horizon_day": 100, "label_available_day": 100}, "P4": {"origin": 600, "horizon_day": 100, "label_available_day": 100}}
TIMELINE = {"fit_day": 350, "lock_day": 550, "eval_day": 750}


def bound(events, contexts, cal=CAL, rights=RIGHTS, **kw):
    return sn.bind_inputs(schema=kw.get("schema", SCHEMA_BYTES), outcomespec=kw.get("outcomespec", OUTCOME_BYTES),
                          dictionary=kw.get("dictionary", DICT_BYTES), events=events, contexts=contexts, calendar=cal, rights=rights,
                          dataset_version=kw.get("dataset_version", "SYN-v1"), environment_label="ENV-1", seed=7, taint=kw.get("taint"))
