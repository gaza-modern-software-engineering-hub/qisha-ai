"""PR42 endpoint-specific R18 foundations, using synthetic authorization facts."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import (
    Action, Decision, FeatureFlags, Principal, ReasonCode, Resource, Scope,
    authorize, authorize_list,
)
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome


NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
MANAGER = Principal("tenant", "user", Role.TRAINING_MANAGER, "session", 1)
ACTION = Resource("tenant", "R18", "action", "program", "cohort", None, "open", "L2",
                  group_id="group")
ASSIGNMENT = StaffAssignmentView(
    "tenant", "user", "program", "cohort", "manager",
    NOW - timedelta(days=1), NOW + timedelta(days=1), None, "group",
)


class Assignments:
    def __init__(self, *rows):
        self.rows = rows

    def assignments(self, *, tenant_id, user_id, as_of):
        return self.rows


class CorrectiveActionR18Tests(unittest.TestCase):
    def setUp(self):
        self.audit = []
        self.authority_checks = []
        self.common = {
            "principal": MANAGER, "as_of": NOW, "features": FeatureFlags(False, False, False),
            "assignments": Assignments(ASSIGNMENT), "assignment_duty": "manager",
            "grant": None, "resolve_audit_reference": None, "fresh_step_up": False,
            "artifact_parties": None, "record_event": self.audit.append,
            "authority_current": self.current_authority,
        }

    def current_authority(self, principal, resource, as_of):
        self.authority_checks.append((principal, resource, as_of))
        return True

    def detail(self, **changes):
        return authorize(**({
            **self.common, "resource": ACTION, "action": Action.READ,
            "purpose": "API-C-13", "eligible_reviewers": None,
        } | changes))

    def collection(self, **changes):
        return authorize_list(**({
            **self.common, "resource_type": "R18", "purpose": "API-C-12",
            "program_id": "program", "cohort_id": "cohort",
        } | changes))

    def test_list_and_detail_use_protected_scoped_reads(self):
        results = (self.collection(), self.detail(purpose="API-C-12"), self.detail())
        self.assertEqual(len(self.authority_checks), 3)
        self.assertEqual(self.authority_checks[-1], (MANAGER, ACTION, NOW))
        for result in results:
            self.assertIs(result.decision, Decision.PERMIT)
            obligations = result.obligations
            self.assertEqual(obligations.projection_profile, "P-TM-SUMMARY")
            self.assertTrue(obligations.suppress_required)
            self.assertTrue(obligations.complementary_suppression)
            self.assertTrue(obligations.audit_required)
            scope = obligations.scope_predicate
            self.assertEqual((scope.kind, scope.tenant_id, scope.user_id, scope.duty),
                             (Scope.ASSIGNED, "tenant", "user", "manager"))
            self.assertEqual(scope.program_ids, {"program"})
            self.assertEqual(scope.cohort_ids, {"cohort"})
            self.assertEqual(scope.group_ids, {"group"})
            self.assertFalse(scope.allow_ungrouped_group)
        for event, record_id in zip(self.audit, (None, "action", "action"), strict=True):
            self.assertIsInstance(event, AuditEvent)
            self.assertEqual((event.event_type, event.resource_type, event.resource_id,
                              event.action, event.outcome),
                             ("access.decision", "R18", record_id, "R", AuditOutcome.PERMITTED))

    def test_detail_requires_exact_tenant_program_cohort_and_applicable_group(self):
        for field in ("tenant_id", "program_id", "cohort_id", "group_id"):
            with self.subTest(field=field):
                result = self.detail(resource=replace(ACTION, **{field: "other"}))
                self.assertIs(result.decision, Decision.NOT_FOUND)
        for changes in ({"group_id": None}, {"cohort_id": None}, {"resource_id": None}):
            with self.subTest(changes=changes):
                self.assertIs(self.detail(resource=replace(ACTION, **changes)).decision,
                              Decision.NOT_FOUND)
        ungrouped = self.detail(
            resource=replace(ACTION, group_id=None),
            assignments=Assignments(replace(ASSIGNMENT, group_id=None)),
        )
        self.assertIs(ungrouped.decision, Decision.PERMIT)
        self.assertTrue(ungrouped.obligations.scope_predicate.allow_ungrouped_group)

    def test_collection_keeps_scope_filters_bound_to_one_program_and_cohort(self):
        assignments = Assignments(
            ASSIGNMENT,
            replace(ASSIGNMENT, group_id="second-group"),
            replace(ASSIGNMENT, program_id="other-program", group_id="unrelated-group"),
            replace(ASSIGNMENT, cohort_id="other-cohort", group_id=None),
        )
        result = self.collection(assignments=assignments)
        self.assertIs(result.decision, Decision.PERMIT)
        scope = result.obligations.scope_predicate
        self.assertEqual(scope.group_ids, {"group", "second-group"})
        self.assertFalse(scope.allow_ungrouped_group)
        for changes in (
            {"program_id": None}, {"cohort_id": None},
            {"program_id": "missing"}, {"cohort_id": "missing"},
            {"group_id": "unrelated-group"},
        ):
            with self.subTest(changes=changes):
                result = self.collection(assignments=assignments, **changes)
                self.assertIs(result.decision, Decision.NOT_FOUND)
                self.assertIsNone(result.obligations)

    def test_assignment_is_rechecked_at_revocation_and_expiry(self):
        for changed in (
            replace(ASSIGNMENT, valid_until=NOW),
            replace(ASSIGNMENT, revoked_at=NOW),
            replace(ASSIGNMENT, valid_from=NOW + timedelta(seconds=1)),
            replace(ASSIGNMENT, user_id="another-user"),
            replace(ASSIGNMENT, tenant_id="another-tenant"),
            replace(ASSIGNMENT, duty="trainer"),
        ):
            with self.subTest(changed=changed):
                for check in (self.collection, self.detail):
                    self.assertIs(check(assignments=Assignments(changed)).decision,
                                  Decision.NOT_FOUND)
        self.assertEqual(self.authority_checks, [])

    def test_no_permit_without_current_session_authority_or_access_audit(self):
        def unavailable(*args):
            raise RuntimeError("unavailable")

        for check in (self.collection, self.detail):
            for provider in (None, lambda *args: False, unavailable):
                with self.subTest(check=check.__name__, provider=provider):
                    self.assertIs(check(authority_current=provider).reason_code,
                                  ReasonCode.EVIDENCE_UNAVAILABLE)
            for recorder in (None, lambda event: False, unavailable):
                with self.subTest(check=check.__name__, recorder=recorder):
                    self.assertIs(check(record_event=recorder).reason_code,
                                  ReasonCode.AUDIT_UNAVAILABLE)

    def test_read_authority_does_not_cover_other_purposes_or_individual_access(self):
        for purpose in ("API-C-11", "API-C-14", "API-C-15", "corrective-actions"):
            with self.subTest(purpose=purpose):
                self.assertIs(self.detail(purpose=purpose).reason_code, ReasonCode.NO_RULE)
                self.assertIs(self.collection(purpose=purpose).reason_code, ReasonCode.NO_RULE)
        self.assertIs(self.collection(purpose="API-C-13").reason_code, ReasonCode.NO_RULE)
        for check in (self.collection, self.detail):
            self.assertIs(check(individual=True).decision, Decision.NOT_FOUND)
            self.assertIs(check(assignment_duty="me").decision, Decision.NOT_FOUND)

    def test_read_purposes_do_not_authorize_mutation(self):
        accepted = replace(ACTION, state="accepted")
        for purpose in ("API-C-12", "API-C-13"):
            for action in (Action.CREATE, Action.UPDATE, Action.DELETE, Action.APPROVE):
                with self.subTest(purpose=purpose, action=action):
                    result = self.detail(purpose=purpose, action=action, resource=accepted,
                                         fresh_step_up=True)
                    self.assertIs(result.reason_code, ReasonCode.NO_RULE)
        self.assertIs(self.detail(purpose="API-C-11", action=Action.CREATE,
                                  resource=accepted).decision, Decision.PERMIT)
        self.assertIs(self.detail(purpose="API-C-14", action=Action.UPDATE,
                                  resource=accepted).decision, Decision.REAUTH_REQUIRED)
        self.assertIs(self.detail(purpose="API-C-15", action=Action.DELETE,
                                  resource=accepted).decision, Decision.REAUTH_REQUIRED)

    def test_existing_orgadmin_and_owner_roles_keep_their_policy(self):
        org_admin = replace(MANAGER, active_role=Role.ORG_ADMIN)
        for check in (self.collection, self.detail):
            result = check(principal=org_admin)
            self.assertIs(result.decision, Decision.PERMIT)
            self.assertEqual(result.obligations.projection_profile, "P-META")
        for role, duty, projection in (
            (Role.TRAINER, "trainer", "P-TEACH-MIN"),
            (Role.ME_OFFICER, "me", "P-QUALITY"),
        ):
            principal = replace(MANAGER, active_role=role)
            for check in (self.collection, self.detail):
                result = check(principal=principal, assignment_duty=duty,
                               assignments=Assignments(replace(ASSIGNMENT, duty=duty)))
                self.assertIs(result.decision, Decision.PERMIT)
                self.assertEqual(result.obligations.projection_profile, projection)
            owned = replace(ACTION, state="accepted", owner_id=principal.user_id)
            result = self.detail(principal=principal, resource=owned, action=Action.UPDATE,
                                 purpose="API-C-14")
            self.assertIs(result.decision, Decision.PERMIT)
            self.assertIs(result.obligations.scope_predicate.kind, Scope.OWN)
        self.assertEqual(self.authority_checks, [])
