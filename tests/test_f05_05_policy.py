"""F05-05 local contract tests. All fixture values are SYNTHETIC TEST VALUES."""

import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m02.policy import (
    ConfigRevision, Decision, Grant, Principal, Resource, Rule, Scope, authorize,
    filter_visible, review_config_revision, review_grant,
)
from qisha.modules.m02.ports import StaffAssignmentView

# SYNTHETIC TEST VALUES. This bundle is a test fixture, never a release policy.
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
TENANT, OTHER, PROGRAM, COHORT = "synthetic-tenant", "other", "program", "cohort"
TRAINER = Principal(TENANT, "trainer", "Trainer")
MANAGER = Principal(TENANT, "manager", "TrainingManager")
REVIEWER = Principal(TENANT, "reviewer", "ExpertApprover")
ADMIN = Principal(TENANT, "admin", "OrgAdmin")
RESULT = Resource(TENANT, "R12", PROGRAM, COHORT, "trainee", "ready", "L2")
REPORT = replace(RESULT, resource_type="R22")
RULE = Rule(Scope.ASSIGNED, frozenset({"ready"}), "synthetic-min", False, None, False, False)
GRANT = Grant(TENANT, "trainer", "manager", "reviewer", "Trainer", "TEACH", "teaching",
              "R12", "R", PROGRAM, COHORT, NOW, NOW + timedelta(hours=1),
              None, "audit-synthetic", "synthetic-reason", "active")
REVISION = ConfigRevision(1, 2, 10, False, False, "audit-synthetic")


class AssignmentFixture:
    def __init__(self):
        self.rows = tuple(
            StaffAssignmentView(TENANT, principal.user_id, PROGRAM, COHORT, principal.role,
                                NOW, None, None)
            for principal in (TRAINER, MANAGER, REVIEWER)
        )

    def assignments(self, *, tenant_id, user_id, as_of):
        return self.rows


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.audit = []
        self.assignments = AssignmentFixture()

    def arguments(self, **changes):
        return {
            "principal": TRAINER, "action": "R", "purpose": "teaching",
            "rules": {("Trainer", "R12", "R"): RULE}, "as_of": NOW,
            "assignments": self.assignments, "assignment_duty": "Trainer",
            "grant": None, "audit_exists": self.audit_exists,
            "conflicting_people": frozenset(), "fresh_step_up": False,
            "exports_enabled": False, "record_denial": self.audit.append, **changes,
        }

    def decide(self, **changes):
        resource = changes.pop("resource", RESULT)
        return authorize(resource=resource, **self.arguments(**changes))

    @staticmethod
    def audit_exists(tenant, reference):
        return (tenant, reference) == (TENANT, "audit-synthetic")

    def check_grant(self, grant=GRANT, **changes):
        return review_grant(**{
            "grant": grant, "actor": REVIEWER, "as_of": NOW,
            "current_authority": lambda actor, proposed: actor == REVIEWER,
            "audit_exists": self.audit_exists, "record_denial": self.audit.append, **changes,
        })

    def config(self, revision=REVISION, **changes):
        return review_config_revision(**{
            "revision": revision, "tenant_id": TENANT, "current_version": 1,
            "threshold_floor": 5, "independent_approval": True,
            "risk_review_recorded": False, "institutional_authorization_recorded": False,
            "audit_exists": self.audit_exists, **changes,
        })

    def test_01_ac200_unknown_role_at_r22_denies_and_audits(self):
        actor = replace(TRAINER, role="unknown")
        self.assertEqual(self.decide(principal=actor, resource=REPORT).decision, Decision.DENY)
        self.assertEqual(self.audit, ["no_rule"])

    def test_02_missing_principal_cross_tenant_and_disabled_features_deny(self):
        self.assertEqual(self.decide(principal=None).decision, Decision.DENY)
        self.assertEqual(self.decide(resource=replace(RESULT, tenant_id=OTHER)).decision,
                         Decision.NOT_FOUND)
        self.assertEqual(self.decide(resource=replace(RESULT, privacy_level="L3")).decision,
                         Decision.DENY)
        self.assertEqual(self.decide(action="X", rules={("Trainer", "R12", "X"): RULE}).decision,
                         Decision.DENY)

    def test_03_ac202_invalid_grant_approvals_deny(self):
        for change in (
            {"requester_id": ""}, {"grantee_id": " "}, {"grantee_id": None},
            {"approved_by": ADMIN.user_id}, {"requester_id": REVIEWER.user_id},
            {"tenant_id": OTHER}, {"reason": ""}, {"audit_reference": "unknown"},
            {"grantee_role": "invalid"}, {"valid_until": NOW}, {"revoked_at": NOW},
        ):
            with self.subTest(fields=tuple(change)):
                self.assertFalse(self.check_grant(replace(GRANT, **change)))
        self.assertFalse(self.check_grant(actor=ADMIN))
        self.assertFalse(self.check_grant(current_authority=lambda actor, grant: False))
        self.assertTrue(self.check_grant())

    def test_04_ac203_assignment_limits_direct_reads_and_lists(self):
        other = replace(RESULT, cohort_id="other-cohort")
        arguments = self.arguments(principal=MANAGER, assignment_duty=MANAGER.role,
                                   rules={(MANAGER.role, "R12", "R"): RULE})
        self.assertEqual(authorize(resource=other, **arguments).decision, Decision.NOT_FOUND)
        self.assertEqual(filter_visible(resources=(other, RESULT), **arguments), (RESULT,))
        self.assertEqual(authorize(resource=RESULT, **arguments).projection, "synthetic-min")

    def test_05_ac204_withdrawal_denies_next_request_and_audits(self):
        self.assertEqual(self.decide().decision, Decision.PERMIT)
        self.assignments.rows = tuple(replace(row, revoked_at=NOW) for row in self.assignments.rows)
        self.assertEqual(self.decide().decision, Decision.NOT_FOUND)
        self.assertEqual(self.audit, ["scope_denied"])

    def test_06_ac240_role_switch_does_not_erase_person_conflict(self):
        approval = replace(RULE, independent=True)
        rules = {(MANAGER.role, "R11", "A"): approval}
        resource = replace(RESULT, resource_type="R11")
        self.assertEqual(self.decide(principal=MANAGER, assignment_duty=MANAGER.role,
                                     action="A", resource=resource, rules=rules,
                                     conflicting_people=frozenset({MANAGER.user_id})).decision,
                         Decision.DENY)

    def test_07_ac309_self_grant_denied_even_with_resolvable_audit(self):
        self.assertFalse(self.check_grant(replace(GRANT, grantee_id=REVIEWER.user_id)))
        self.assertEqual(self.audit, ["grant_review_denied"])

    def test_08_ac224_and_ac260_configuration_requires_approval_and_evidence(self):
        for change in ({"threshold": 3}, {"nlp_enabled": True}, {"l3_enabled": True},
                       {"new_version": 1}, {"audit_reference": ""}):
            with self.subTest(fields=tuple(change)):
                self.assertEqual(self.config(replace(REVISION, **change)).decision, Decision.DENY)
        self.assertEqual(self.config(independent_approval=False).decision, Decision.DENY)
        self.assertEqual(self.config(risk_review_recorded=True).decision, Decision.PENDING_REVIEWER)
        self.assertEqual(self.config().decision, Decision.PENDING_REVIEWER)
        self.assertEqual(self.config(risk_review_recorded=True,
                                     institutional_authorization_recorded=True).decision,
                         Decision.PERMIT)

    def test_09_grant_must_cover_action_scope_and_audit(self):
        rules = {(TRAINER.role, "R12", "R"): replace(RULE, grant_kind="TEACH")}
        for grant in (None, replace(GRANT, action="C"), replace(GRANT, cohort_id="other"),
                      replace(GRANT, audit_reference="unknown"), replace(GRANT, revoked_at=NOW)):
            self.assertEqual(self.decide(grant=grant, rules=rules).decision, Decision.DENY)
        self.assertEqual(self.decide(grant=GRANT, rules=rules).decision, Decision.PERMIT)

    def test_10_ac201_all_synthetic_cells_and_orgadmin_individual_denial(self):
        roles = ("OrgAdmin", "TrainingManager", "Trainer", "MEOfficer", "Trainee", "ExpertApprover")
        for number in range(1, 26):
            for role in roles:
                resource_type = f"R{number:02d}"
                with self.subTest(resource_type=resource_type, role=role):
                    principal = replace(TRAINER, role=role)
                    resource = replace(REPORT, resource_type=resource_type)
                    expected = Decision.PERMIT if (resource_type, role) == ("R22", "Trainer") else Decision.DENY
                    rules = {("Trainer", "R22", "R"): RULE}
                    self.assertEqual(self.decide(principal=principal, resource=resource,
                                                 rules=rules).decision, expected)
        self.assertEqual(self.decide(principal=ADMIN, rules={
            (ADMIN.role, "R12", "R"): replace(RULE, scope=Scope.TENANT),
        }).decision, Decision.DENY)
