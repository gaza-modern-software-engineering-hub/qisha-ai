import unittest
from datetime import date

from qisha.modules.m09.followup import FollowUpService
from qisha.modules.m09.review import ReviewError

ME = {"tenant_id": "t1", "user_id": "me", "role": "MEOfficer"}
TM = {"tenant_id": "t1", "user_id": "tm",
      "role": "TrainingManager"}
ACTION = {"tenant_id": "t1", "cohort_id": "c1",
          "metric_code": "improvement",
          "instrument_version": "i1", "skill_version": "s1",
          "target_version": "t1"}
RUN = {"tenant_id": "t1", "cohort_id": "c1", "instrument_version": "i1", "skill_version": "s1",
       "target_version": "t1", "state": "current",
       "measured_on": "2027-02-15"}
BODY = {"metric_code": "improvement", "baseline_run_id": "base",
        "window_start": "2027-02-01", "window_end": "2027-02-28"}


def make():
    events = []
    svc = FollowUpService(
        {"act1": dict(ACTION)},
        {"base": dict(RUN), "out": dict(RUN),
         "late": {**RUN, "measured_on": "2027-03-15"}},
        permit=lambda p, r, a, s: True,
        record_event=events.append, clock=lambda: None,
        today=lambda: date(2027, 1, 1))
    return svc, events


class FollowUpTests(unittest.TestCase):
    def test_single_followup_descriptive(self):
        svc, _ = make()
        fu = svc.declare(ME, "act1", dict(BODY), "k1")
        with self.assertRaises(ReviewError):
            svc.declare(ME, "act1", dict(BODY), "k2")
        fu = svc.outcome(ME, fu["id"], {"outcome_run_id": "out"},
                         '"1"')
        self.assertEqual(fu["label"], "descriptive")

    def test_outside_window_inconclusive_tm_denied(self):
        svc, _ = make()
        fu = svc.declare(ME, "act1", dict(BODY), "k1")
        with self.assertRaises(ReviewError):
            svc.outcome(TM, fu["id"], {"outcome_run_id": "late"},
                        '"1"')
        fu = svc.outcome(ME, fu["id"], {"outcome_run_id": "late"},
                         '"1"')
        self.assertEqual(fu["label"], "inconclusive")

    def test_cross_tenant_outcome_refused(self):
        svc, _ = make()
        svc._runs["foreign"] = {**RUN, "tenant_id": "other"}
        fu = svc.declare(ME, "act1", dict(BODY), "k1")
        with self.assertRaises(ReviewError):
            svc.outcome(ME, fu["id"],
                        {"outcome_run_id": "foreign"}, '"1"')
        self.assertIsNone(svc.follow_ups[fu["id"]]["label"])
        self.assertEqual(svc.follow_ups[fu["id"]]["version"], 1)

    def test_cross_cohort_outcome_refused(self):
        svc, _ = make()
        svc._runs["foreign"] = {**RUN, "cohort_id": "other"}
        fu = svc.declare(ME, "act1", dict(BODY), "k1")
        with self.assertRaises(ReviewError):
            svc.outcome(ME, fu["id"],
                        {"outcome_run_id": "foreign"}, '"1"')
        self.assertIsNone(svc.follow_ups[fu["id"]]["label"])

    def test_absence_no_data(self):
        svc, _ = make()
        fu = svc.declare(ME, "act1", dict(BODY), "k1")
        fu = svc.outcome(
            ME, fu["id"],
            {"absence_reason_code": "no_measurement"}, '"1"')
        self.assertEqual(fu["label"], "no_data")

    def test_loop_close_reopen(self):
        svc, _ = make()
        rec = {"id": "r1", "tenant_id": "t1", "cohort_id": "c1",
               "state": "accepted", "version": 3, "review_cycle": 1}
        reviewer = {"tenant_id": "t1", "user_id": "ex",
                    "role": "ExpertApprover", "step_up": True}
        svc.loop_event(reviewer, rec,
                       {"event": "close", "reason": "done"}, '"3"')
        self.assertEqual(rec["state"], "closed")
        svc.loop_event(reviewer, rec,
                       {"event": "reopen", "reason": "new data"},
                       '"4"')
        self.assertEqual(rec["state"], "needs_re_review")
        self.assertEqual(rec["review_cycle"], 2)


if __name__ == "__main__":
    unittest.main()
