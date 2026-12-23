"""v1.18: point-in-time features. SYNTHETIC enrollments only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "oulad"))
import features_v12 as fx  # noqa: E402

A = [{"id": 1, "deadline": 10}, {"id": 2, "deadline": 20}, {"id": 3, "deadline": 40}]
COV = {"module_coverage": 0.9, "min_coverage": 0.5}


def enr(activity=((2, "a", 3), (2, "a", 3), (9, "b", 1), (25, "a", 4)), subs=((1, 9, 0), (2, 22, 0)), reg=-5, cov=True):
    return {"registration_day": reg, "activity": None if activity is None else list(activity),
            "submissions": [{"assessment": a, "day": d, "banked": b} for a, d, b in subs], "submission_coverage": cov}


def run(e=None, a=A, **kw):
    return fx.extract(e or enr(), a, **dict(COV, **kw))


class PointInTime(unittest.TestCase):
    def test_future_activity_and_submissions_cannot_change_day_28(self):
        base = run()[1]
        later = enr(activity=enr()["activity"] + [(29, "a", 100), (200, "b", 5)], subs=((1, 9, 0), (2, 22, 0), (3, 29, 0)))
        self.assertEqual(run(later)[1], base)

    def test_a_late_record_hidden_by_the_delay_does_not_rewrite_the_snapshot(self):
        base = run(lag=7)[1]
        late = enr(activity=enr()["activity"] + [(22, "z", 50)])
        self.assertEqual(run(late, lag=7)[1], base)
        self.assertNotEqual(run(late)[1]["F4-CLICKS"], run()[1]["F4-CLICKS"])

    def test_a_deadline_not_yet_observable_is_never_missed(self):
        f = run(enr(subs=()))[1]
        self.assertEqual((f["F3-DUE"], f["F3-MISSED"]), (2, 2))  # the day-40 assessment is not due
        self.assertEqual(run(enr(subs=()), lag=14)[1]["F3-DUE"], 1)  # at day 14 only the day-10 deadline had observably passed

    def test_rate_on_time_late_and_delay(self):
        f = run()[1]
        self.assertEqual((f["F3-SUBMIT-RATE"], f["F3-ONTIME"], f["F3-LATE"], f["F3-MEAN-DELAY"], f["F3-LAST-DUE-SUBMITTED"]), (1.0, 1, 1, 0.5, 1))

    def test_nothing_due_is_unknown_not_zero(self):
        f = run(a=[{"id": 3, "deadline": 40}])[1]
        self.assertEqual((f["F3-DUE"], f["F3-SUBMIT-RATE"], f["F3-ONTIME-RATE"], f["F5-NOTHING-DUE"]), (0, None, None, 1))

    def test_unknown_submission_coverage_or_banked_status_stays_unknown(self):
        for e in (enr(cov=False), enr(subs=((1, 9, None),))):
            f = run(e)[1]
            self.assertTrue(all(f[k] is None for k in fx.GROUPS["F3"]))
            self.assertIsNone(f["F-T01-SUBMITTED"])

    def test_banked_items_are_neither_submitted_nor_missed(self):
        f = run(enr(subs=((1, -1, 1),)))[1]
        self.assertEqual((f["F3-DUE"], f["F3-MISSED"], f["F-T01-SUBMITTED"]), (1, 1, 0))

    def test_a_banked_record_not_yet_visible_does_not_remove_the_item(self):
        self.assertEqual(run(enr(subs=((1, 35, 1),)))[1]["F3-DUE"], 2)


class Coverage(unittest.TestCase):
    def test_unknown_coverage_never_becomes_zero(self):
        for cov in (None, 0.1):
            state, f = run(enr(activity=()), module_coverage=cov)
            self.assertEqual((state, f["F1-ACT-DAYS-OBS"], f["F4-CLICKS"], f["F5-ZERO-ACTIVITY"], f["F5-COVERAGE-UNCERTAIN"]), ("COVERAGE_UNCERTAIN", None, None, None, 1))

    def test_confirmed_zero_and_absent_source_differ(self):
        state, f = run(enr(activity=()))
        self.assertEqual((state, f["F-T01-ACT-DAYS"], f["F1-ACT-DAYS-OBS"], f["F1-MAX-GAP"], f["F1-RECENCY"]), ("ZERO_OBSERVED_ACTIVITY", None, 0, 28, None))
        state, f = run(enr(activity=None))
        self.assertEqual((state, f["F1-ACT-DAYS-OBS"]), ("UNKNOWN", None))

    def test_weeks_not_fully_observable_are_unknown(self):
        f = run(lag=7)[1]
        self.assertEqual((f["F1-WK3-DAYS"], f["F1-WK4-DAYS"]), (0, None))
        self.assertIsNone(run(lag=14)[1]["F1-WK3-DAYS"])

    def test_gap_recency_and_weeks(self):
        f = run()[1]
        self.assertEqual((f["F1-ACT-WEEKS"], f["F1-RECENCY"], f["F1-MAX-GAP"], f["F2-INACTIVE-RUNS"], f["F2-DECLINE"]), (3, 3, 15, 1, 1))


class DuplicatesAndLeakage(unittest.TestCase):
    def test_the_duplicate_policy_changes_clicks_but_not_active_days(self):
        out = {p: run(policy=p)[1] for p in fx.POLICIES}
        self.assertEqual({p: f["F4-CLICKS"] for p, f in out.items()}, {"SUM_ALL_ROWS": 11, "DROP_EXACT_DUPLICATES": 8, "MAX_PER_SITE_DAY": 8})
        self.assertEqual({f["F-T01-ACT-DAYS"] for f in out.values()}, {3})
        with self.assertRaises(fx.Refused):
            run(policy="OTHER")

    def test_outcomes_identifiers_scores_and_demographics_are_refused(self):
        for key in ("final_result", "unregistration_day", "id_student", "gender", "label_mature"):
            with self.assertRaises(fx.Refused):
                run(dict(enr(), **{key: 1}))
        e = enr()
        e["submissions"][0]["score"] = 99
        with self.assertRaises(fx.Refused):
            run(e)
        with self.assertRaises(fx.Refused):
            run(a=[{"id": 1, "deadline": 3, "weight": 10}])

    def test_eligibility_is_separate_and_ineligible_rows_are_refused(self):
        self.assertEqual([fx.eligible(r, u) for r, u in ((-5, None), (-5, 28), (-5, 29), (29, None), (None, None))], [True, False, True, False, None])
        self.assertFalse(fx.eligible(25, None, lag=7))
        with self.assertRaises(fx.Refused):
            run(enr(reg=29))


class DictionaryAndManifest(unittest.TestCase):
    def test_every_extracted_feature_has_a_complete_dictionary_entry(self):
        self.assertEqual(set(run()[1]), set(fx.IDS))
        self.assertEqual(len(fx.IDS), len(set(fx.IDS)))
        for d in fx.DICTIONARY:
            self.assertTrue(all(str(d[k]).strip() for k in fx.FIELDS), d["feature_id"])
            self.assertIn(d["status"], ("APPROVED", "CONDITIONAL", "EXPLORATORY"))
        self.assertEqual([d["feature_id"] for d in fx.DICTIONARY if d["status"] == "APPROVED"], ["F-T01-ACT-DAYS", "F-T01-SUBMITTED"])
        self.assertEqual({len(r.split("\t")) for r in fx.dictionary_tsv().splitlines()}, {len(fx.FIELDS)})

    def test_extraction_is_deterministic_and_row_order_independent(self):
        e = enr()
        e["activity"].reverse()
        e["submissions"].reverse()
        self.assertEqual(run(e, list(reversed(A))), run())

    def test_changing_configuration_rows_or_source_changes_the_manifest(self):
        s, f = run()
        base = fx.manifest(fx.config(), [("k", s, f)], "a" * 64)
        self.assertEqual(fx.manifest(fx.config(), [("k", s, f)], "a" * 64), base)
        for cfg in (fx.config(lag=7), fx.config(policy="MAX_PER_SITE_DAY"), fx.config(min_coverage=0.6)):
            self.assertNotEqual(fx.manifest(cfg, [("k", s, f)], "a" * 64)["config_sha256"], base["config_sha256"])
        self.assertNotEqual(fx.manifest(fx.config(), [("k", s, dict(f, **{"F4-CLICKS": 1}))], "a" * 64)["matrix_sha256"], base["matrix_sha256"])


if __name__ == "__main__":
    unittest.main()
