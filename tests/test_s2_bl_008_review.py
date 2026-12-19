"""S2-BL-008: independent review, COI, escalation, re-review."""
import unittest

from qisha.modules.m08.recommendations import (
    InMemoryRecommendationStore, RecommendationService,
)
from qisha.modules.m09.review import ReviewError, ReviewService
from tests.test_s2_bl_006_recommendations import (
    EX, ME, NOW, RULE, RUN, permit,
)

TM = {"tenant_id": "t1", "user_id": "tm1", "role": "TrainingManager"}
REVIEWER = {"tenant_id": "t1", "user_id": "ex2",
            "role": "ExpertApprover", "step_up": True}
TRAINER = {"tenant_id": "t1", "user_id": "tr1", "role": "Trainer",
           "cohort_ids": ["c1"]}
RUNS = {"run1": RUN}


def make():
    store = InMemoryRecommendationStore()
    events = []
    recs = RecommendationService(
        store, permit=permit, record_event=events.append,
        clock=lambda: NOW, history_proof=lambda *a: True,
        run_loader=lambda p, rid: RUNS.get(rid))
    rule = recs.create_rule(ME, dict(RULE), idempotency_key="r1")
    recs.approve_rule(EX, rule["id"], reason="ok", if_match='"1"')
    draft = recs.generate(ME, {"run_id": "run1"},
                          idempotency_key="g1")["drafts"][0]
    reviews = ReviewService(
        store, permit=permit, record_event=events.append,
        clock=lambda: NOW,
        cohort_trainer=lambda cohort_id: "tr1",
        eligible_reviewers=lambda rec: {"ex2", "tm1"})
    return recs, reviews, store, events, draft


class ReviewTests(unittest.TestCase):
    def test_assign_and_accept_with_reason(self):
        _, reviews, _, events, draft = make()
        assigned = reviews.assign(
            TM, draft["id"],
            {"reviewer_id": "ex2", "reviewer_role": "ExpertApprover",
             "cohort_trainer_id": "tr1"},
            if_match='"1"')
        self.assertEqual(assigned["state"], "pending_review")
        decided = reviews.decide(
            REVIEWER, draft["id"],
            {"decision": "accept", "reason": "Evidence is sound.",
             "draft_sha256": draft["draft_sha256"],
             "step_up": True},
            if_match=f'"{assigned["version"]}"')
        self.assertEqual(decided["state"], "accepted")
        audit = [e for e in events if e["action"] == "review.decided"]
        self.assertNotIn("Evidence is sound", str(audit))

    def test_coi_parties_refused_and_pending_reviewer(self):
        _, reviews, _, _, draft = make()
        for reviewer_id in ("me1", "tr1"):
            with self.assertRaises(ReviewError) as ctx:
                reviews.assign(
                    TM, draft["id"],
                    {"reviewer_id": reviewer_id,
                     "reviewer_role": "ExpertApprover",
                     "cohort_trainer_id": "tr1"},
                    if_match='"1"')
            self.assertEqual(ctx.exception.status, 422)
        pending = reviews.assign(
            TM, draft["id"],
            {"reviewer_id": None, "cohort_trainer_id": "tr1"},
            if_match='"1"')
        self.assertEqual(pending["state"], "pending_reviewer")
        self.assertTrue(pending["escalation_id"])

    def test_reason_and_hash_and_stepup_required(self):
        _, reviews, _, _, draft = make()
        assigned = reviews.assign(
            TM, draft["id"],
            {"reviewer_id": "ex2", "reviewer_role": "ExpertApprover",
             "cohort_trainer_id": "tr1"}, if_match='"1"')
        for body in (
                {"decision": "reject", "reason": "",
                 "draft_sha256": draft["draft_sha256"],
                 "step_up": True},
                {"decision": "accept", "reason": "ok",
                 "draft_sha256": "0" * 64, "step_up": True},
                {"decision": "modify", "reason": "ok",
                 "draft_sha256": draft["draft_sha256"],
                 "step_up": True}):
            with self.assertRaises(ReviewError):
                reviews.decide(REVIEWER, draft["id"], body,
                               if_match=f'"{assigned["version"]}"')
        with self.assertRaises(ReviewError):
            reviews.decide(
                {**REVIEWER, "step_up": False}, draft["id"],
                {"decision": "accept", "reason": "ok",
                 "draft_sha256": draft["draft_sha256"]},
                if_match=f'"{assigned["version"]}"')

    def test_escalation_and_rereview_preserves_decision(self):
        _, reviews, store, _, draft = make()
        esc = reviews.escalate(
            ME, draft["id"], {"reason_code": "reviewer_disagreement"},
            idempotency_key="e1")
        self.assertEqual(esc["state"], "open")
        assigned = reviews.assign(
            TM, draft["id"],
            {"reviewer_id": "ex2", "reviewer_role": "ExpertApprover",
             "cohort_trainer_id": "tr1"}, if_match='"1"')
        reviews.decide(
            REVIEWER, draft["id"],
            {"decision": "accept", "reason": "sound",
             "draft_sha256": draft["draft_sha256"], "step_up": True},
            if_match=f'"{assigned["version"]}"')
        marked = reviews.mark_needs_re_review(
            ME, draft["id"], {"correction_ref": "corr-1"})
        self.assertEqual(marked["state"], "needs_re_review")
        self.assertEqual(len(store.reviews), 1)

    def test_escalation_assign_guards_and_assigned_to(self):
        recs, reviews, store, _, draft = make()
        esc = reviews.escalate(
            ME, draft["id"], {"reason_code": "reviewer_disagreement"},
            idempotency_key="e9")
        for reviewer_id in ("ex2", "stranger", "me1", "tr1"):
            with self.assertRaises(ReviewError):
                reviews.assign_escalation(
                    REVIEWER, esc["id"],
                    {"reviewer_id": reviewer_id}, if_match='"1"')
        reviews.assign_escalation(
            REVIEWER, esc["id"], {"reviewer_id": "tm1"},
            if_match='"1"')
        self.assertEqual(
            len(recs.list_recommendations(TM, assigned_to="me")), 1)
        self.assertEqual(
            recs.list_recommendations(REVIEWER, assigned_to="me"),
            [])
        self.assertEqual(
            recs.list_recommendations(TM, assigned_to="tm1"), [])


    def test_escalation_actor_and_stale_if_match(self):
        _, reviews, _, _, draft = make()
        esc = reviews.escalate(
            ME, draft["id"], {"reason_code": "reviewer_disagreement"},
            idempotency_key="e10")
        with self.assertRaises(ReviewError) as ctx:
            reviews.assign_escalation(
                ME, esc["id"], {"reviewer_id": "tm1"},
                if_match='"1"')
        self.assertEqual(ctx.exception.status, 403)
        reviews.assign(
            TM, draft["id"],
            {"reviewer_id": "ex2", "reviewer_role": "ExpertApprover",
             "cohort_trainer_id": "tr1"}, if_match='"1"')
        with self.assertRaises(ReviewError):
            reviews.assign(
                TM, draft["id"],
                {"reviewer_id": "tm1",
                 "reviewer_role": "TrainingManager",
                 "cohort_trainer_id": "tr1"}, if_match='"1"')


    def test_stranger_cannot_escalate_or_mark(self):
        _, reviews, _, _, draft = make()
        stranger = {"tenant_id": "t1", "user_id": "me99",
                    "role": "MEOfficer"}
        with self.assertRaises(ReviewError) as ctx:
            reviews.escalate(
                stranger, draft["id"],
                {"reason_code": "reviewer_disagreement"},
                idempotency_key="e11")
        self.assertEqual(ctx.exception.status, 403)


    def test_expert_lists_escalations(self):
        _, reviews, _, _, draft = make()
        reviews.escalate(
            ME, draft["id"], {"reason_code": "reviewer_disagreement"},
            idempotency_key="e12")
        self.assertEqual(len(reviews.list_escalations(REVIEWER)), 1)

    def test_delegation_expiry_and_audit_failure_block(self):
        recs, reviews, store, events, draft = make()
        reviews.assign(
            {"tenant_id": "t1", "user_id": "tm9",
             "role": "TrainingManager"}, draft["id"],
            {"reviewer_id": "tm1", "reviewer_role": "TrainingManager",
             "cohort_trainer_id": "tr1"}, if_match='"1"')
        # Expired/absent delegated-review grant blocks TM decision.
        with self.assertRaises(ReviewError) as ctx:
            reviews.decide(
                {**TM, "step_up": True}, draft["id"],
                {"decision": "accept", "reason": "ok",
                 "draft_sha256": draft["draft_sha256"]},
                if_match='"2"')
        self.assertEqual(ctx.exception.status, 403)
        # Audit failure rolls the decision back with 503.
        def failing(event):
            raise RuntimeError("audit down")
        reviews._record = failing
        with self.assertRaises(ReviewError) as ctx:
            reviews.decide(
                {**TM, "step_up": True,
                 "grants": ["DELEGATED_REVIEW"]}, draft["id"],
                {"decision": "accept", "reason": "ok",
                 "draft_sha256": draft["draft_sha256"]},
                if_match='"2"')
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(
            store.recommendations[draft["id"]].state,
            "pending_review")
        self.assertEqual(store.reviews, {})

    def test_mark_re_review_audit_failure_rolls_back(self):
        _, reviews, store, _, draft = make()
        reviews.assign(
            TM, draft["id"],
            {"reviewer_id": "ex2", "reviewer_role": "ExpertApprover",
             "cohort_trainer_id": "tr1"}, if_match='"1"')
        reviews.decide(
            REVIEWER, draft["id"],
            {"decision": "accept", "reason": "ok",
             "draft_sha256": draft["draft_sha256"]}, if_match='"2"')
        rec = store.recommendations[draft["id"]]
        before = (rec.state, rec.version, rec.review_cycle,
                  len(store.status_events))
        reviews._record = lambda event: (_ for _ in ()).throw(
            RuntimeError("audit down"))
        with self.assertRaises(ReviewError) as ctx:
            reviews.mark_needs_re_review(
                ME, draft["id"], {"correction_ref": "corr-1"})
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(
            (rec.state, rec.version, rec.review_cycle,
             len(store.status_events)), before)
