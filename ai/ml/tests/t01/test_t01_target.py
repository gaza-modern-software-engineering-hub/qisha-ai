"""ML-040-B: synthetic T01-R day-28 target, eligibility and feature checks (T01-F01..F13). Fictional data only."""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "t01"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "normalize"))
sys.path.insert(0, str(ROOT / "tests" / "data_contract"))
import t01_target as t  # noqa: E402
import pipeline_helpers as h  # noqa: E402
import ingest  # noqa: E402


def e(typ, et, at, grain, value=None, key="e1"):
    return {"enrollment_key": key, "event_type": typ, "event_time": et, "available_time": at, "source_grain_key": grain, "value": value}


def ctx(**kw):
    c = {"clock_verified": True, "horizon_day": 100, "followup_coverage_verified": True, "activity_coverage_verified": True,
         "submission_coverage_verified": True, "label_available_day": 100, "presentation_key": "P1", "learner_key": "L1"}
    c.update(kw)
    return c


REG = e("registration", -3, -3, "reg")
BASE = [REG, e("vle_opportunity", 1, 1, "o1", 1), e("vle_opportunity", 2, 2, "o2", 1), e("vle_activity", 1, 1, "a1", 5)]


class Targets(unittest.TestCase):
    def test_f01_positive_withdrawal_after_cutoff(self):
        r = t.classify("e1", BASE + [e("withdrawal", 40, 40, "w")], ctx())
        self.assertEqual((r["state"], r["label"]), ("ELIGIBLE_POSITIVE", 1))
        self.assertEqual(r["features"]["F-T01-ACT-DAYS"], 1)
        self.assertEqual(r["features"]["F-T01-ACT-EXPOSURE"], "1/2")

    def test_f02_negative_with_coverage(self):
        r = t.classify("e1", BASE, ctx())
        self.assertEqual((r["state"], r["label"]), ("ELIGIBLE_NEGATIVE", 0))

    def test_f03_withdrew_before_cutoff_excluded(self):
        r = t.classify("e1", BASE + [e("withdrawal", 10, 10, "w")], ctx())
        self.assertEqual(r["state"], "EXCLUDED_WITHDREW_BEFORE_CUTOFF")
        self.assertIsNone(r["label"])
        r = t.classify("e1", BASE + [e("withdrawal", 28, 28, "w")], ctx())  # boundary: day 28 itself is not after the cutoff
        self.assertEqual(r["state"], "EXCLUDED_WITHDREW_BEFORE_CUTOFF")
        r = t.classify("e1", BASE + [e("withdrawal", 29, 29, "w")], ctx())
        self.assertEqual(r["state"], "ELIGIBLE_POSITIVE")

    def test_f04_late_reported_withdrawal_only_in_later_version(self):
        ev = BASE + [e("withdrawal", 10, 60, "w")]
        old = t.classify("e1", ev, ctx(), as_of=28)
        self.assertEqual(old, t.classify("e1", BASE, ctx(), as_of=28))  # older snapshot unchanged by the late record
        self.assertEqual(t.classify("e1", ev, ctx(), as_of=59)["state"], "UNKNOWN_LABEL")
        self.assertEqual(t.classify("e1", ev, ctx(), as_of=100)["state"], "EXCLUDED_WITHDREW_BEFORE_CUTOFF")

    def test_f05_registration_availability_unknown(self):
        for reg in (e("registration", -3, None, "reg"), e("registration", None, None, "reg")):
            r = t.classify("e1", [reg] + BASE[1:], ctx())
            self.assertEqual(r["state"], "UNKNOWN_ELIGIBILITY")
            self.assertIsNone(r["label"])
        self.assertEqual(t.classify("e1", BASE[1:], ctx())["state"], "UNKNOWN_ELIGIBILITY")  # no registration
        late = t.classify("e1", [e("registration", -3, 40, "reg")] + BASE[1:], ctx())
        self.assertEqual(late["state"], "UNKNOWN_ELIGIBILITY")
        conflict = t.classify("e1", BASE + [e("registration", 0, 0, "reg2")], ctx())
        self.assertEqual(conflict["reasons"]["eligibility"], "conflicting_registration")

    def test_f06_followup_coverage_unproven(self):
        r = t.classify("e1", BASE, ctx(followup_coverage_verified=False))
        self.assertEqual((r["state"], r["label"]), ("UNKNOWN_LABEL", None))
        # a verified withdrawal is still a label even if coverage is otherwise unproven
        r = t.classify("e1", BASE + [e("withdrawal", 40, 40, "w")], ctx(followup_coverage_verified=False))
        self.assertEqual(r["state"], "ELIGIBLE_POSITIVE")
        self.assertEqual(t.classify("e1", BASE, ctx(clock_verified=False))["state"], "UNKNOWN_ELIGIBILITY")
        self.assertEqual(t.classify("e1", BASE, ctx(horizon_day=None))["state"], "UNKNOWN_ELIGIBILITY")

    def test_f07_post_cutoff_activity_excluded_and_snapshot_stable(self):
        base = t.classify("e1", BASE, ctx())
        late = t.classify("e1", BASE + [e("vle_activity", 5, 30, "a5", 9), e("vle_activity", 40, 40, "a40", 9),
                                        e("assessment_submission", 20, 35, "s1", 1)], ctx())
        self.assertEqual(base["features"], late["features"])  # first visible after cutoff, or event after cutoff: ignored
        self.assertEqual(late["features"]["F-T01-SUBMITTED"], 0)

    def test_unverified_times_make_feature_unknown_not_zero(self):
        r = t.classify("e1", BASE + [e("vle_activity", None, 7, "ax", 0)], ctx())
        self.assertIsNone(r["features"]["F-T01-ACT-DAYS"])
        self.assertIsNone(r["features"]["F-T01-ACT-EXPOSURE"])
        r = t.classify("e1", BASE + [e("vle_activity", 3, 3, "ax", None)], ctx())
        self.assertIsNone(r["features"]["F-T01-ACT-DAYS"])  # missing value is not zero
        r = t.classify("e1", BASE + [e("assessment_submission", None, None, "s", 1)], ctx())
        self.assertIsNone(r["features"]["F-T01-SUBMITTED"])

    def test_zero_only_with_verified_coverage_and_opportunity(self):
        zero = [REG, e("vle_opportunity", 1, 1, "o1", 1), e("vle_activity", 1, 1, "a1", 0)]
        r = t.classify("e1", zero, ctx())
        self.assertEqual(r["features"]["F-T01-ACT-DAYS"], 0)
        self.assertEqual(r["features"]["F-T01-ACT-EXPOSURE"], "0/1")
        self.assertIsNone(t.classify("e1", zero, ctx(activity_coverage_verified=False))["features"]["F-T01-ACT-DAYS"])
        self.assertIsNone(t.classify("e1", [REG], ctx())["features"]["F-T01-ACT-DAYS"])  # no opportunity, no zero
        self.assertIsNone(t.classify("e1", [REG], ctx(submission_coverage_verified=False))["features"]["F-T01-SUBMITTED"])
        self.assertEqual(t.classify("e1", [REG], ctx())["features"]["F-T01-SUBMITTED"], 0)

    def test_f08_f09_forbidden_fields_and_definitions(self):
        for field in ("grade", "score", "final_result", "tenant_id", "intervention_review", "roster", "nlp"):
            with self.subTest(field):
                ev = [dict(REG, **{field: 1})] + BASE[1:]
                self.assertEqual(t.classify("e1", ev, ctx())["state"], "REJECTED_DEFINITION")
                self.assertEqual(t.classify("e1", BASE, dict(ctx(), **{field: 1}))["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", BASE, ctx(target_definition="low_grade"))["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", BASE + [e("exam_due", 5, 5, "d")], ctx())["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", "x", ctx())["state"], "REJECTED_DEFINITION")

    def test_f10_diagnostics_never_enter_features(self):
        for f in t.NEVER_FEATURES + ("F-T01-UNKNOWN",):
            with self.subTest(f):
                self.assertEqual(t.classify("e1", BASE, ctx(), requested=(f,))["state"], "REJECTED_DEFINITION")
        r = t.classify("e1", BASE, ctx())
        self.assertEqual(set(r["features"]), set(t.FEATURES))
        self.assertIn("presentation_key", r["diagnostics"])
        self.assertNotIn("diagnostics", r["features"])

    def test_f11_duplicate_registration_new_transport_quarantined_upstream(self):
        raw = [("enrollment", "f", 0, dict(r, transport_id=tid)) for r, tid in
               ((e("registration", -3, -3, "reg"), "T1"), (e("registration", -3, -3, "reg"), "T2"))]
        clean, quar, _ = ingest.process_enrollment(raw)
        self.assertEqual([q["code"] for q in quar], ["E-GRAIN-DUP-NEW-TRANSPORT"] * 2)
        self.assertEqual(t.classify("e1", clean, ctx())["state"], "UNKNOWN_ELIGIBILITY")  # quarantined: nothing is guessed
        same = t.classify("e1", BASE + [dict(BASE[3])], ctx())  # identical replay adds nothing
        self.assertEqual(same["features"]["F-T01-ACT-DAYS"], 1)

    def test_f12_zero_or_unknown_denominator_gives_no_ratio(self):
        r = t.classify("e1", [REG, e("vle_activity", 1, 1, "a1", 5)], ctx())
        self.assertIsNone(r["features"]["F-T01-ACT-EXPOSURE"])
        self.assertEqual(r["reasons"]["F-T01-ACT-EXPOSURE"], "zero_or_unverified_opportunities")
        r = t.classify("e1", BASE + [e("vle_opportunity", None, 5, "ox", 1)], ctx())
        self.assertIsNone(r["features"]["F-T01-ACT-EXPOSURE"])
        r = t.classify("e1", [REG, e("vle_opportunity", 1, 1, "o1", 1), e("vle_activity", 2, 2, "a2", 1)], ctx())
        self.assertEqual(r["reasons"]["F-T01-ACT-EXPOSURE"], "activity_outside_opportunity_window")

    def test_f13_learner_in_two_presentations_is_flagged_for_split(self):
        evs = [dict(x, enrollment_key=k) for k in ("e1", "e2") for x in BASE]
        out = t.build_cohort(evs, {"e1": ctx(presentation_key="P1"), "e2": ctx(presentation_key="P2")})
        self.assertEqual(out["multi_presentation_learners"], ["L1"])
        out = t.build_cohort(evs + [e("registration", 0, 0, "r", key="zz")], {"e1": ctx(), "e2": ctx(learner_key="L2")})
        self.assertEqual(out["orphan_enrollments"], ["zz"])
        self.assertEqual([r["enrollment_key"] for r in out["rows"]], ["e1", "e2"])

    def test_events_before_registration_not_counted(self):
        r = t.classify("e1", [e("registration", 3, 3, "reg"), e("vle_opportunity", 1, 1, "o1", 1), e("vle_opportunity", 4, 4, "o4", 1),
                              e("vle_activity", 1, 1, "a1", 5), e("vle_activity", 4, 4, "a4", 2)], ctx())
        self.assertEqual(r["features"]["F-T01-ACT-DAYS"], 1)
        self.assertEqual(r["features"]["F-T01-ACT-EXPOSURE"], "1/1")

    def test_submissions_distinct_by_grain_and_clicks_are_not_days(self):
        ev = BASE + [e("assessment_submission", 5, 5, "s1", 1), e("assessment_submission", 5, 5, "s1", 1), e("assessment_submission", 9, 9, "s2", 1)]
        self.assertEqual(t.classify("e1", ev, ctx())["features"]["F-T01-SUBMITTED"], 2)
        many = [REG, e("vle_opportunity", 1, 1, "o1", 1), e("vle_activity", 1, 1, "a1", 500)]
        self.assertEqual(t.classify("e1", many, ctx())["features"]["F-T01-ACT-DAYS"], 1)

    def test_bool_and_bad_as_of_are_refused(self):
        self.assertEqual(t.classify("e1", BASE, ctx(clock_verified="yes"))["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", BASE, ctx(), as_of=5)["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", [dict(REG, event_time=True)] + BASE[1:], ctx())["state"], "REJECTED_DEFINITION")  # malformed timestamp


class DictionaryPin(unittest.TestCase):
    def test_admitted_features_match_dictionary_v1_1(self):
        with open(ROOT / "contracts" / "feature-dictionary.tsv", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh, delimiter="\t"))
        adm = {r["feature_id"] for r in rows if r["matrix_admission"] == "CONDITIONAL_T01_R"}
        never = {r["feature_id"] for r in rows if r["matrix_admission"] != "CONDITIONAL_T01_R"}
        self.assertEqual(adm, set(t.FEATURES))
        self.assertEqual(never, set(t.NEVER_FEATURES))
        self.assertTrue(all(r["dictionary_version"] == "1.1" for r in rows))


class EndToEndWithPipeline(unittest.TestCase):
    def test_pipeline_clean_output_feeds_target_deterministically(self):
        with tempfile.TemporaryDirectory() as d:
            h.make_release(Path(d) / "rel", "enrollment", h.enrollment_positive())
            res = ingest.run(Path(d) / "rel", Path(d) / "out")
            self.assertNotEqual(res["status"], "ABORTED")
            clean = [__import__("json").loads(x) for x in (Path(d) / "out" / res["output_dir"] / "clean.jsonl").read_text("utf-8").splitlines()]
        out1 = t.build_cohort(clean, {"e1": ctx(horizon_day=60, label_available_day=60), "e2": ctx(horizon_day=60, label_available_day=60, learner_key="L2")})
        out2 = t.build_cohort(clean, {"e1": ctx(horizon_day=60, label_available_day=60), "e2": ctx(horizon_day=60, label_available_day=60, learner_key="L2")})
        self.assertEqual(out1, out2)
        r = {x["enrollment_key"]: x for x in out1["rows"]}
        self.assertEqual(r["e1"]["state"], "ELIGIBLE_NEGATIVE")
        self.assertEqual(r["e2"]["features"]["F-T01-ACT-DAYS"], None)  # activity with unverified event_time stays unknown


if __name__ == "__main__":
    unittest.main()
