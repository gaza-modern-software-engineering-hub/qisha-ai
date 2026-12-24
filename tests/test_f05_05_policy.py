"""F05-05 access-control checks. All fixture values are SYNTHETIC TEST VALUES.

The expected matrix is transcribed independently from W04-04 section 4 and the
approved R15 amendment;
it is not derived from ``policy.MATRIX``. No fixture is a release policy,
institutional setting, credential or production identifier.
"""

import inspect
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01.contracts import Role
from qisha.modules.m02 import policy
from qisha.modules.m02.policy import (
    Action, ConfigRevision, Decision, FeatureFlags, Grant, GrantScope, GrantStatus,
    GrantType, Principal, ReasonCode, Resource, authorize, authorize_list,
    review_config_revision, review_grant, role_switch_decision,
)
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

# SYNTHETIC TEST VALUES.
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
TENANT = "synthetic-tenant"
OTHER = "synthetic-other-tenant"
PROGRAM = "synthetic-program"
COHORT = "synthetic-cohort"
GROUP = "synthetic-group"
DUTY = "synthetic-duty"
USER = "synthetic-user"
ADMIN_ID = "synthetic-admin"
REVIEWER_ID = "synthetic-reviewer"
AUDIT_REF = "synthetic-grant-audit"
GRANT_ID = "synthetic-grant"
CONFIG_AUDIT = "synthetic-config-audit"

# W04-04 section 4, transcribed by hand: resource -> role -> action -> scope.
EXPECTED_MATRIX = {
    "R01": {
        Role.ORG_ADMIN: {"R": "tenant", "U": "tenant"},
        Role.TRAINING_MANAGER: {"R": "tenant"},
        Role.ME_OFFICER: {"R": "tenant"},
        Role.EXPERT_APPROVER: {"R": "tenant"},
    },
    "R02": {
        Role.ORG_ADMIN: {"C": "tenant", "R": "tenant", "U": "tenant", "D": "tenant"},
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "own"},
        Role.ME_OFFICER: {"R": "own"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"A": "assigned"},
    },
    "R03": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.TRAINING_MANAGER: {"C": "tenant", "R": "assigned", "U": "assigned", "D": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R04": {
        Role.ORG_ADMIN: {"C": "tenant", "U": "tenant", "D": "tenant"},
        Role.TRAINING_MANAGER: {"C": "assigned", "U": "assigned"},
        Role.TRAINER: {"R": "own"},
        Role.ME_OFFICER: {"R": "own"},
        Role.EXPERT_APPROVER: {"R": "own"},
    },
    "R05": {
        Role.TRAINING_MANAGER: {"C": "assigned", "U": "assigned", "R": "assigned", "A": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"C": "assigned", "R": "assigned"},
        Role.TRAINEE: {"R": "own"},
    },
    "R06": {
        Role.TRAINING_MANAGER: {"C": "assigned"},
        Role.ME_OFFICER: {"A": "assigned"},
        Role.EXPERT_APPROVER: {"A": "assigned"},
    },
    "R07": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"C": "assigned", "U": "assigned", "R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"R": "assigned", "A": "assigned"},
    },
    "R08": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"C": "assigned", "U": "assigned"},
        Role.ME_OFFICER: {"R": "assigned", "U": "assigned"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"A": "assigned"},
    },
    "R09": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"C": "tenant", "U": "tenant"},
        Role.EXPERT_APPROVER: {"A": "tenant"},
    },
    "R10": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.ME_OFFICER: {"C": "assigned", "R": "assigned"},
    },
    "R11": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"C": "assigned"},
        Role.ME_OFFICER: {"R": "assigned", "U": "assigned", "C": "assigned", "A": "assigned"},
        Role.TRAINEE: {"C": "own"},
        Role.EXPERT_APPROVER: {"A": "assigned"},
    },
    "R12": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R13": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R14": {
        Role.ME_OFFICER: {"R": "assigned"},
        Role.TRAINEE: {"C": "own", "R": "own"},
    },
    "R15": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"C": "assigned", "R": "assigned", "U": "assigned"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R16": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R17": {
        Role.ORG_ADMIN: {"A": "tenant"},
        Role.TRAINING_MANAGER: {"A": "assigned"},
        Role.ME_OFFICER: {"A": "assigned"},
        Role.EXPERT_APPROVER: {"A": "assigned"},
    },
    "R18": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.TRAINING_MANAGER: {"C": "assigned", "U": "assigned", "D": "assigned"},
        Role.TRAINER: {"R": "assigned", "U": "own"},
        Role.ME_OFFICER: {"R": "assigned", "U": "own"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R19": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"C": "assigned", "U": "assigned"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R20": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"R": "assigned", "A": "assigned"},
    },
    "R21": {
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned", "A": "assigned"},
        Role.TRAINEE: {"C": "own", "R": "own"},
        Role.EXPERT_APPROVER: {"A": "assigned"},
    },
    "R22": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.TRAINING_MANAGER: {"C": "assigned", "R": "assigned"},
        Role.TRAINER: {"R": "assigned"},
        Role.ME_OFFICER: {"C": "assigned", "R": "assigned"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R23": {
        Role.ME_OFFICER: {"X": "assigned"},
    },
    "R24": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.TRAINING_MANAGER: {"R": "assigned"},
        Role.ME_OFFICER: {"R": "assigned"},
        Role.TRAINEE: {"R": "own"},
        Role.EXPERT_APPROVER: {"R": "assigned"},
    },
    "R25": {
        Role.ORG_ADMIN: {"R": "tenant"},
        Role.ME_OFFICER: {"C": "assigned", "U": "assigned", "R": "assigned"},
        Role.EXPERT_APPROVER: {"R": "assigned", "A": "assigned"},
    },
}


def principal(role, user=USER):
    return Principal(TENANT, user, role, "synthetic-session", 1)


def resource(resource_type, *, user=USER, owner=None, program=PROGRAM,
             cohort=COHORT, state="ready", privacy="L2", parties=frozenset(),
             tenant=TENANT, group=None, redaction=None, subject=None,
             created_by=None):
    return Resource(tenant, resource_type, "synthetic-resource", program, cohort,
                    owner, state, privacy, parties, group, redaction, subject,
                    created_by)


def make_grant(**changes):
    base = Grant(
        grant_id=GRANT_ID, tenant_id=TENANT, grant_type=GrantType.TEACH,
        grantee_user_id=USER, grantee_role=Role.TRAINER,
        requested_by=ADMIN_ID, requester_role=Role.ORG_ADMIN,
        approved_by=REVIEWER_ID,
        scope=GrantScope(frozenset({PROGRAM}), frozenset({COHORT})),
        purpose_code="TEACHING_SUPPORT", evidence_ref="synthetic-evidence",
        valid_from=NOW - timedelta(minutes=5), valid_to=NOW + timedelta(hours=1),
        status=GrantStatus.ACTIVE, audit_ref=AUDIT_REF,
    )
    return replace(base, **changes)


def grant_audit(tenant, reference, grant_id):
    return (tenant, reference, grant_id) == (TENANT, AUDIT_REF, GRANT_ID)


def config_audit(tenant, reference, resource_id):
    return (tenant, reference, resource_id) == (TENANT, CONFIG_AUDIT, "R01")


class Reader:
    def __init__(self):
        self.rows = ()
        self.calls = 0

    def set(self, *, user=USER, program=PROGRAM, cohort=COHORT, duty=DUTY,
            revoked_at=None, group=None):
        self.rows = (StaffAssignmentView(
            TENANT, user, program, cohort, duty, NOW - timedelta(minutes=5),
            None, revoked_at, group),)

    def assignments(self, *, tenant_id, user_id, as_of):
        self.calls += 1
        return self.rows


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.audit = []
        self.reader = Reader()
        self.reader.set()

    def arguments(self, **changes):
        return {
            "principal": principal(Role.TRAINER), "action": "R",
            "purpose": "teaching", "as_of": NOW,
            "features": FeatureFlags(False, False, False),
            "assignments": self.reader, "assignment_duty": DUTY,
            "grant": None, "resolve_audit_reference": grant_audit,
            "fresh_step_up": False, "authority_current": lambda *args: False,
            "artifact_parties": frozenset(), "eligible_reviewers": frozenset(),
            "record_event": self.audit.append, **changes,
        }

    def decide(self, **changes):
        target = changes.pop("resource", resource("R12", owner=USER))
        return authorize(resource=target, **self.arguments(**changes))

    def query(self, **changes):
        arguments = {
            "principal": principal(Role.TRAINER), "resource_type": "R12",
            "purpose": "teaching", "as_of": NOW,
            "features": FeatureFlags(False, False, False),
            "assignments": self.reader, "assignment_duty": DUTY,
            "grant": None, "resolve_audit_reference": grant_audit,
            "fresh_step_up": False, "artifact_parties": frozenset(),
            "record_event": self.audit.append,
        }
        arguments.update(changes)
        return authorize_list(**arguments)

    def check_grant(self, grant=None, **changes):
        return review_grant(**{
            "grant": grant or make_grant(status=GrantStatus.AWAITING_DECISION),
            "actor": principal(Role.EXPERT_APPROVER, REVIEWER_ID), "as_of": NOW,
            "authority_current": lambda actor, proposed, now: True,
            "resolve_audit_reference": grant_audit,
            "fresh_step_up": True, "record_event": self.audit.append, **changes,
        })

    def config(self, revision=None, **changes):
        return review_config_revision(**{
            "revision": revision or ConfigRevision(
                1, 2, 10, False, False, CONFIG_AUDIT),
            "principal": principal(Role.ORG_ADMIN), "current_version": 1,
            "threshold_floor": 5, "independent_approval": True,
            "risk_review_recorded": True,
            "institutional_authorization_recorded": True, "as_of": NOW,
            "resolve_audit_reference": config_audit, "fresh_step_up": True,
            "record_event": self.audit.append, **changes,
        })

    def test_01_canonical_matrix_is_complete_and_matches_the_independent_table(self):
        self.assertEqual(policy.CANONICAL_BUNDLE.version, "qisha-access-matrix-1.0.0")
        expected_count = sum(len(actions) for roles in EXPECTED_MATRIX.values()
                             for actions in roles.values())
        self.assertEqual(len(policy.CANONICAL_BUNDLE.cells), expected_count)
        for resource_type, roles in EXPECTED_MATRIX.items():
            for role in Role:
                for action in Action:
                    with self.subTest(resource_type=resource_type, role=role,
                                      action=action):
                        cell = policy.CANONICAL_BUNDLE.cell(role, resource_type, action)
                        expected = roles.get(role, {}).get(action.value)
                        if expected is None:
                            self.assertIsNone(cell)
                        else:
                            self.assertIsNotNone(cell)
                            self.assertEqual(cell.scope.value, expected)

    def r15_read(self, **changes):
        return self.decide(**{
            "principal": principal(Role.ME_OFFICER),
            "resource": resource("R15"),
            "action": "R",
            "purpose": "API-F-04",
            "assignment_duty": "me",
            "authority_current": lambda *args: True,
            **changes,
        })

    def test_r15_me_aggregate_read_requires_exact_current_scope_and_audit(self):
        self.reader.set(duty="me")
        current_checks = []

        def current(actor, target, checked_at):
            current_checks.append((actor, target, checked_at))
            return True

        target = resource("R15")
        result = self.r15_read(resource=target, authority_current=current)
        self.assertEqual(result.decision, Decision.PERMIT)
        self.assertEqual(current_checks, [(principal(Role.ME_OFFICER), target, NOW)])
        self.assertEqual(result.matched_rule_id, "R15:MEOfficer:R")
        obligations = result.obligations
        self.assertEqual(obligations.projection_profile, "P-AGG")
        self.assertTrue(obligations.suppress_required)
        self.assertEqual(obligations.suppression_floor, 5)
        self.assertTrue(obligations.complementary_suppression)
        self.assertTrue(obligations.audit_required)
        scope = obligations.scope_predicate
        self.assertEqual(scope.tenant_id, TENANT)
        self.assertEqual(scope.user_id, USER)
        self.assertEqual(scope.program_ids, frozenset({PROGRAM}))
        self.assertEqual(scope.cohort_ids, frozenset({COHORT}))
        self.assertFalse(scope.group_ids)
        self.assertEqual(len(self.audit), 1)
        self.assertEqual(self.audit[0].outcome, AuditOutcome.PERMITTED)
        self.assertEqual(self.audit[0].event_type, "access.decision")
        self.assertEqual(self.audit[0].resource_type, "R15")

        def audit_unavailable(event):
            raise RuntimeError("synthetic audit failure")

        for record in (None, lambda event: False, audit_unavailable):
            with self.subTest(record=record):
                result = self.r15_read(record_event=record)
                self.assertEqual(result.decision, Decision.DENY)
                self.assertEqual(result.reason_code, ReasonCode.AUDIT_UNAVAILABLE)

    def test_r15_me_aggregate_read_denies_non_endpoint_and_inexact_authority(self):
        self.reader.set(duty="me")
        for changes in (
            {"principal": None},
            {"principal": principal(Role.TRAINEE)},
            {"principal": principal(Role.ME_OFFICER, "different-officer")},
            {"principal": replace(principal(Role.ME_OFFICER), session_id="")},
            {"resource": resource("R15", tenant=OTHER)},
            {"resource": resource("R15", program="other-program")},
            {"resource": resource("R15", cohort="other-cohort")},
            {"resource": resource("R15", program=None)},
            {"resource": resource("R15", cohort=None)},
            {"resource": resource("R15", group=GROUP)},
            {"purpose": "unrelated"},
            {"individual": True},
            {"individual": None},
            {"assignment_duty": "trainer"},
            {"authority_current": None},
            {"authority_current": lambda *args: False},
            {"authority_current": lambda *args: 1},
        ):
            with self.subTest(changes=changes):
                self.assertIsNot(self.r15_read(**changes).decision, Decision.PERMIT)
        self.assertIsNot(self.query(
            principal=principal(Role.ME_OFFICER), resource_type="R15",
            purpose="API-F-04", program_id=PROGRAM, cohort_id=COHORT,
            assignment_duty="me",
        ).decision, Decision.PERMIT)
        self.assertTrue(self.audit)
        self.assertNotIn(AuditOutcome.PERMITTED, [event.outcome for event in self.audit])

    def test_r15_me_aggregate_read_denies_missing_expired_or_revoked_assignment(self):
        self.reader.set(duty="me")
        assignment, = self.reader.rows
        for rows in (
            (),
            (replace(assignment, duty="trainer"),),
            (replace(assignment, tenant_id=OTHER),),
            (replace(assignment, group_id=GROUP),),
            (replace(assignment, valid_from=NOW + timedelta(seconds=1)),),
            (replace(assignment, valid_until=NOW),),
            (replace(assignment, revoked_at=NOW),),
        ):
            with self.subTest(rows=rows):
                self.reader.rows = rows
                self.assertIsNot(self.r15_read().decision, Decision.PERMIT)

    def test_r15_me_manual_commands_and_r14_redacted_reads_are_preserved(self):
        self.reader.set(duty="me")
        me = principal(Role.ME_OFFICER)
        for action in ("C", "U"):
            with self.subTest(action=action):
                self.assertEqual(self.decide(
                    principal=me, resource=resource("R15"), action=action,
                    purpose="manual-feedback-triage", assignment_duty="me",
                ).decision, Decision.PERMIT)
        for redaction, expected in ((None, Decision.DENY), ("redacted", Decision.PERMIT)):
            with self.subTest(redaction=redaction):
                self.assertEqual(self.decide(
                    principal=me, resource=resource("R14", redaction=redaction),
                    assignment_duty="me",
                ).decision, expected)
        self.assertIsNot(self.decide(
            principal=principal(Role.ORG_ADMIN), resource=resource("R14", redaction="redacted"),
            assignment_duty="me",
        ).decision, Decision.PERMIT)

    def test_02_fail_closed_tenant_privacy_flags_and_policy_version(self):
        self.assertEqual(self.decide(principal=None).decision, Decision.DENY)
        self.assertEqual(self.decide(resource=resource("R12", tenant=OTHER)).decision,
                         Decision.NOT_FOUND)
        self.assertEqual(self.decide(resource=resource("R12", privacy="L3")).decision,
                         Decision.DENY)
        self.assertEqual(self.decide(features=FeatureFlags(True, False, False)).decision,
                         Decision.DENY)
        self.assertEqual(self.decide(features=FeatureFlags(False, True, False)).decision,
                         Decision.DENY)
        self.assertEqual(self.decide(policy_version="other-version").decision,
                         Decision.DENY)
        self.assertEqual(self.decide(as_of=datetime(2030, 1, 1)).decision,
                         Decision.DENY)
        for result in (self.decide(principal=None),
                       self.decide(resource=resource("R12", tenant=OTHER))):
            self.assertIsInstance(result, policy.PolicyResult)
            self.assertIsInstance(self.audit[-1], AuditEvent)
            self.assertEqual(self.audit[-1].policy_version, policy.POLICY_VERSION)

    def test_03_grant_approval_requires_independence_authority_step_up_and_audit(self):
        self.assertEqual(self.check_grant().decision, Decision.PERMIT)
        self.assertEqual(self.check_grant(fresh_step_up=False).decision,
                         Decision.REAUTH_REQUIRED)
        for changes in (
            {"actor": principal(Role.TRAINER, REVIEWER_ID)},
            {"actor": principal(Role.EXPERT_APPROVER, ADMIN_ID)},
            {"actor": principal(Role.EXPERT_APPROVER, "other-expert")},
            {"authority_current": lambda *args: False},
            {"resolve_audit_reference": lambda *args: False},
            {"grant": make_grant(status=GrantStatus.ACTIVE)},
            {"grant": make_grant(approved_by=ADMIN_ID)},
            {"grant": make_grant(grantee_user_id=REVIEWER_ID)},
            {"grant": make_grant(requester_role=Role.TRAINING_MANAGER)},
            {"grant": make_grant(valid_to=NOW)},
            {"grant": make_grant(revoked_at=NOW)},
        ):
            with self.subTest(fields=tuple(changes)):
                self.assertEqual(self.check_grant(**changes).decision, Decision.DENY)
        self.assertFalse(hasattr(policy, "filter_visible"))

    def test_04_grant_type_scope_purpose_and_lifecycle_are_enforced(self):
        rules = self.arguments(
            purpose="TEACHING_SUPPORT",
            grant=make_grant(),
        )
        self.assertEqual(authorize(resource=resource("R12", owner=USER),
                                   **rules).decision, Decision.PERMIT)
        for grant in (
            None,
            make_grant(status=GrantStatus.REVOKED),
            make_grant(valid_from=NOW + timedelta(minutes=1)),
            make_grant(valid_to=NOW),
            make_grant(revoked_at=NOW),
            make_grant(revoke_reason_code="synthetic-revocation"),
            make_grant(grant_type=GrantType.QUALITY, grantee_role=Role.TRAINER),
            make_grant(scope=GrantScope(frozenset({PROGRAM}), frozenset({"other"}))),
            make_grant(scope=GrantScope(frozenset({"other"}), frozenset({COHORT}))),
            make_grant(purpose_code="QUALITY_ASSURANCE"),
            make_grant(grantee_user_id="other-user"),
            make_grant(grantee_role=Role.ME_OFFICER),
            make_grant(audit_ref="unknown"),
        ):
            with self.subTest(grant=getattr(grant, "grant_type", None)):
                self.assertEqual(authorize(resource=resource("R12", owner=USER),
                                           **{**rules, "grant": grant}).decision,
                                 Decision.DENY)
        with self.subTest("wrong action"):
            self.assertEqual(authorize(resource=resource("R12", owner=USER),
                                       **{**rules, "action": "C"}).decision,
                             Decision.DENY)
        with self.subTest("self-grant still needs a different approver"):
            self.assertEqual(self.check_grant(
                grant=make_grant(status=GrantStatus.AWAITING_DECISION,
                                 grantee_user_id=ADMIN_ID,
                                 requested_by=ADMIN_ID,
                                 requester_role=Role.ORG_ADMIN,
                                 approved_by=REVIEWER_ID)).decision,
                             Decision.PERMIT)

    def test_05_query_authorization_derives_scope_from_assignments(self):
        self.reader.set()
        result = self.query(resource_type="R03", purpose="program_read",
                            program_id=PROGRAM, cohort_id=COHORT)
        self.assertEqual(result.decision, Decision.PERMIT)
        predicate = result.obligations.scope_predicate
        self.assertEqual(predicate.kind, policy.Scope.ASSIGNED)
        self.assertEqual(predicate.tenant_id, TENANT)
        self.assertEqual(predicate.program_ids, frozenset({PROGRAM}))
        self.assertEqual(predicate.cohort_ids, frozenset({COHORT}))
        self.assertEqual(predicate.group_ids, frozenset())
        self.assertTrue(predicate.allow_ungrouped_group)
        self.assertEqual(predicate.duty, DUTY)
        self.assertIsNotNone(result.obligations.projection_profile)
        self.assertFalse(result.obligations.suppress_required)
        self.assertEqual(self.reader.calls, 1)

        unfiltered = self.query(resource_type="R03", purpose="program_read")
        self.assertEqual(unfiltered.decision, Decision.PERMIT)
        self.assertEqual(unfiltered.obligations.scope_predicate.program_ids,
                         frozenset({PROGRAM}))
        self.assertEqual(unfiltered.obligations.scope_predicate.cohort_ids,
                         frozenset({COHORT}))

        self.assertEqual(self.query(resource_type="R03", purpose="program_read",
                                    program_id="other-program").decision,
                         Decision.NOT_FOUND)
        self.assertEqual(self.query(resource_type="R03", purpose="program_read",
                                    cohort_id="other-cohort").decision,
                         Decision.NOT_FOUND)
        self.reader.rows = ()
        self.assertEqual(self.query(resource_type="R03",
                                    purpose="program_read").decision,
                         Decision.NOT_FOUND)

        class BrokenReader:
            def assignments(self, **kwargs):
                raise RuntimeError("assignment read failed")

        self.assertEqual(self.query(resource_type="R03", purpose="program_read",
                                    assignments=BrokenReader()).decision,
                         Decision.DENY)

    def test_06_sod_is_person_based_and_pending_when_no_alternative_exists(self):
        parties = frozenset({USER})
        self.reader.rows = self.reader.rows + (StaffAssignmentView(
            TENANT, "independent-expert", PROGRAM, COHORT, DUTY,
            NOW - timedelta(minutes=5), None, None),)
        base = self.arguments(
            principal=principal(Role.EXPERT_APPROVER), action="A",
            resource=resource("R17", parties=parties),
            artifact_parties=parties, eligible_reviewers=frozenset({USER}),
            fresh_step_up=True,
        )
        self.assertEqual(authorize(**base).decision, Decision.DENY)
        switched = self.arguments(
            principal=principal(Role.TRAINING_MANAGER), action="A",
            resource=resource("R17", parties=parties),
            artifact_parties=parties, eligible_reviewers=frozenset({USER}),
            fresh_step_up=True,
        )
        self.assertEqual(authorize(**switched).decision, Decision.DENY)
        pending = self.arguments(
            principal=principal(Role.EXPERT_APPROVER, "independent-expert"),
            action="A", resource=resource("R17", parties=parties),
            artifact_parties=parties, eligible_reviewers=frozenset({USER}),
            fresh_step_up=True,
        )
        self.assertEqual(authorize(**pending).decision, Decision.PENDING_REVIEWER)
        allowed = self.arguments(
            principal=principal(Role.EXPERT_APPROVER, "independent-expert"),
            action="A", resource=resource("R17", parties=parties),
            artifact_parties=parties,
            eligible_reviewers=frozenset({USER, "independent-expert"}),
            fresh_step_up=True,
        )
        self.assertEqual(authorize(**allowed).decision, Decision.PERMIT)

    def test_07_od05_configuration_never_permits_even_with_all_flags(self):
        for revision in (
            ConfigRevision(1, 2, 10, False, False, CONFIG_AUDIT),
            ConfigRevision(1, 2, 5, False, False, CONFIG_AUDIT),
            ConfigRevision(1, 2, 99, False, False, CONFIG_AUDIT),
            ConfigRevision(1, 2, 10, True, False, CONFIG_AUDIT),
            ConfigRevision(1, 2, 10, False, True, CONFIG_AUDIT),
            ConfigRevision(1, 2, 3, False, False, CONFIG_AUDIT),
        ):
            with self.subTest(revision=revision):
                result = self.config(revision)
                self.assertEqual(result.decision, Decision.DENY)
                self.assertNotEqual(result.reason_code, ReasonCode.PERMITTED)
                self.assertIsInstance(self.audit[-1], AuditEvent)
                self.assertEqual(self.audit[-1].policy_version, policy.POLICY_VERSION)
        self.assertEqual(self.config(independent_approval=False).decision, Decision.DENY)
        self.assertEqual(self.config(risk_review_recorded=False).decision, Decision.DENY)
        self.assertEqual(self.config(institutional_authorization_recorded=False).decision,
                         Decision.DENY)
        self.assertEqual(self.config(fresh_step_up=False).reason_code,
                         ReasonCode.STEP_UP_REQUIRED)
        event = self.audit[-1]
        self.assertEqual(event.tenant_id, TENANT)
        self.assertEqual(event.actor_id, USER)
        self.assertEqual(event.actor_role, "OrgAdmin")
        self.assertEqual(event.reference, CONFIG_AUDIT)
        self.assertEqual(event.before_reference, "config_version:1")
        self.assertEqual(event.after_reference, "config_version:2")
        self.assertEqual(event.versions, ("1", "2"))
        self.assertEqual(self.config(principal=principal(Role.TRAINER)).decision,
                         Decision.DENY)
        self.assertEqual(self.config(revision=ConfigRevision(
            2, 3, 10, False, False, CONFIG_AUDIT)).decision, Decision.DENY)
        self.assertEqual(self.config(revision=ConfigRevision(
            1, 1, 10, False, False, CONFIG_AUDIT)).decision, Decision.DENY)
        self.assertEqual(self.config(resolve_audit_reference=lambda *args: False).decision,
                         Decision.DENY)

    def test_08_role_switch_is_explicit_and_requires_step_up_for_sensitive_target(self):
        assigned = frozenset({Role.TRAINER, Role.EXPERT_APPROVER})
        for changes in (
            {"target_role": Role.EXPERT_APPROVER, "assigned_roles": frozenset({Role.TRAINER})},
            {"target_role": Role.TRAINER, "assigned_roles": assigned},
            {"target_role": "ExpertApprover", "assigned_roles": assigned},
            {"target_role": Role.EXPERT_APPROVER, "assigned_roles": assigned,
             "fresh_step_up": False},
            {"target_role": Role.EXPERT_APPROVER,
             "assigned_roles": frozenset({Role.EXPERT_APPROVER}),
             "fresh_step_up": True},
        ):
            with self.subTest(fields=tuple(changes)):
                arguments = {"fresh_step_up": True, **changes}
                result = role_switch_decision(
                    principal=principal(Role.TRAINER), as_of=NOW,
                    record_event=self.audit.append, **arguments)
                self.assertIn(result.decision, (Decision.DENY, Decision.REAUTH_REQUIRED))
        switched = role_switch_decision(
            principal=principal(Role.TRAINER), target_role=Role.EXPERT_APPROVER,
            assigned_roles=assigned, as_of=NOW, fresh_step_up=True,
            record_event=self.audit.append)
        self.assertEqual(switched.decision, Decision.PERMIT)
        self.assertTrue(switched.obligations.rotate_session_required)
        self.assertEqual(self.audit[-1].before_reference, "role:Trainer")
        self.assertEqual(self.audit[-1].after_reference, "role:ExpertApprover")

    def test_09_tm_individual_reads_require_the_exception_grant(self):
        manager = principal(Role.TRAINING_MANAGER)
        reader = Reader()
        reader.set(user=manager.user_id)
        summary = self.decide(principal=manager, assignments=reader)
        self.assertEqual(summary.decision, Decision.PERMIT)
        self.assertEqual(summary.obligations.projection_profile, "P-TM-SUMMARY")
        individual = self.decide(principal=manager, assignments=reader, individual=True)
        self.assertEqual(individual.decision, Decision.DENY)
        grant = make_grant(grant_type=GrantType.TM_INDIVIDUAL,
                           grantee_user_id=manager.user_id,
                           grantee_role=Role.TRAINING_MANAGER,
                           purpose_code="PROGRAM_MANAGEMENT")
        allowed = self.decide(principal=manager, assignments=reader, individual=True,
                              purpose="PROGRAM_MANAGEMENT", grant=grant)
        self.assertEqual(allowed.decision, Decision.PERMIT)

    def test_10_export_requires_flag_grant_suppression_and_step_up(self):
        me = principal(Role.ME_OFFICER)
        export_resource = resource("R23", owner=me.user_id)
        arguments = self.arguments(
            principal=me, action="X", purpose="AGGREGATE_EXPORT",
            grant=make_grant(
                grant_type=GrantType.EXPORT, grantee_user_id=me.user_id,
                grantee_role=Role.ME_OFFICER, purpose_code="AGGREGATE_EXPORT"),
            fresh_step_up=True, features=FeatureFlags(False, False, False),
        )
        self.assertEqual(authorize(resource=export_resource, **arguments).decision,
                         Decision.DENY)
        arguments["features"] = FeatureFlags(False, False, True)
        result = authorize(resource=export_resource, **arguments)
        self.assertEqual(result.decision, Decision.PERMIT)
        self.assertTrue(result.obligations.suppress_required)
        arguments["grant"] = None
        self.assertEqual(authorize(resource=export_resource, **arguments).decision,
                         Decision.DENY)
        arguments["grant"] = make_grant(
            grant_type=GrantType.EXPORT, grantee_user_id=me.user_id,
            grantee_role=Role.ME_OFFICER, purpose_code="AGGREGATE_EXPORT")
        arguments["fresh_step_up"] = False
        self.assertEqual(authorize(resource=export_resource, **arguments).decision,
                         Decision.REAUTH_REQUIRED)

    def test_11_request_only_orgadmin_and_no_individual_cells(self):
        admin = principal(Role.ORG_ADMIN)
        request = self.decide(
            principal=admin, action="C", resource=resource("R02", program=None,
                                                           cohort=None))
        self.assertEqual(request.decision, Decision.PERMIT)
        self.assertTrue(request.obligations.request_only)
        for resource_type in ("R12", "R20"):
            self.assertEqual(self.decide(principal=admin,
                                         resource=resource(resource_type,
                                                           program=None,
                                                           cohort=None)).decision,
                             Decision.DENY)

    def test_12_audit_failure_and_evidence_exceptions_deny(self):
        def boom(*args, **kwargs):
            raise RuntimeError("synthetic evidence down")

        class BrokenReader:
            def assignments(self, **kwargs):
                raise RuntimeError("assignment read failed")

        result = authorize(
            resource=resource("R12", owner=USER),
            **self.arguments(record_event=boom, grant=make_grant(),
                             purpose="TEACHING_SUPPORT"))
        self.assertEqual(result.decision, Decision.DENY)
        self.assertEqual(result.reason_code, ReasonCode.AUDIT_UNAVAILABLE)

        result = authorize(
            resource=resource("R12", owner=USER),
            **self.arguments(assignments=BrokenReader(), grant=make_grant(),
                             purpose="TEACHING_SUPPORT"))
        self.assertEqual(result.decision, Decision.NOT_FOUND)

        result = authorize(
            resource=resource("R12", owner=USER),
            **self.arguments(grant=make_grant(), purpose="TEACHING_SUPPORT",
                             resolve_audit_reference=boom))
        self.assertEqual(result.decision, Decision.DENY)

        result = authorize(
            resource=resource("R02", owner=USER),
            **self.arguments(principal=principal(Role.EXPERT_APPROVER), action="A",
                             purpose="account_decision", fresh_step_up=True,
                             artifact_parties=frozenset(),
                             eligible_reviewers=frozenset({USER}),
                             authority_current=boom))
        self.assertEqual(result.decision, Decision.DENY)

        result = authorize(
            resource=resource("R12", owner=USER),
            **self.arguments(grant=make_grant(), purpose="TEACHING_SUPPORT",
                             record_event=lambda event: False))
        self.assertEqual(result.decision, Decision.DENY)
        self.assertEqual(result.reason_code, ReasonCode.AUDIT_UNAVAILABLE)

    def test_13_decision_metadata_and_sanitized_event(self):
        result = self.decide(purpose="TEACHING_SUPPORT", grant=make_grant())
        self.assertEqual(result.policy_version, policy.POLICY_VERSION)
        self.assertEqual(result.matched_rule_id, "R12:Trainer:R")
        self.assertEqual(result.obligations.projection_profile, "P-TEACH-MIN")
        self.assertTrue(result.obligations.synthetic_label_required)
        event = self.audit[-1]
        self.assertEqual(event.outcome, AuditOutcome.PERMITTED)
        self.assertEqual(event.event_type, "access.decision")
        self.assertEqual(event.resource_type, "R12")
        self.assertEqual(event.policy_version, policy.POLICY_VERSION)
        self.assertIsNone(event.reason_code)
        for forbidden in ("token", "password", "content", "text"):
            self.assertNotIn(forbidden, {field for field in event.__dataclass_fields__})

    def test_15_sensitive_role_grant_activates_r02_expert_approval(self):
        expert = principal(Role.EXPERT_APPROVER, REVIEWER_ID)
        self.reader.set(user=REVIEWER_ID)
        grant = make_grant(
            grant_type=GrantType.SENSITIVE_ROLE,
            grantee_user_id=REVIEWER_ID, grantee_role=Role.EXPERT_APPROVER,
            purpose_code="ROLE_ADMIN", approved_by="synthetic-role-approver",
            status=GrantStatus.ACTIVE,
        )
        arguments = self.arguments(
            principal=expert, action="A", purpose="ROLE_ADMIN",
            resource=resource("R02", program=PROGRAM, cohort=COHORT, owner=None),
            grant=grant, fresh_step_up=True,
            authority_current=lambda *args: True,
            artifact_parties=frozenset(),
            eligible_reviewers=frozenset({REVIEWER_ID}),
        )
        self.assertEqual(authorize(**arguments).decision, Decision.PERMIT)
        missing = {**arguments, "grant": None}
        self.assertEqual(authorize(**missing).decision, Decision.DENY)
        self.assertEqual(authorize(**missing).reason_code, ReasonCode.GRANT_MISSING)
        no_authority = {**arguments, "authority_current": lambda *args: False}
        self.assertEqual(authorize(**no_authority).decision, Decision.DENY)
        self.assertEqual(authorize(**no_authority).reason_code,
                         ReasonCode.EVIDENCE_UNAVAILABLE)
        no_step_up = {**arguments, "fresh_step_up": False}
        self.assertEqual(authorize(**no_step_up).decision,
                         Decision.REAUTH_REQUIRED)
        self.assertEqual(authorize(**no_step_up).reason_code,
                         ReasonCode.STEP_UP_REQUIRED)

    def test_16_r11_expert_approval_is_person_based_sod_and_step_up(self):
        self.reader.set(user=REVIEWER_ID)
        expert = principal(Role.EXPERT_APPROVER, REVIEWER_ID)
        parties = frozenset({REVIEWER_ID})
        blocked = self.arguments(
            principal=expert, action="A", purpose="resolve_quarantine",
            resource=resource("R11", parties=parties),
            fresh_step_up=True, artifact_parties=parties,
            eligible_reviewers=frozenset({REVIEWER_ID, "other-expert"}),
        )
        self.assertEqual(authorize(**blocked).decision, Decision.DENY)
        self.assertEqual(authorize(**blocked).reason_code, ReasonCode.COI)
        allowed = self.arguments(
            principal=expert, action="A", purpose="resolve_quarantine",
            resource=resource("R11", parties=frozenset({USER})),
            fresh_step_up=True, artifact_parties=frozenset({USER}),
            eligible_reviewers=frozenset({REVIEWER_ID}),
        )
        self.assertEqual(authorize(**allowed).decision, Decision.PERMIT)
        no_step_up = {**allowed, "fresh_step_up": False}
        self.assertEqual(authorize(**no_step_up).decision, Decision.REAUTH_REQUIRED)

    def test_group_skill_review_uses_only_current_submitted_definition_authority(self):
        expert = principal(Role.EXPERT_APPROVER, REVIEWER_ID)
        submitted = resource("R07", state="submitted", group="group-a", created_by=USER)
        arguments = self.arguments(
            principal=expert, purpose="skill_definition_group_review",
            artifact_parties=frozenset({USER}), eligible_reviewers=frozenset({REVIEWER_ID}),
            assignment_duty="reviewer",
            authority_current=lambda actor, target, now: (actor, target, now) == (expert, submitted, NOW),
        )
        self.assertEqual(authorize(resource=submitted, **arguments).decision, Decision.PERMIT)
        self.assertEqual(authorize(resource=submitted, **{**arguments, "action": "A"}).decision,
                         Decision.REAUTH_REQUIRED)
        approved = authorize(resource=submitted, **{**arguments, "action": "A", "fresh_step_up": True})
        self.assertEqual(approved.decision, Decision.PERMIT)
        self.assertEqual(approved.obligations.scope_predicate.group_ids, frozenset({"group-a"}))

        self.reader.set(user=REVIEWER_ID, group="group-a", duty="reviewer")
        denied = authorize(resource=submitted, **{**arguments, "authority_current": None})
        self.assertEqual(denied.decision, Decision.NOT_FOUND)
        sibling = replace(submitted, group_id="group-b")
        self.assertEqual(authorize(resource=sibling, **arguments).decision, Decision.NOT_FOUND)
        for target in (
            replace(submitted, state="draft"),
            replace(submitted, state="approved"),
            replace(submitted, created_by=REVIEWER_ID),
        ):
            with self.subTest(target=target):
                verified = {**arguments, "authority_current": lambda *_: True}
                self.assertEqual(authorize(resource=target, **verified).decision, Decision.NOT_FOUND)

    def test_17_state_redaction_and_request_only_conditions_are_enforced(self):
        reviewer = principal(Role.TRAINER)
        draft = self.decide(principal=reviewer, action="U",
                            resource=resource("R07", state="draft"))
        self.assertEqual(draft.decision, Decision.PERMIT)
        accepted = self.decide(principal=reviewer, action="U",
                               resource=resource("R07", state="accepted"))
        self.assertEqual(accepted.decision, Decision.DENY)
        self.assertEqual(accepted.reason_code, ReasonCode.STATE_DENIED)
        request = self.decide(principal=reviewer, action="C",
                              resource=resource("R11", state="ready"))
        self.assertEqual(request.decision, Decision.PERMIT)
        self.assertTrue(request.obligations.request_only)

        manager = principal(Role.TRAINING_MANAGER)
        for state, expected in (("draft", Decision.DENY), ("accepted", Decision.PERMIT)):
            with self.subTest(state=state):
                result = self.decide(principal=manager, action="C",
                                     resource=resource("R18", state=state))
                self.assertEqual(result.decision, expected)

        me = principal(Role.ME_OFFICER, "synthetic-me")
        self.reader.set(user="synthetic-me")
        for redaction, expected in ((None, Decision.DENY),
                                    ("redacted", Decision.PERMIT)):
            with self.subTest(redaction=redaction):
                result = self.decide(
                    principal=me, resource=resource("R14", redaction=redaction))
                self.assertEqual(result.decision, expected)

    def test_18_group_scope_and_grant_intersection_are_not_wildcards(self):
        self.reader.set(group=GROUP)
        grant = make_grant(scope=GrantScope(
            frozenset({PROGRAM}), frozenset({COHORT}), frozenset({GROUP})))
        arguments = self.arguments(
            purpose="TEACHING_SUPPORT", grant=grant,
        )
        matching = resource("R12", owner=USER, group=GROUP)
        self.assertEqual(authorize(resource=matching, **arguments).decision,
                         Decision.PERMIT)
        other_group = resource("R12", owner=USER, group="other-group")
        self.assertEqual(authorize(resource=other_group, **arguments).decision,
                         Decision.NOT_FOUND)
        query = self.query(resource_type="R12", purpose="TEACHING_SUPPORT",
                           grant=grant, group_id=GROUP)
        self.assertEqual(query.decision, Decision.PERMIT)
        self.assertEqual(query.obligations.scope_predicate.group_ids,
                         frozenset({GROUP}))
        self.assertFalse(query.obligations.scope_predicate.allow_ungrouped_group)
        derived = self.query(resource_type="R12", purpose="TEACHING_SUPPORT",
                             grant=grant)
        self.assertEqual(derived.decision, Decision.PERMIT)
        self.assertEqual(derived.obligations.scope_predicate.group_ids,
                         frozenset({GROUP}))
        self.assertFalse(derived.obligations.scope_predicate.allow_ungrouped_group)
        wider = make_grant(scope=GrantScope(
            frozenset({"other-program"}), frozenset({COHORT})))
        self.assertEqual(self.query(resource_type="R12", purpose="TEACHING_SUPPORT",
                                    grant=wider).decision, Decision.NOT_FOUND)

        ungrouped = resource("R12", owner=USER, group=None)
        self.assertEqual(authorize(resource=ungrouped, **arguments).decision,
                         Decision.NOT_FOUND)
        self.reader.set()
        plain_grant = make_grant()
        plain_arguments = self.arguments(purpose="TEACHING_SUPPORT",
                                         grant=plain_grant)
        self.assertEqual(authorize(resource=ungrouped, **plain_arguments).decision,
                         Decision.PERMIT)
        self.assertEqual(authorize(resource=matching, **plain_arguments).decision,
                         Decision.NOT_FOUND)
        unfiltered = self.query(resource_type="R12", purpose="TEACHING_SUPPORT",
                                grant=plain_grant)
        self.assertEqual(unfiltered.decision, Decision.PERMIT)
        self.assertEqual(unfiltered.obligations.scope_predicate.group_ids,
                         frozenset())
        self.assertTrue(unfiltered.obligations.scope_predicate.allow_ungrouped_group)

    def test_19_own_scope_accepts_owner_subject_or_creator(self):
        trainee = principal(Role.TRAINEE)
        for field in ("owner", "subject", "created_by"):
            with self.subTest(field=field):
                result = self.decide(
                    principal=trainee,
                    resource=resource("R12", **{field: USER}),
                )
                self.assertEqual(result.decision, Decision.PERMIT)
        for field in ("subject", "created_by"):
            with self.subTest(field=field):
                result = self.decide(
                    principal=trainee,
                    resource=resource("R12", **{field: "other-user"}),
                )
                self.assertEqual(result.decision, Decision.NOT_FOUND)
        self.assertEqual(self.decide(principal=trainee,
                                    resource=resource("R12")).decision,
                         Decision.NOT_FOUND)

    def test_14_canonical_policy_cannot_be_injected_and_role_grants_stay_tenant_scoped(self):
        for function in (authorize, authorize_list, review_grant,
                         review_config_revision, role_switch_decision):
            self.assertNotIn("bundle", inspect.signature(function).parameters)
        grant = make_grant(
            grant_type=GrantType.SENSITIVE_ROLE, grantee_user_id=ADMIN_ID,
            grantee_role=Role.ORG_ADMIN, purpose_code="ROLE_ADMIN",
            scope=GrantScope(frozenset(), frozenset()),
            status=GrantStatus.AWAITING_DECISION,
        )
        self.assertEqual(self.check_grant(grant=grant).decision, Decision.PERMIT)
        self.assertEqual(self.check_grant(
            grant=replace(grant, approved_by=ADMIN_ID),
            actor=principal(Role.EXPERT_APPROVER, ADMIN_ID)).decision, Decision.DENY)

    def retention_proposal(self, **changes):
        target = changes.pop("resource", Resource(
            TENANT, "R01", None, None, None, None, "proposed", "L2"))
        return self.decide(**{
            "resource": target, "principal": principal(Role.ORG_ADMIN),
            "action": "U", "purpose": "retention_propose",
            "assignment_duty": None, "fresh_step_up": True, **changes})

    def test_20_retention_proposal_is_the_only_open_r01_update(self):
        # W04-04 section 4.1: retention_propose is R01 U:I for OrgAdmin, with SU-02.
        allowed = self.retention_proposal()
        self.assertEqual(allowed.decision, Decision.PERMIT)
        self.assertEqual(allowed.obligations.scope_predicate.kind.value, "tenant")
        for value in (False, None):
            stale = self.retention_proposal(fresh_step_up=value)
            self.assertEqual((stale.decision, stale.reason_code),
                             (Decision.REAUTH_REQUIRED, ReasonCode.STEP_UP_REQUIRED))
        for role in set(Role) - {Role.ORG_ADMIN}:
            with self.subTest(role=role):
                self.assertEqual(
                    self.retention_proposal(principal=principal(role)).reason_code,
                    ReasonCode.NO_RULE)
        for action in set(Action) - {Action.READ, Action.UPDATE}:
            with self.subTest(action=action):
                self.assertNotEqual(self.retention_proposal(action=action).decision,
                                    Decision.PERMIT)
        proposal = Resource(TENANT, "R01", None, None, None, None, "proposed", "L2")
        self.assertEqual(self.retention_proposal(
            resource=replace(proposal, tenant_id=OTHER)).decision, Decision.NOT_FOUND)

    def test_21_every_other_r01_update_stays_blocked_by_od05(self):
        proposal = Resource(TENANT, "R01", None, None, None, None, "proposed", "L2")
        blocked = [{"purpose": purpose} for purpose in (
            None, "", "governance", "API-G-05", "threshold", "RETENTION_PROPOSE",
            "retention_propose ", "retention_approve", "retention_activate",
            "import_discard", "P-11", "attempt-policies")]
        blocked += [{"resource": replace(proposal, **change)} for change in (
            {"resource_id": "synthetic-config"}, {"program_id": PROGRAM},
            {"cohort_id": COHORT}, {"group_id": GROUP}, {"state": "draft"},
            {"state": "ready"}, {"state": "approved"}, {"state": "active"})]
        blocked.append({"resource": resource("R01"), "purpose": "governance"})
        for change in blocked:
            for step_up in (True, False):
                with self.subTest(change=change, step_up=step_up):
                    result = self.retention_proposal(fresh_step_up=step_up, **change)
                    self.assertEqual((result.decision, result.reason_code),
                                     (Decision.DENY, ReasonCode.OD05_BLOCKED))
        self.assertEqual(self.config().reason_code, ReasonCode.OD05_BLOCKED)
        self.assertTrue(policy.CANONICAL_BUNDLE.cell(
            Role.ORG_ADMIN, "R01", Action.UPDATE).sensitive_config)


if __name__ == "__main__":
    unittest.main()
