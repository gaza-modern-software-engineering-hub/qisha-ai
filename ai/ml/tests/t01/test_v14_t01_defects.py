"""v1.4 Task 2: regression tests for independently reproduced ML-040-B defects, plus the four-stage separation."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "t01"))
import t01_target as t  # noqa: E402

REGISTRATION = {"enrollment_key": "e1", "event_type": "registration", "event_time": -3, "available_time": -3, "source_grain_key": "reg", "value": None}


def e(typ, et, at, grain, value=None, **kw):
    d = {"enrollment_key": "e1", "event_type": typ, "event_time": et, "available_time": at, "source_grain_key": grain, "value": value}
    d.update(kw)
    return d


def ctx(**kw):
    c = {"clock_verified": True, "horizon_day": 100, "followup_coverage_verified": True, "activity_coverage_verified": True,
         "submission_coverage_verified": True, "label_available_day": 100, "presentation_key": "P1", "learner_key": "L1"}
    c.update(kw)
    return c


BASE = [REGISTRATION, e("vle_opportunity", 1, 1, "o1", 1), e("vle_opportunity", 2, 2, "o2", 1), e("vle_activity", 1, 1, "a1", 5),
        e("assessment_submission", 4, 4, "s1", 1)]


def frozen(events, **kw):
    return t.classify("e1", events, ctx(**kw), as_of=t.CUTOFF)


class FutureAndUnverifiedEventsDoNotRewriteTheSnapshot(unittest.TestCase):
    def test_future_events_with_unknown_availability_do_not_change_earlier_features(self):
        before = frozen(BASE)
        for ev in (e("vle_activity", 40, None, "af", 9), e("vle_opportunity", 40, None, "of", 1), e("assessment_submission", 60, None, "sf", 1),
                   e("vle_activity", None, 40, "ag", 9), e("vle_activity", 29, None, "ah", 9)):
            with self.subTest(ev["event_type"] + str(ev["event_time"])):
                self.assertEqual(frozen(BASE + [ev]), before)

    def test_unverified_availability_inside_the_window_still_makes_the_value_unknown(self):
        r = frozen(BASE + [e("vle_activity", 5, None, "ax", 9)])
        self.assertIsNone(r["features"]["F-T01-ACT-DAYS"])  # could have been known at the cutoff: stays unknown, never defaulted
        self.assertIsNone(r["features"]["F-T01-ACT-EXPOSURE"])
        r = frozen(BASE + [e("vle_activity", None, None, "ax", 9)])
        self.assertIsNone(r["features"]["F-T01-ACT-DAYS"])


class LateRegistrationsAndWithdrawalsDoNotRewriteTheFrozenCohort(unittest.TestCase):
    def test_late_conflicting_registration_leaves_the_frozen_cohort_unchanged(self):
        before = frozen(BASE)
        late = e("registration", 0, 60, "reg2")
        unverified = e("registration", 2, None, "reg3")
        self.assertEqual(frozen(BASE + [late]), before)
        self.assertEqual(frozen(BASE + [unverified]), before)
        later_version = t.classify("e1", BASE + [late], ctx(), as_of=100)  # a later version sees the conflict
        self.assertEqual((later_version["state"], later_version["reasons"]["eligibility"]), ("UNKNOWN_ELIGIBILITY", "conflicting_registration"))

    def test_registration_with_unverified_availability_is_not_knowledge(self):
        r = frozen([e("registration", -3, None, "reg")] + BASE[1:])
        self.assertEqual(r["state"], "UNKNOWN_ELIGIBILITY")
        self.assertEqual(r["reasons"]["eligibility"], "registration_absent_or_unverified")

    def test_unverified_or_late_withdrawal_never_changes_cutoff_cohort_or_features(self):
        before = frozen(BASE)
        for wd in (e("withdrawal", 10, None, "w"), e("withdrawal", 40, None, "w"), e("withdrawal", 10, 70, "w"), e("withdrawal", None, None, "w")):
            with self.subTest(str(wd["event_time"]) + str(wd["available_time"])):
                self.assertEqual(frozen(BASE + [wd]), before)
                final = t.classify("e1", BASE + [wd], ctx())
                if final["state"] != "EXCLUDED_WITHDREW_BEFORE_CUTOFF":
                    self.assertEqual(final["features"], before["features"])  # features never read withdrawals

    def test_unverified_withdrawal_yields_unknown_label_never_a_negative(self):
        for wd in (e("withdrawal", 40, None, "w"), e("withdrawal", 10, None, "w"), e("withdrawal", None, None, "w")):
            r = t.classify("e1", BASE + [wd], ctx())
            self.assertEqual(r["state"], "UNKNOWN_LABEL", wd)
            self.assertEqual(r["reasons"]["label"], "withdrawal_availability_unverified")
        r = t.classify("e1", BASE + [e("withdrawal", 10, 70, "w")], ctx(), as_of=100)  # verified late report: later version excludes
        self.assertEqual(r["state"], "EXCLUDED_WITHDREW_BEFORE_CUTOFF")
        r = t.classify("e1", BASE + [e("withdrawal", 40, 200, "w")], ctx())  # first visible after the knowledge day: not known yet
        self.assertEqual(r["state"], "ELIGIBLE_NEGATIVE")

    def test_withdrawal_with_known_availability_but_unknown_time_blocks_eligibility_at_that_version(self):
        r = t.classify("e1", BASE + [e("withdrawal", None, 20, "w")], ctx(), as_of=28)
        self.assertEqual(r["state"], "UNKNOWN_ELIGIBILITY")
        self.assertEqual(r["reasons"]["eligibility"], "withdrawal_time_unverified")


class OpportunityDenominator(unittest.TestCase):
    def test_zero_or_unknown_opportunity_never_becomes_a_denominator(self):
        zero = [REGISTRATION, e("vle_opportunity", 1, 1, "o1", 0), e("vle_activity", 1, 1, "a1", 3)]
        r = frozen(zero)
        self.assertIsNone(r["features"]["F-T01-ACT-EXPOSURE"])
        self.assertEqual(r["reasons"]["F-T01-ACT-EXPOSURE"], "zero_or_unverified_opportunities")
        unknown = [REGISTRATION, e("vle_opportunity", 1, 1, "o1", None), e("vle_activity", 1, 1, "a1", 3)]
        r = frozen(unknown)
        self.assertIsNone(r["features"]["F-T01-ACT-EXPOSURE"])
        self.assertEqual(r["reasons"]["F-T01-ACT-EXPOSURE"], "unknown_input")
        mixed = BASE + [e("vle_opportunity", 3, 3, "o3", None)]
        self.assertIsNone(frozen(mixed)["features"]["F-T01-ACT-EXPOSURE"])
        self.assertEqual(frozen(BASE)["features"]["F-T01-ACT-EXPOSURE"], "1/2")

    def test_activity_zero_needs_a_positive_verified_opportunity(self):
        for opp in (e("vle_opportunity", 1, 1, "o1", 0), e("vle_opportunity", 1, 1, "o1", None)):
            r = frozen([REGISTRATION, opp, e("vle_activity", 1, 1, "a1", 0)])
            self.assertIsNone(r["features"]["F-T01-ACT-DAYS"])
        r = frozen([REGISTRATION, e("vle_opportunity", 1, 1, "o1", 2), e("vle_activity", 1, 1, "a1", 0)])
        self.assertEqual((r["features"]["F-T01-ACT-DAYS"], r["features"]["F-T01-ACT-EXPOSURE"]), (0, "0/1"))


class UnverifiedCoverageStaysUnknown(unittest.TestCase):
    def test_flags_that_are_false_or_missing_give_unknown_even_with_positive_counts(self):
        self.assertIsNone(frozen(BASE, activity_coverage_verified=False)["features"]["F-T01-ACT-DAYS"])
        self.assertIsNone(frozen(BASE, activity_coverage_verified=False)["features"]["F-T01-ACT-EXPOSURE"])
        self.assertIsNone(frozen(BASE, submission_coverage_verified=False)["features"]["F-T01-SUBMITTED"])
        c = ctx()
        del c["activity_coverage_verified"], c["submission_coverage_verified"]
        r = t.classify("e1", BASE, c, as_of=28)
        self.assertEqual((r["features"]["F-T01-ACT-DAYS"], r["features"]["F-T01-SUBMITTED"]), (None, None))
        self.assertEqual(frozen(BASE)["features"], {"F-T01-ACT-DAYS": 1, "F-T01-ACT-EXPOSURE": "1/2", "F-T01-SUBMITTED": 1})


class MalformedInputsRejected(unittest.TestCase):
    def rejected(self, events=None, c=None, **kw):
        r = t.classify("e1", BASE + (events or []) if events is not None else BASE, c or ctx(**kw), as_of=28)
        self.assertEqual(r["state"], "REJECTED_DEFINITION", r)
        self.assertEqual(set(r["reasons"]), {"definition"})
        return r["reasons"]["definition"]

    def test_inconsistent_types_keys_timestamps_and_values(self):
        bad_events = [
            e("exam_due", 5, 5, "d"), dict(e("vle_activity", 5, 5, "x", 1), enrollment_key="other"),
            {k: v for k, v in e("vle_activity", 5, 5, "x", 1).items() if k != "enrollment_key"},
            e("vle_activity", True, 5, "x", 1), e("vle_activity", 5, 5.0, "x", 1), e("vle_activity", "5", 5, "x", 1),
            e("vle_activity", 9, 3, "x", 1),  # available before event
            e("vle_activity", 5, 5, "x", -1), e("vle_activity", 5, 5, "x", 1.5), e("vle_activity", 5, 5, "x", True), e("vle_activity", 5, 5, "x", "1"),
            e("withdrawal", 40, 40, "x", 1), e("registration", 0, 0, "x2", 0),
            e("vle_activity", 5, 5, "", 1), e("vle_activity", 5, 5, None, 1), e("vle_activity", 5, 5, 7, 1),
            dict(e("vle_activity", 5, 5, "x", 1), time_verified=True, event_time=None),
            dict(e("vle_activity", 5, 5, "x", 1), time_verified="yes"),
            dict(e("vle_activity", 5, 5, "x", 1), time_verified=False),
            dict(e("vle_activity", 5, 5, "x", 1), extra=1),
            {"enrollment_key": "e1", "event_type": "vle_activity", "source_grain_key": "x", "value": 1},  # timestamps missing
            "not-a-dict", None, [1],
        ]
        for ev in bad_events:
            with self.subTest(repr(ev)[:70]):
                self.rejected([ev])

    def test_conflicting_duplicate_grain_is_rejected_not_merged(self):
        self.assertEqual(self.rejected([e("vle_activity", 1, 1, "a1", 99)]), "conflicting_duplicate_grain")
        r = t.classify("e1", BASE + [dict(BASE[3])], ctx(), as_of=28)  # an identical replay is harmless
        self.assertNotEqual(r["state"], "REJECTED_DEFINITION")

    def test_context_is_closed_and_typed(self):
        for bad in (dict(ctx(), nlp_score=1), dict(ctx(), extra="x"), dict(ctx(), horizon_day=True), dict(ctx(), horizon_day="100"),
                    dict(ctx(), label_available_day=1.5), dict(ctx(), learner_key=5), dict(ctx(), presentation_key=""),
                    dict(ctx(), clock_verified=1), dict(ctx(), target_definition="grade")):
            with self.subTest(repr(bad)[-50:]):
                self.rejected(c=bad)
        for key in ("", None, 5, " e1"):
            with self.subTest(repr(key)):
                self.assertEqual(t.classify(key, BASE, ctx())["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", "x", ctx())["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", BASE, [])["state"], "REJECTED_DEFINITION")

    def test_forbidden_fields_are_named_distinctly(self):
        self.assertEqual(self.rejected([dict(e("vle_activity", 5, 5, "x", 1), grade=3)]), "forbidden_field")
        self.assertEqual(self.rejected(c=dict(ctx(), final_result="x")), "forbidden_field")


class QuarantinedRecordsAreUnknownNotZero(unittest.TestCase):
    def test_taint_turns_the_affected_feature_or_label_into_unknown(self):
        full = t.classify("e1", BASE, ctx())
        self.assertEqual(full["state"], "ELIGIBLE_NEGATIVE")
        r = t.classify("e1", BASE, ctx(), tainted={"vle_activity"})
        self.assertEqual((r["features"]["F-T01-ACT-DAYS"], r["features"]["F-T01-ACT-EXPOSURE"]), (None, None))
        self.assertEqual(r["features"]["F-T01-SUBMITTED"], 1)
        r = t.classify("e1", BASE, ctx(), tainted={"vle_opportunity"})
        self.assertEqual((r["features"]["F-T01-ACT-DAYS"], r["features"]["F-T01-ACT-EXPOSURE"]), (1, None))  # a count stays, the ratio does not
        r = t.classify("e1", BASE, ctx(), tainted={"assessment_submission"})
        self.assertIsNone(r["features"]["F-T01-SUBMITTED"])
        r = t.classify("e1", BASE, ctx(), tainted={"withdrawal"})
        self.assertEqual((r["state"], r["reasons"]["label"]), ("UNKNOWN_LABEL", "withdrawal_quarantined"))
        self.assertEqual(t.classify("e1", BASE, ctx(), as_of=28, tainted={"withdrawal"})["reasons"]["label"], "label_not_yet_observable")
        pos = t.classify("e1", BASE + [e("withdrawal", 40, 40, "w")], ctx(), tainted={"withdrawal"})
        self.assertEqual(pos["state"], "ELIGIBLE_POSITIVE")  # a verified known withdrawal still decides the label

    def test_zero_activity_requires_that_nothing_was_quarantined(self):
        zero = [REGISTRATION, e("vle_opportunity", 1, 1, "o1", 2)]
        self.assertEqual(frozen(zero)["features"]["F-T01-ACT-DAYS"], 0)
        self.assertIsNone(t.classify("e1", zero, ctx(), as_of=28, tainted={"vle_activity"})["features"]["F-T01-ACT-DAYS"])


class FourStageSeparation(unittest.TestCase):
    def test_eligibility_features_label_and_maturity_are_separate_stages(self):
        ev = BASE + [e("withdrawal", 40, 40, "w")]
        state, reasons, reg_day = t.eligibility_at(ev, ctx(), t.CUTOFF)
        self.assertEqual((state, reg_day), ("ELIGIBLE", -3))
        feats, _ = t.features_at_cutoff(ev, ctx(), reg_day)
        self.assertEqual(feats, t.features_at_cutoff(BASE, ctx(), reg_day)[0])  # the label event is invisible to the feature stage
        self.assertEqual(t.label_state(ev, ctx(), t.CUTOFF), (None, "label_not_yet_observable"))
        self.assertEqual(t.label_state(ev, ctx(), 100)[0], 1)
        self.assertEqual(t.label_maturity(ctx(), 99), (False, "label_not_yet_observable"))
        self.assertEqual(t.label_maturity(ctx(), 100), (True, None))

    def test_frozen_cohort_cannot_see_the_label_even_if_the_withdrawal_exists_in_the_source(self):
        r = frozen(BASE + [e("withdrawal", 40, 40, "w")])
        self.assertEqual(r["state"], "UNKNOWN_LABEL")  # label not observable at the cutoff
        self.assertIsNone(r["label"])
        self.assertEqual(r["reasons"]["label"], "label_not_yet_observable")

    def test_actual_label_availability_not_horizon_alone(self):
        self.assertEqual(t.classify("e1", BASE, ctx(label_available_day=150))["reasons"]["label"], "label_not_yet_available")
        self.assertEqual(t.classify("e1", BASE, ctx(label_available_day=150), as_of=150)["state"], "ELIGIBLE_NEGATIVE")
        c = ctx()
        del c["label_available_day"]
        self.assertEqual(t.classify("e1", BASE, c)["reasons"]["label"], "label_availability_unproven")
        self.assertEqual(t.classify("e1", BASE, ctx(followup_coverage_verified=False))["reasons"]["label"], "followup_coverage_unproven")

    def test_diagnostics_are_not_features_or_reasons(self):
        r = frozen(BASE)
        self.assertEqual(set(r["features"]), set(t.FEATURES))
        self.assertNotIn("presentation_key", str(r["features"]) + str(r["reasons"]))
        self.assertEqual(set(r["diagnostics"]), {"presentation_key", "learner_key"})


if __name__ == "__main__":
    unittest.main()
