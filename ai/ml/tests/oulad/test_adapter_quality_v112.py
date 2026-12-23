"""v1.12 R-10: OULAD adapter data-quality handling on tiny SYNTHETIC tables (contradictory withdrawal, missing is_banked, orphans, unknown != confirmed)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "oulad"))
import adapter as ad  # noqa: E402

POL = ad.policy(availability_lag_days=0, clock_assumed=True, activity_coverage_assumed=True, submission_coverage_assumed=True,
                followup_coverage_assumed=True, label_available_lag_days=0, calendar_verified=True)


def tables(info_result="Withdrawn", unreg=40, banked=0, extra_reg=None):
    t = {"courses": [{"code_module": "AAA", "code_presentation": "2013B", "length": 240}],
         "studentInfo": [{"code_module": "AAA", "code_presentation": "2013B", "id_student": 1, "final_result": info_result}],
         "studentRegistration": [{"code_module": "AAA", "code_presentation": "2013B", "id_student": 1, "date_registration": -5, "date_unregistration": unreg}],
         "assessments": [{"code_module": "AAA", "code_presentation": "2013B", "id_assessment": 9, "assessment_type": "TMA", "date": 20, "weight": "10"}],
         "studentAssessment": [{"id_assessment": 9, "id_student": 1, "date_submitted": 10, "is_banked": banked, "score": "50"}],
         "studentVle": [], "vle": [{"id_site": 1, "code_module": "AAA", "code_presentation": "2013B", "activity_type": "x", "week_from": None, "week_to": None}]}
    if extra_reg:
        t["studentRegistration"].append(extra_reg)
    return t


class Quality(unittest.TestCase):
    def test_consistent_withdrawal_is_not_contradictory(self):
        _, ctx, st = ad.build_events(tables(), POL)
        self.assertTrue(ctx["AAA.2013B.1"]["followup_coverage_verified"])
        self.assertEqual(st["withdrawal_status_contradiction_marked_unknown"], 0)

    def test_withdrawn_result_without_date_makes_the_enrollment_unknown_not_a_confirmed_non_withdrawal(self):
        _, ctx, st = ad.build_events(tables(unreg=None), POL)
        self.assertFalse(ctx["AAA.2013B.1"]["followup_coverage_verified"])
        self.assertEqual(st["withdrawal_status_contradiction_marked_unknown"], 1)

    def test_date_without_withdrawn_result_is_also_unknown(self):
        _, ctx, _ = ad.build_events(tables(info_result="Pass"), POL)
        self.assertFalse(ctx["AAA.2013B.1"]["followup_coverage_verified"])

    def test_missing_is_banked_is_not_counted_as_a_submission_and_coverage_becomes_unverified(self):
        ev, ctx, st = ad.build_events(tables(banked=None), POL)
        self.assertFalse([e for e in ev if e["event_type"] == "assessment_submission"])
        self.assertFalse(ctx["AAA.2013B.1"]["submission_coverage_verified"])
        self.assertEqual(st["submissions_unknown_banked_status_not_counted"], 1)

    def test_banked_one_still_excluded_and_zero_still_counted(self):
        self.assertFalse([e for e in ad.build_events(tables(banked=1), POL)[0] if e["event_type"] == "assessment_submission"])
        self.assertEqual(len([e for e in ad.build_events(tables(banked=0), POL)[0] if e["event_type"] == "assessment_submission"]), 1)

    def test_orphans_to_course_are_blocking(self):
        t = tables()
        t["studentRegistration"].append({"code_module": "ZZZ", "code_presentation": "2013B", "id_student": 2, "date_registration": 0, "date_unregistration": None})
        t["vle"].append({"id_site": 2, "code_module": "ZZZ", "code_presentation": "2013B", "activity_type": "x", "week_from": None, "week_to": None})
        rep = ad.integrity(t, {})
        self.assertEqual((rep["orphans"]["registration_course"], rep["orphans"]["vle_course"]), (1, 1))
        self.assertIn("orphan:registration_course", rep["blocking"])
        self.assertIn("orphan:vle_course", rep["blocking"])

    def test_documented_final_result_value_is_matched_and_final_result_never_becomes_an_event_or_feature(self):
        rep = ad.integrity(tables(), {})
        self.assertEqual(rep["consistency"]["unregistered_without_withdrawal_result"], 0)
        ev, _, _ = ad.build_events(tables(), POL)
        self.assertFalse([e for e in ev if "final" in str(e)])


class Sensitivity(unittest.TestCase):
    BASE = dict(clock_assumed=True, activity_coverage_assumed=True, submission_coverage_assumed=True, followup_coverage_assumed=True,
                label_available_lag_days=0, calendar_verified=True)

    def two_season_tables(self):
        t = tables()
        t["courses"].append({"code_module": "AAA", "code_presentation": "2014B", "length": 240})
        t["assessments"].append({"code_module": "AAA", "code_presentation": "2014B", "id_assessment": 10, "assessment_type": "TMA", "date": 20, "weight": "10"})
        t["studentAssessment"].append({"id_assessment": 10, "id_student": 1, "date_submitted": 3, "is_banked": 0, "score": "50"})
        return t

    def test_only_the_approved_lags_and_the_development_season_are_used(self):
        t = self.two_season_tables()
        rep = ad.availability_sensitivity(t, self.BASE)
        self.assertEqual(sorted(rep["lags"]), ["lag_0", "lag_14", "lag_7"])
        self.assertEqual(rep["holdout_rows_read"], 0)
        self.assertEqual(rep["lags"]["lag_0"]["activity_events"], 1)  # the 2014 submission is never built
        for kw in (dict(lags=(0, 7, 21)), dict(lags=(0, 3)), dict(dev_year="2014")):
            with self.assertRaises(ad.Refused):
                ad.availability_sensitivity(t, self.BASE, **kw)

    def test_a_late_availability_lag_hides_events_near_the_cutoff(self):
        t = tables()
        t["studentAssessment"][0]["date_submitted"] = 25
        r = ad.availability_sensitivity(t, self.BASE)["lags"]
        self.assertEqual((r["lag_0"]["visible_by_cutoff"], r["lag_7"]["visible_by_cutoff"], r["lag_14"]["visible_by_cutoff"]), (1, 0, 0))


if __name__ == "__main__":
    unittest.main()
