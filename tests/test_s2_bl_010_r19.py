"""C-18 policy checks using scoped authorization facts."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import (
    Action, Decision, FeatureFlags, Principal, ReasonCode, Resource, authorize,
)
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.contracts import AuditOutcome


NOW = datetime(2030, 1, 1, tzinfo=UTC)
OFFICER = Principal("tenant", "officer", Role.ME_OFFICER, "session", 1)
FOLLOW_UP = Resource("tenant", "R19", "follow-up", "program", "cohort", None,
                     "declared", "L2", group_id="group")
ASSIGNMENT = StaffAssignmentView(
    "tenant", "officer", "program", "cohort", "me",
    NOW - timedelta(days=1), NOW + timedelta(days=1), None, "group",
)


class Assignments:
    def __init__(self, row):
        self.row = row

    def assignments(self, *, tenant_id, user_id, as_of):
        return (self.row,)


class FollowUpReadPolicyTests(unittest.TestCase):
    def setUp(self):
        self.audit = []

    def decide(self, **changes):
        return authorize(**({
            "principal": OFFICER, "resource": FOLLOW_UP, "action": Action.READ,
            "purpose": "API-C-18", "as_of": NOW,
            "features": FeatureFlags(False, False, False),
            "assignments": Assignments(ASSIGNMENT), "assignment_duty": "me",
            "grant": None, "resolve_audit_reference": None, "fresh_step_up": False,
            "authority_current": lambda *args: True, "artifact_parties": None,
            "eligible_reviewers": None, "record_event": self.audit.append,
        } | changes))

    def test_exact_scope_permit_requires_disclosure_protection_and_audits(self):
        result = self.decide()
        self.assertIs(result.decision, Decision.PERMIT)
        obligations = result.obligations
        self.assertEqual(obligations.projection_profile, "P-QUALITY")
        self.assertTrue(obligations.suppress_required)
        self.assertTrue(obligations.complementary_suppression)
        self.assertTrue(obligations.audit_required)
        scope = obligations.scope_predicate
        self.assertEqual(scope.tenant_id, "tenant")
        self.assertEqual(scope.program_ids, {"program"})
        self.assertEqual(scope.cohort_ids, {"cohort"})
        self.assertEqual(scope.group_ids, {"group"})
        self.assertEqual(scope.duty, "me")
        event, = self.audit
        self.assertEqual((event.resource_type, event.resource_id, event.action, event.outcome),
                         ("R19", "follow-up", "R", AuditOutcome.PERMITTED))

    def test_scope_and_assignment_must_match_and_be_current(self):
        for field in ("tenant_id", "program_id", "cohort_id", "group_id"):
            with self.subTest(field=field):
                self.assertIs(self.decide(
                    resource=replace(FOLLOW_UP, **{field: "other"}),
                ).decision, Decision.NOT_FOUND)
        for row in (
            replace(ASSIGNMENT, revoked_at=NOW),
            replace(ASSIGNMENT, valid_until=NOW),
            replace(ASSIGNMENT, group_id=None),
            replace(ASSIGNMENT, duty="trainer"),
        ):
            with self.subTest(row=row):
                self.assertIs(self.decide(assignments=Assignments(row)).decision, Decision.NOT_FOUND)
        self.assertIs(self.decide(resource=replace(FOLLOW_UP, cohort_id=None),
                                  assignments=Assignments(replace(ASSIGNMENT, cohort_id=None)),
                                  ).decision, Decision.NOT_FOUND)
        self.assertIs(self.decide(individual=True).decision, Decision.NOT_FOUND)

    def test_group_of_the_follow_up_is_required(self):
        # Every follow-up belongs to a grouped action, so a missing group is an
        # unresolved scope and a cohort-wide duty does not stand in for it.
        result = self.decide(resource=replace(FOLLOW_UP, group_id=None),
                             assignments=Assignments(replace(ASSIGNMENT, group_id=None)))
        self.assertIs(result.decision, Decision.NOT_FOUND)
        self.assertIs(result.reason_code, ReasonCode.SCOPE_DENIED)
        self.assertEqual([event.outcome for event in self.audit], [AuditOutcome.DENIED])

    def test_no_permit_without_current_authority_or_auditing(self):
        self.assertIs(self.decide(authority_current=None).reason_code,
                      ReasonCode.EVIDENCE_UNAVAILABLE)
        self.assertIs(self.decide(record_event=None).reason_code, ReasonCode.AUDIT_UNAVAILABLE)

    def test_endpoint_read_cell_does_not_add_other_permissions(self):
        for purpose in ("API-C-16", "API-C-17", "follow-ups"):
            with self.subTest(purpose=purpose):
                self.assertIs(self.decide(purpose=purpose).reason_code, ReasonCode.NO_RULE)
        for action in (Action.CREATE, Action.UPDATE, Action.DELETE):
            with self.subTest(action=action):
                self.assertIs(self.decide(action=action).reason_code, ReasonCode.NO_RULE)
