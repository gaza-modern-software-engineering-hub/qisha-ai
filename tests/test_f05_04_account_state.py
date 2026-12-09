"""F05-04 M02 contract checks. All fixture values are SYNTHETIC TEST VALUES.

Covered remediation: REV-07-01 independent suspension approval and REV-07-06
account-state transition evidence. The effect journal below is an in-memory
simulation, not a database transaction, and never claims durable persistence.
"""

import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01.contracts import Role
from qisha.modules.m01 import session
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m02.account_state import (
    AccountStateRequest, DecisionActor, SuspensionReason, SuspensionTransition,
    decide_suspension, require_staff_assignment,
)
from qisha.modules.m02.authority import AuthorityScope, IndependentAuthority
from qisha.modules.m02.ports import StaffAssignmentView

# SYNTHETIC TEST VALUES. No institutional data, policy or duration.
SYNTHETIC_PASSWORD = "synthetic-password"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
ORIGIN = "https://qisha.example.test"
TENANT = "synthetic-tenant"
OTHER = "synthetic-other-tenant"
SUBJECT = "synthetic-subject"
REQUESTER = "synthetic-requester"
REVIEWER = "synthetic-reviewer"
ADMIN = "synthetic-admin"
SCOPE = "synthetic-account-scope"
POLICY = dict(
    idle_lifetime=timedelta(minutes=10),
    absolute_lifetime=timedelta(hours=1),
    pre_session_lifetime=timedelta(minutes=2),
    reauthentication_window=timedelta(minutes=3),
    mfa_option=session.MfaOption.TOTP,
    http_only=True,
    secure=True,
    same_site="Strict",
    same_site_exception=None,
    allowed_origins=frozenset({ORIGIN}),
    allow_referer_fallback=False,
    referer_fallback_reference=None,
)
REQUEST = AccountStateRequest(
    request_id="synthetic-request", tenant_id=TENANT, subject_id=SUBJECT,
    requester_id=REQUESTER, requester_role=Role.ORG_ADMIN, scope_ref=SCOPE,
    version=2, account_version=3, action="suspend", state="pending",
    expires_at=NOW + timedelta(minutes=1),
)
REVIEWER_IDENTITY = session.Identity(
    tenant_id=TENANT, user_id=REVIEWER, role=Role.EXPERT_APPROVER, auth_epoch=1
)
SUBJECT_IDENTITY = session.Identity(
    tenant_id=TENANT, user_id=SUBJECT, role=Role.TRAINER, auth_epoch=4
)
AUTHORITY = IndependentAuthority(
    tenant_id=TENANT, user_id=REVIEWER, role=Role.EXPERT_APPROVER,
    scope=AuthorityScope(institution_wide=False, scope_refs=frozenset({SCOPE})),
    valid_from=NOW - timedelta(minutes=5), valid_until=NOW + timedelta(hours=1),
    revoked_at=None, delegated_by=ADMIN, approval_reference="synthetic-audit-reference",
    independent=True, auth_epoch=1,
)
PROGRAM = "synthetic-program"
COHORT = "synthetic-cohort"
DUTY = "trainer"


class SyntheticAccount:
    def __init__(self):
        self.state = "active"
        self.version = 3
        self.auth_epoch = 4


class SyntheticEffectJournal:
    """In-memory simulation of the future atomic effect boundary."""

    def __init__(self, service, account, identities):
        self.service = service
        self.account = account
        self.identities = identities
        self.records = []
        self.audit = []
        self.fail_commit = False
        self.fail_audit = False

    def commit(self, request, actor, authority, success_event):
        if self.fail_commit:
            return False
        if self.fail_audit:
            raise RuntimeError("atomic audit write failed")
        if (self.account.version != request.account_version
                or self.account.state != "active"):
            return False
        if authority.scope.covers(request.scope_ref) is not True:
            return False
        before = (self.account.state, self.account.version, self.account.auth_epoch)
        self.account.state = "suspended"
        self.account.version += 1
        self.account.auth_epoch += 1
        self.identities.pop((request.tenant_id, request.subject_id), None)
        revoker = session.Identity(
            request.tenant_id, actor.user_id, actor.role, actor.auth_epoch)
        revoked = self.service.revoke_account(
            request.tenant_id, request.subject_id, actor=revoker)
        self.audit.append(success_event)
        transition = SuspensionTransition(
            request_id=request.request_id,
            account_reference=request.subject_id,
            before_state=before[0], after_state=self.account.state,
            before_version=before[1], after_version=self.account.version,
            before_auth_epoch=before[2], after_auth_epoch=self.account.auth_epoch,
            revoked_sessions=revoked, audit_reference=success_event.event_id,
        )
        self.records.append(transition)
        return transition


class AssignmentReader:
    def __init__(self):
        self.rows = (StaffAssignmentView(TENANT, SUBJECT, PROGRAM, COHORT, DUTY, NOW, None, None),)

    def assignments(self, *, tenant_id, user_id, as_of):
        return self.rows


class AccountStateTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.identities = {
            (TENANT, REVIEWER): REVIEWER_IDENTITY,
            (TENANT, SUBJECT): SUBJECT_IDENTITY,
        }
        self.audit = []
        self.service = session.SessionService(
            policy=session.SessionPolicy(**POLICY),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: self.identities.get((tenant, user)),
            authenticate=lambda handle, password: (
                self.identities.get((TENANT, handle))
                if password == SYNTHETIC_PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: password == SYNTHETIC_PASSWORD,
            verify_factor=lambda identity, option, proof: proof == "synthetic-factor",
            record_event=self.audit.append,
        )
        self.reviewer_session = self._sign_in(REVIEWER, Role.EXPERT_APPROVER)
        self.subject_session = self._sign_in(SUBJECT, Role.TRAINER)
        self.reviewer_session = self._step_up(self.reviewer_session)
        self.account = SyntheticAccount()
        self.journal = SyntheticEffectJournal(self.service, self.account, self.identities)
        self.actor = DecisionActor(
            tenant_id=TENANT, user_id=REVIEWER, role=Role.EXPERT_APPROVER,
            auth_epoch=1, session_id=self.reviewer_session.identifier,
        )

    def _sign_in(self, user, role):
        pre = self.service.issue_pre_session()
        proof = session.RequestProof(
            token=pre.csrf_token, origin=ORIGIN, referer=None, fetch_site="same-origin"
        )
        result = self.service.sign_in(
            pre_session_id=pre.identifier, handle=user, password=SYNTHETIC_PASSWORD,
            proof=proof,
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            result = self.service.complete_mfa(
                result.session.identifier, "synthetic-factor",
                session.RequestProof(
                    token=result.session.csrf_token, origin=ORIGIN,
                    referer=None, fetch_site="same-origin",
                ),
            )
        self.assertEqual(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def _step_up(self, issued):
        result = self.service.reauthenticate(
            issued.identifier, SYNTHETIC_PASSWORD,
            session.RequestProof(
                token=issued.csrf_token, origin=ORIGIN, referer=None, fetch_site="same-origin"
            ),
            factor_proof="synthetic-factor",
        )
        self.assertEqual(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def decide(self, **changes):
        arguments = {
            "request": REQUEST, "actor": self.actor, "authority": AUTHORITY,
            "if_match": 2, "account_version": self.account.version, "as_of": self.now,
            "fresh_step_up": lambda actor: self.service.has_fresh_step_up(actor.session_id),
            "commit_suspension": self.journal.commit,
            "record_audit": self.audit.append,
        }
        arguments.update(changes)
        return decide_suspension(**arguments)

    def test_01_unilateral_stale_conflicting_or_out_of_scope_decision_has_no_effect(self):
        for changes in (
            {"actor": replace(self.actor, user_id=REQUESTER)},
            {"actor": replace(self.actor, user_id=SUBJECT)},
            {"actor": replace(self.actor, tenant_id=OTHER)},
            {"actor": replace(self.actor, role=Role.TRAINING_MANAGER)},
            {"actor": replace(self.actor, auth_epoch=2)},
            {"authority": replace(AUTHORITY, scope=AuthorityScope(
                institution_wide=False, scope_refs=frozenset({"other-scope"})))},
            {"authority": replace(AUTHORITY, valid_until=NOW)},
            {"authority": replace(AUTHORITY, revoked_at=NOW)},
            {"authority": replace(AUTHORITY, independent=False)},
            {"authority": replace(AUTHORITY, delegated_by=REVIEWER)},
            {"authority": replace(AUTHORITY, approval_reference="")},
            {"fresh_step_up": lambda actor: False},
            {"if_match": None}, {"if_match": 1},
            {"account_version": 1},
            {"request": replace(REQUEST, state="expired")},
            {"request": replace(REQUEST, action="reactivate")},
            {"request": replace(REQUEST, requester_role=Role.TRAINING_MANAGER)},
            {"request": replace(REQUEST, request_id="")},
            {"as_of": REQUEST.expires_at},
            {"as_of": datetime(2030, 1, 1)},
        ):
            with self.subTest(fields=tuple(changes)):
                result = self.decide(**changes)
                self.assertFalse(result.permitted)
                self.assertIsNotNone(result.reason)
                self.assertEqual(self.journal.records, [])
                self.assertTrue(any(isinstance(event, AuditEvent) for event in self.audit))

    def test_02_independence_is_person_based_even_with_another_role(self):
        self.actor = replace(self.actor, role=Role.EXPERT_APPROVER)
        result = self.decide(request=replace(REQUEST, requester_id=REVIEWER))
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.INDEPENDENCE_VIOLATION)
        result = self.decide(request=replace(REQUEST, subject_id=REVIEWER))
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.INDEPENDENCE_VIOLATION)

    def test_03_authority_must_be_current_scoped_and_time_bound(self):
        broad = replace(AUTHORITY, scope=AuthorityScope(
            institution_wide=True, scope_refs=frozenset()))
        self.assertTrue(self.decide(authority=broad).permitted)
        self.assertEqual(len(self.journal.records), 1)

    def test_04_commit_conflict_is_a_denial_with_no_recorded_transition(self):
        self.journal.fail_commit = True
        result = self.decide()
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.COMMIT_CONFLICT)
        self.assertEqual(self.journal.records, [])
        self.assertEqual(self.journal.audit, [])
        self.assertFalse(any(event.event_type == "account_state.transition"
                             for event in self.audit))
        self.assertEqual(self.audit[-1].reason_code, "commit_conflict")

    def test_05_successful_transition_versions_epoch_revocation_and_audit(self):
        self.assertIsNotNone(self.service.current(self.subject_session.identifier))
        result = self.decide()
        self.assertTrue(result.permitted)
        self.assertEqual(result.authority_reference, AUTHORITY.approval_reference)
        self.assertEqual(len(self.journal.records), 1)
        record = self.journal.records[0]
        self.assertEqual((record.before_state, record.after_state), ("active", "suspended"))
        self.assertEqual((record.before_version, record.after_version), (3, 4))
        self.assertEqual((record.before_auth_epoch, record.after_auth_epoch), (4, 5))
        self.assertEqual(record.revoked_sessions, 1)
        self.assertFalse(record.database_transaction)
        self.assertEqual(record.request_id, REQUEST.request_id)
        self.assertEqual(record.policy_version, "qisha-account-state-1.0.0")
        self.assertIsNone(self.service.current(self.subject_session.identifier))
        success = self.journal.audit[-1]
        self.assertEqual(success.event_type, "account_state.transition")
        self.assertEqual(success.outcome, AuditOutcome.SUCCEEDED)
        self.assertEqual(success.reason_code, "account_suspended")
        self.assertEqual(success.reference, AUTHORITY.approval_reference)
        self.assertIn("account_version:3", success.before_reference)
        self.assertIn("account_version:4", success.after_reference)
        revocations = [event for event in self.audit
                       if event.action == "revoke_account"]
        self.assertEqual(len(revocations), 1)
        self.assertEqual(revocations[0].actor_id, REVIEWER)
        self.assertNotEqual(revocations[0].actor_id, SUBJECT)
        replay = self.decide()
        self.assertFalse(replay.permitted)
        self.assertEqual(replay.reason, SuspensionReason.VERSION_CONFLICT)
        self.assertEqual(len(self.journal.records), 1)

    def test_06_ordered_denial_does_not_masquerade_as_a_transition(self):
        result = self.decide(request=replace(REQUEST, state="expired"))
        self.assertFalse(result.permitted)
        self.assertEqual(self.journal.records, [])
        self.assertEqual(self.journal.audit, [])
        denial = self.audit[-1]
        self.assertEqual(denial.event_type, "account_state.decision")
        self.assertEqual(denial.outcome, AuditOutcome.DENIED)
        self.assertEqual(denial.reason_code, "request_not_pending")
        self.assertEqual(denial.resource_type, "R02")
        self.assertEqual(denial.resource_id, REQUEST.request_id)

    def test_07_invalid_inputs_fail_closed_without_raising(self):
        for changes in (
            {"request": None}, {"actor": None}, {"authority": None},
            {"commit_suspension": lambda *args: (_ for _ in ()).throw(RuntimeError("db down"))},
            {"fresh_step_up": lambda actor: (_ for _ in ()).throw(RuntimeError("session down"))},
        ):
            with self.subTest(fields=tuple(changes)):
                result = self.decide(**changes)
                self.assertFalse(result.permitted)
                self.assertEqual(self.journal.records, [])

    def test_08_ac204_same_session_denied_after_assignment_withdrawal_and_audited(self):
        reader = AssignmentReader()
        signed_in = self.service.current(self.subject_session.identifier)
        self.assertIsNotNone(signed_in)

        def protected_request():
            identity = self.service.current(self.subject_session.identifier)
            return require_staff_assignment(
                reader=reader, tenant_id=identity.tenant_id, user_id=identity.user_id,
                program_id=PROGRAM, cohort_id=COHORT, duty=DUTY, as_of=NOW,
                record_denial=self.audit.append,
            )

        self.assertTrue(protected_request())
        reader.rows = (replace(reader.rows[0], revoked_at=NOW),)
        self.assertFalse(protected_request())
        self.assertEqual(self.audit[-1], "staff_assignment_denied")

    def test_09_assignment_reader_failure_and_null_cohort_are_denied(self):
        class BrokenReader:
            def assignments(self, **kwargs):
                raise RuntimeError("read failed")

        denials = []
        self.assertFalse(require_staff_assignment(
            reader=BrokenReader(), tenant_id=TENANT, user_id=SUBJECT,
            program_id=PROGRAM, cohort_id=COHORT, duty=DUTY, as_of=NOW,
            record_denial=denials.append,
        ))
        self.assertEqual(denials, ["staff_assignment_denied"])
        reader = AssignmentReader()
        self.assertFalse(require_staff_assignment(
            reader=reader, tenant_id=TENANT, user_id=SUBJECT,
            program_id=PROGRAM, cohort_id=None, duty=DUTY, as_of=NOW,
            record_denial=denials.append,
        ))

    def test_10_ac253_all_subject_sessions_are_rejected_after_suspension(self):
        second = self._sign_in(SUBJECT, Role.TRAINER)
        result = self.decide()
        self.assertTrue(result.permitted)
        for issued in (self.subject_session, second):
            self.assertIsNone(self.service.current(issued.identifier))
        self.assertEqual(self.service.revoke_account(TENANT, SUBJECT), 0)

    def test_11_no_database_or_external_runtime_is_used(self):
        self.assertFalse(self.journal.records)
        self.assertFalse(getattr(self.journal, "database_transaction", False))
        result = self.decide()
        self.assertTrue(result.permitted)
        self.assertFalse(self.journal.records[0].database_transaction)

    def test_12_mismatched_transition_evidence_denies_without_success_claim(self):
        fabricated = SuspensionTransition(
            request_id="synthetic-other-request", account_reference=SUBJECT,
            before_state="active", after_state="suspended",
            before_version=3, after_version=4,
            before_auth_epoch=4, after_auth_epoch=5,
            revoked_sessions=1, audit_reference="synthetic-transition-audit",
        )
        events = []
        result = self.decide(commit_suspension=lambda *args: fabricated,
                             record_audit=events.append)
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.EVIDENCE_UNAVAILABLE)
        self.assertFalse(any(event.outcome is AuditOutcome.SUCCEEDED
                             for event in events))
        self.assertEqual(events[-1].reason_code, "evidence_unavailable")

    def test_13_atomic_audit_failure_leaves_no_effect_or_success_claim(self):
        self.journal.fail_audit = True
        result = self.decide()
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.COMMIT_CONFLICT)
        self.assertEqual(self.journal.records, [])
        self.assertEqual(self.journal.audit, [])
        self.assertEqual((self.account.state, self.account.version), ("active", 3))
        self.assertFalse(any(event.event_type == "account_state.transition"
                             for event in self.audit))

    def test_14_audit_tokens_and_transition_event_fail_closed(self):
        for request in (
            replace(REQUEST, request_id="REQ 001"),
            replace(REQUEST, tenant_id="tenant name"),
            replace(REQUEST, subject_id="synthet\u00efc-subject"),
        ):
            with self.subTest(fields=(request.request_id, request.tenant_id,
                                      request.subject_id)):
                result = self.decide(request=request)
                self.assertFalse(result.permitted)
                self.assertEqual(result.reason, SuspensionReason.INVALID_REQUEST)
                self.assertEqual(self.journal.records, [])
        result = self.decide(actor=replace(self.actor, user_id="reviewer name"))
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.INVALID_ACTOR)
        bad_authority = replace(AUTHORITY, approval_reference="board approval")
        result = self.decide(authority=bad_authority)
        self.assertFalse(result.permitted)
        self.assertEqual(result.reason, SuspensionReason.AUTHORITY_INVALID)
        self.assertEqual(self.journal.records, [])
        self.assertEqual(self.journal.audit, [])


if __name__ == "__main__":
    unittest.main()
