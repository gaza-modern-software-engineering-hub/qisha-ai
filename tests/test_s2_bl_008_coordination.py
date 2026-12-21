from dataclasses import replace
import unittest

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import Action, Decision
from qisha.modules.m09.review import (
    ReviewContext, ReviewDenied, Reviewer, ReviewScope, ReviewVersion, validate_coordination,
)
import test_s2_bl_006_recommendations as baseline


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        self.base = baseline.FeedbackAuthorizationTests(
            "test_only_api_c04_has_scoped_create_and_read_is_preserved")
        self.base.setUp()
        self.actor = replace(self.base.actor, active_role=Role.TRAINING_MANAGER)
        self.assignment = replace(self.base.assignment, duty="manager")
        self.reviewer = Reviewer("independent", "reviewer", Role.EXPERT_APPROVER.value)
        self.context = ReviewContext(
            ReviewScope("t1", "p1", "c1", "rec"), "draft",
            ReviewVersion(1, 1, "a" * 64, "b" * 64), None, "drafter", "requester",
            frozenset({"trainer"}), frozenset({self.reviewer}),
        )

    def decide(self, action, purpose, *, assignment=None, **overrides):
        return self.base.decide(
            assignments=[self.assignment if assignment is None else assignment],
            **(dict(action=action, purpose=purpose, principal=self.actor,
                    assignment_duty="manager") | overrides),
        )

    def test_purpose_bound_manager_commands(self):
        for action, purpose in ((Action.UPDATE, "API-C-05"), (Action.CREATE, "API-C-07")):
            permit = self.decide(action, purpose)
            self.assertIs(permit.decision, Decision.PERMIT)
            self.assertTrue(permit.obligations.suppress_required)
            self.assertEqual(permit.obligations.scope_predicate.duty, "manager")
            self.assertIsNot(self.decide(action, "API-C-03").decision, Decision.PERMIT)
            for role in set(Role) - {Role.TRAINING_MANAGER}:
                self.assertIsNot(self.decide(action, purpose, principal=replace(
                    self.actor, active_role=role)).decision, Decision.PERMIT)
        self.assertIs(self.decide(Action.READ, "API-C-02").decision, Decision.PERMIT)
        self.assertIsNot(self.decide(Action.APPROVE, "API-C-06").decision, Decision.PERMIT)

    def test_exact_scope_current_assignment_and_role_fence(self):
        for action, purpose in ((Action.UPDATE, "API-C-05"), (Action.CREATE, "API-C-07")):
            for mismatch in ({"tenant_id": "other"}, {"program_id": "other"},
                             {"cohort_id": "other"}, {"cohort_id": None}, {"group_id": "group"},
                             {"duty": "reviewer"}, {"valid_until": self.base.now},
                             {"revoked_at": self.base.now}):
                self.assertIsNot(self.decide(action, purpose, assignment=replace(
                    self.assignment, **mismatch)).decision, Decision.PERMIT)
            self.assertIsNot(self.decide(action, purpose, authority_current=lambda *_: False
                                         ).decision, Decision.PERMIT)

    def coordinate(self, operation, context, **fields):
        return validate_coordination(context, actor_person_id="manager",
                                     operation=operation, **fields)

    def test_assignment_excludes_parties_and_self_across_accounts(self):
        self.assertEqual(self.coordinate("API-C-05", self.context, reviewer_user_id="reviewer"),
                         self.reviewer)
        for person in ("drafter", "requester", "trainer", "manager"):
            aliased = replace(self.reviewer, person_id=person)
            with self.assertRaises(ReviewDenied):
                self.coordinate("API-C-05", replace(self.context, eligible_reviewers=frozenset({aliased})),
                                reviewer_user_id="reviewer")
        with self.assertRaises(ReviewDenied):
            self.coordinate("API-C-05", self.context, reviewer_user_id="ineligible")

    def test_escalation_only_for_authoritative_empty_roster(self):
        empty = replace(self.context, eligible_reviewers=frozenset())
        self.assertIsNone(self.coordinate("API-C-07", empty))
        for context in (self.context, replace(empty, eligible_reviewers=None),
                        replace(empty, state="abstained")):
            with self.assertRaises(ReviewDenied):
                self.coordinate("API-C-07", context)
