"""F05-04 M02 contract checks. All fixture values are SYNTHETIC TEST VALUES."""

import unittest
from dataclasses import replace
from datetime import timedelta

import test_f05_04_session as session_fixtures
from test_f05_04_session import NOW, TENANT, USER

from qisha.modules.m02.account_state import (
    AccountStateRequest, DecisionActor, decide_suspension, require_staff_assignment,
)
from qisha.modules.m02.ports import StaffAssignmentView

# SYNTHETIC TEST VALUES. No institutional data or policy values.
REQUEST = AccountStateRequest("synthetic-request", TENANT, USER, "synthetic-requester",
                              "synthetic-scope", 2, 3, "suspend", "pending", NOW + timedelta(minutes=1))
REVIEWER = DecisionActor(TENANT, "synthetic-reviewer")
PROGRAM = "synthetic-program"
COHORT = "synthetic-cohort"
DUTY = "trainer"


class AssignmentReader:
    def __init__(self):
        self.rows = (StaffAssignmentView(TENANT, USER, PROGRAM, COHORT, DUTY, NOW, None, None),)

    def assignments(self, *, tenant_id, user_id, as_of):
        return self.rows


class AccountStateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = session_fixtures.SessionTests()
        self.fixture.setUp()
        self.service = self.fixture.service
        self.audit = []
        self.effects = []

    def decide(self, **changes):
        return decide_suspension(**{
            "request": REQUEST, "actor": REVIEWER, "if_match": 2, "account_version": 3,
            "as_of": NOW,
            "current_authority": lambda actor, request: actor == REVIEWER,
            "fresh_step_up": lambda actor: True,
            "commit_suspension": self.commit_suspension,
            "record_denial": self.audit.append, **changes,
        })

    def commit_suspension(self, request, actor):
        self.effects.append((request, actor))
        self.fixture.identity = None
        self.service.revoke_account(request.tenant_id, request.subject_id)
        return True

    def test_01_unilateral_stale_conflicting_or_out_of_scope_decision_has_no_effect(self):
        for changes in (
            {"actor": DecisionActor(TENANT, REQUEST.requester_id)},
            {"actor": DecisionActor(TENANT, USER)},
            {"actor": DecisionActor("synthetic-other-tenant", REVIEWER.user_id)},
            {"current_authority": lambda actor, request: False},
            {"fresh_step_up": lambda actor: False},
            {"if_match": None}, {"if_match": 1}, {"account_version": 1},
            {"request": replace(REQUEST, state="expired")},
            {"as_of": REQUEST.expires_at},
            {"request": replace(REQUEST, action="reactivate")},
        ):
            with self.subTest(fields=tuple(changes)):
                self.assertFalse(self.decide(**changes))
                self.assertEqual(self.effects, [])
                self.assertEqual(self.audit[-1], "account_state_denied")

    def test_02_conflict_at_effect_boundary_is_a_denial(self):
        self.assertFalse(self.decide(commit_suspension=lambda request, actor: False))
        self.assertEqual(self.effects, [])
        self.assertEqual(self.audit, ["account_state_denied"])

    def test_03_ac204_same_session_denied_after_assignment_withdrawal_and_audited(self):
        reader = AssignmentReader()
        signed_in = self.fixture.login(self.service.issue_pre_session())

        def protected_request():
            identity = self.service.current(signed_in.identifier)
            return require_staff_assignment(
                reader=reader, tenant_id=identity.tenant_id, user_id=identity.user_id,
                program_id=PROGRAM, cohort_id=COHORT, duty=DUTY, as_of=NOW,
                record_denial=self.audit.append,
            )

        self.assertTrue(protected_request())
        reader.rows = (replace(reader.rows[0], revoked_at=NOW),)
        self.assertFalse(protected_request())
        self.assertEqual(self.audit, ["staff_assignment_denied"])

    def test_04_ac253_next_protected_passport_probe_rejects_old_sessions(self):
        sessions = [self.fixture.login(self.service.issue_pre_session()) for _ in range(2)]
        for signed_in in sessions:
            self.assertIsNotNone(self.service.current(signed_in.identifier))
        self.assertTrue(self.decide())
        self.assertEqual(self.effects, [(REQUEST, REVIEWER)])
        for signed_in in sessions:
            self.assertIsNone(self.service.current(signed_in.identifier))
        self.assertEqual(self.audit, [])
