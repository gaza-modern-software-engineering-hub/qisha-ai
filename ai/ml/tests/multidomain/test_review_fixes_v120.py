"""v1.20: regression tests for the defects found by the technical review (future records, coverage status, fail-open gates, skill scales, source mix, identifiers)."""
import copy
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
for sub in ("canonical", "xai"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
import canon_features as cf  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_readiness as rd  # noqa: E402
import canon_schema as cs  # noqa: E402
import canon_store as st  # noqa: E402
import prediction_response as pr  # noqa: E402
from test_canonical_v120 import CARD, AVAIL, assessment, attend, engage, enrolment, loaded, rec, session, submit  # noqa: E402


def skill(tenant, skill_id, occasion, score, when, instrument="I1", top=10.0):
    return rec(tenant, learner_id="L1", skill_id=skill_id, instrument_id=instrument, instrument_version="1", occasion=occasion, score=score, scale_min=0.0, scale_max=top,
               assessor_basis="single", event_time=when, availability_time=when)


class FutureRecords(unittest.TestCase):
    def test_a_future_record_cannot_change_a_past_snapshot(self):
        base = [("enrollment", enrolment("T1"))]
        with_future = base + [("engagement_event", engage("T1", 50.0))]
        _, a = cf.compute(loaded("T1", base).view("T1"), "L1", "C1", 10.0, ["ONLINE"])
        _, b = cf.compute(loaded("T1", with_future).view("T1"), "L1", "C1", 10.0, ["ONLINE"])
        self.assertEqual(a, b)
        self.assertEqual(a["O-ACTIVE-DAYS"]["state"], "UNAVAILABLE")

    def test_availability_respects_the_cutoff(self):
        s = loaded("T1", [("enrollment", enrolment("T1")), ("training_session", session("T1", "S1", 30.0))])
        early = pf.availability(s.view("T1"), ["FACE_TO_FACE"], 10.0)
        late = pf.availability(s.view("T1"), ["FACE_TO_FACE"], 40.0)
        self.assertIn("no_physical_sessions", early["F-ATTENDANCE-RATE"]["reasons"])
        self.assertNotIn("no_physical_sessions", late["F-ATTENDANCE-RATE"]["reasons"])


class CoverageStatus(unittest.TestCase):
    def test_records_not_observed_are_not_evidence(self):
        bad = engage("T1", 1.0, count=99)
        bad["coverage_status"] = "UNAVAILABLE"
        s = loaded("T1", [("enrollment", enrolment("T1")), ("engagement_event", bad)])
        _, f = cf.compute(s.view("T1"), "L1", "C1", 10.0, ["ONLINE"])
        self.assertNotEqual(f["O-DIGITAL-EVENTS"].get("value"), 99.0)
        self.assertEqual(f["O-DIGITAL-EVENTS"]["state"], "UNAVAILABLE")

    def test_enrolment_declaring_no_engagement_data_blocks_engagement_features(self):
        s = loaded("T1", [("enrollment", enrolment("T1", coverage="UNAVAILABLE")), ("engagement_event", engage("T1", 1.0, count=5))])
        _, f = cf.compute(s.view("T1"), "L1", "C1", 10.0, ["ONLINE"])
        for fid in ("O-ACTIVE-DAYS", "O-ACTIVITY-RECENCY", "O-DIGITAL-EVENTS"):
            self.assertEqual(f[fid]["state"], "UNAVAILABLE", fid)
            self.assertIsNone(f[fid]["value"])


class Gates(unittest.TestCase):
    def test_incomplete_model_card_is_not_eligible(self):
        e = rd.model_eligibility({"target_id": "T01_WITHDRAWAL_AFTER_DAY28", "semantics_status": "RESOLVED", "evaluation": "INSTITUTION_HOLDOUT", "calibration_evidence": True, "rights_cleared": True}, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)
        self.assertFalse(e["eligible"])
        self.assertTrue(any(r.startswith("model_card_incomplete") for r in e["reasons"]))

    def test_unknown_registry_state_and_empty_feature_list_are_refused(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT")
        self.assertFalse(rd.model_eligibility(dict(card, registry_state="WHATEVER"), "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)["eligible"])
        self.assertFalse(rd.model_eligibility(dict(card, registry_state="CANDIDATE", feature_ids=[]), "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)["eligible"])
        self.assertTrue(rd.model_eligibility(dict(card, registry_state="CANDIDATE"), "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)["eligible"])

    def test_inconsistent_eligibility_answer_gives_no_score(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        feats = {"O-ACTIVE-DAYS": {"value": 3.0, "state": "OBSERVED"}}
        for bad in ({"eligible": True, "state": "RESEARCH_ONLY", "reasons": []}, {"eligible": True, "state": "ELIGIBLE", "reasons": ["x"]}, {"eligible": "yes", "state": "ELIGIBLE", "reasons": []}, {}):
            r = pr.prediction_response(card, bad, feats, "d1", score=0.7)
            self.assertIsNone(r["score"], bad)
            self.assertFalse(r["explanation"]["available"], bad)

    def test_eligible_without_a_valid_score_abstains_with_a_reason(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        e = rd.model_eligibility(card, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)
        feats = {"O-ACTIVE-DAYS": {"value": 3.0, "state": "OBSERVED"}}
        for score, reason in ((None, "score_not_supplied"), (float("nan"), "score_not_a_probability"), (1.5, "score_not_a_probability"), (True, "score_not_a_probability")):
            r = pr.prediction_response(card, e, feats, "d1", score=score)
            self.assertIsNone(r["score"])
            self.assertEqual(r["abstention_reason"], reason)
            self.assertFalse(r["explanation"]["available"])


class SkillAndSources(unittest.TestCase):
    def test_gains_on_different_scales_are_not_averaged(self):
        recs = [("skill_assessment", skill("T1", "A", "PRE", 1.0, 1.0, "IA", 5.0)), ("skill_assessment", skill("T1", "A", "POST", 2.0, 9.0, "IA", 5.0)),
                ("skill_assessment", skill("T1", "B", "PRE", 10.0, 1.0, "IB", 100.0)), ("skill_assessment", skill("T1", "B", "POST", 30.0, 9.0, "IB", 100.0))]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 10.0, ["VOCATIONAL"])
        self.assertEqual(f["V-SKILL-GAIN-LATEST"]["state"], "UNAVAILABLE")
        self.assertIsNone(f["V-SKILL-GAIN-LATEST"]["value"])

    def test_post_must_be_later_than_pre(self):
        recs = [("skill_assessment", skill("T1", "A", "PRE", 1.0, 5.0)), ("skill_assessment", skill("T1", "A", "POST", 2.0, 5.0))]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 10.0, ["VOCATIONAL"])
        self.assertEqual(f["V-SKILL-GAIN-LATEST"]["state"], "UNAVAILABLE")

    def test_participation_days_always_names_its_sources(self):
        recs = [("enrollment", enrolment("T1")), ("engagement_event", engage("T1", 1.0)), ("training_session", session("T1", "S1", 2.0)), ("attendance_event", attend("T1", "S1", "PRESENT", 2.0))]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 10.0, ["HYBRID"])
        self.assertEqual(f["C-PARTICIPATION-DAYS"]["value"], 2.0)
        self.assertIn("attendance+engagement", f["C-PARTICIPATION-DAYS"]["note"])

    def test_online_submissions_is_not_an_implicit_zero(self):
        recs = [("enrollment", enrolment("T1")), ("assessment", assessment("T1", "A1", 5.0, delivery="IN_PERSON"))]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 10.0, ["ONLINE"])
        self.assertIn(f["O-ONLINE-SUBMISSIONS"]["state"], ("UNKNOWN", "UNAVAILABLE"))
        self.assertIsNone(f["O-ONLINE-SUBMISSIONS"]["value"])


class Identifiers(unittest.TestCase):
    def test_trailing_newline_is_not_a_valid_id(self):
        r = enrolment("T1")
        r["learner_id"] = "L1\n"
        self.assertIn("invalid:learner_id", cs.validate("enrollment", r))

    def test_snapshot_ids_differ_by_profile_and_stay_short(self):
        s = loaded("T1", [("enrollment", enrolment("T1"))])
        a, _ = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["ONLINE"])
        b, _ = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["UNIVERSITY"])
        self.assertNotEqual(a["snapshot_id"], b["snapshot_id"])
        self.assertLessEqual(len(a["snapshot_id"]), 64)
        store = st.CanonicalStore()
        self.assertEqual(store.ingest("feature_snapshot", a, "T1"), "INGESTED")
        self.assertEqual(store.ingest("feature_snapshot", b, "T1"), "INGESTED")

    def test_stored_records_do_not_alias_the_callers_object(self):
        s = st.CanonicalStore()
        r = enrolment("T1")
        s.ingest("enrollment", r, "T1")
        r["provenance"]["dataset"] = "changed-after-ingest"
        self.assertEqual(s.view("T1").records("enrollment")[0]["provenance"]["dataset"], "synthetic-test")


if __name__ == "__main__":
    unittest.main()
