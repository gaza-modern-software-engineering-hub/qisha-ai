import unittest
from datetime import date

from qisha.modules.m09.review import ReviewError as RecommendationError
from qisha.modules.m09.actions import ActionService

TM = {"tenant_id": "t1", "user_id": "tm", "role": "TrainingManager"}
OWNER = {"tenant_id": "t1", "user_id": "owner1", "role": "Trainer"}
BODY = {"owner_id": "owner1", "due_date": "2026-12-01",
        "metric_code": "improvement", "instrument_version": "i1",
        "skill_version": "s1", "target_version": "t1",
        "follow_up_window": {"start": "2027-01-01",
                             "end": "2027-01-31"}}


def make(decision="accept", record=None):
    reviews = {"rev1": {"tenant_id": "t1", "cohort_id": "c1",
                        "decision": decision, "review_cycle": 1,
                        "current_cycle": 1,
                        "recommendation_state": "accepted"}}
    events = []
    svc = ActionService(
        reviews, permit=lambda p, r, a, s: True,
        record_event=record or events.append,
        clock=lambda: None, today=lambda: date(2026, 12, 19))
    return svc, events


class ActionTests(unittest.TestCase):
    def test_create_open_overdue_derived(self):
        svc, events = make()
        a = svc.create(TM, "rev1", dict(BODY), "k1")
        self.assertEqual(a["state"], "open")
        self.assertTrue(a["overdue"])
        self.assertEqual(events[0]["action"], "action.created")
        again = svc.create(TM, "rev1", dict(BODY), "k1")
        self.assertEqual(again["id"], a["id"])

    def test_rejected_review_refused(self):
        svc, _ = make("reject")
        with self.assertRaises(RecommendationError) as ctx:
            svc.create(TM, "rev1", dict(BODY), "k1")
        self.assertEqual(ctx.exception.status, 409)

    def test_owner_status_transitions(self):
        svc, _ = make()
        a = svc.create(TM, "rev1", dict(BODY), "k1")
        a = svc.patch(OWNER, a["id"], {"state": "in_progress"}, '"1"')
        a = svc.patch(OWNER, a["id"], {"state": "done"}, '"2"')
        self.assertFalse(a["overdue"])
        with self.assertRaises(RecommendationError):
            svc.patch(OWNER, a["id"], {"state": "overdue"}, '"3"')

    def test_stale_cycle_accept_refused(self):
        svc, _ = make()
        svc._reviews["rev1"].update(
            {"current_cycle": 2,
             "recommendation_state": "rejected"})
        with self.assertRaises(RecommendationError) as ctx:
            svc.create(TM, "rev1", dict(BODY), "k1")
        self.assertEqual(ctx.exception.status, 409)

    def test_needs_re_review_refused(self):
        svc, _ = make()
        svc._reviews["rev1"]["recommendation_state"] = \
            "needs_re_review"
        with self.assertRaises(RecommendationError):
            svc.create(TM, "rev1", dict(BODY), "k1")

    def test_audit_failure_rolls_back(self):
        def fail(event):
            raise RuntimeError("down")
        svc, _ = make(record=fail)
        with self.assertRaises(RecommendationError) as ctx:
            svc.create(TM, "rev1", dict(BODY), "k1")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(svc.actions, {})


if __name__ == "__main__":
    unittest.main()
