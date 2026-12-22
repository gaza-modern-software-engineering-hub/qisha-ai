"""Synthetic M01 and R10 policy integration."""
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from test_f05_06_import_gate import ImportGateTests, NOW, PROGRAM, COHORT
from qisha.modules.m02.ports import import_access
from qisha.modules.m01.contracts import SessionCheck


class AccessTests(unittest.TestCase):
    def setUp(self):
        fixture = ImportGateTests()
        fixture.setUp()
        fixture.assignments.assignments.return_value = tuple(
            replace(row, duty="me") for row in fixture.assignments.assignments.return_value
        )
        self.actor = fixture.principal
        self.sessions = Mock()
        self.sessions.current.return_value = SimpleNamespace(
            tenant_id=self.actor.tenant_id, user_id=self.actor.user_id,
            role=self.actor.active_role, auth_epoch=self.actor.auth_epoch)
        self.sessions.has_fresh_step_up.return_value = True
        self.sessions.check_unsafe.return_value = SessionCheck.ALLOWED
        self.sessions.role_covers.return_value = True
        self.scope = dict(program_id=PROGRAM, cohort_id=COHORT)
        self.make = lambda: import_access(
            {"HTTP_COOKIE": "__Host-qisha_session=synthetic-session", "REQUEST_METHOD": "POST"},
            self.sessions, fixture.assignments, lambda: NOW, fixture.policy_events.append,
            lambda actor: (actor, "synthetic"), lambda *args: False)

    def test_current(self):
        access = self.make()
        self.assertTrue(access.permit(self.scope, "commit"))
        self.assertFalse(access.permit(dict(self.scope, cohort_id="foreign"), "commit"))
        self.sessions.has_fresh_step_up.return_value = False
        self.assertFalse(access.permit(self.scope, "commit"))
        self.assertTrue(access.permit(self.scope, "cancel"))
        self.sessions.current.return_value = None
        self.assertFalse(access.permit(self.scope, "read"))

    def test_escalation_requires_r11_scope_and_current_step_up(self):
        access = self.make()
        command = access.permit_quarantine_escalation
        self.assertTrue(command(self.scope, "case"))
        self.assertFalse(command(dict(self.scope, cohort_id="foreign"), "case"))
        self.assertFalse(command(dict(self.scope, group_id="group"), "case"))
        self.sessions.has_fresh_step_up.return_value = False
        self.assertFalse(command(self.scope, "case"))
        self.sessions.current.return_value = None
        self.assertFalse(command(self.scope, "case"))

    def test_csrf(self):
        self.sessions.check_unsafe.return_value = SessionCheck.CSRF_REJECTED
        with self.assertRaises(PermissionError):
            self.make()
