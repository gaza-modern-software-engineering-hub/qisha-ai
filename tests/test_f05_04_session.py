"""F05-04 M01 contract checks. All fixture values are SYNTHETIC TEST VALUES.

Covered remediation: REV-07-02 MFA policy, REV-07-03 SameSite direction,
REV-07-04 sanitized audit contracts and REV-07-05 typed session lifecycle.
No value here is an institutional operating setting.
"""

import dataclasses
import inspect
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01.contracts import Role
from qisha.modules.m01 import session
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

# SYNTHETIC TEST VALUES. These durations and settings supply no product defaults.
SYNTHETIC_PASSWORD = "synthetic-password"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
ORIGIN = "https://qisha.example.test"
TENANT = "synthetic-tenant"
USER = "synthetic-user"
POLICY = dict(
    idle_lifetime=timedelta(minutes=10),
    absolute_lifetime=timedelta(hours=1),
    pre_session_lifetime=timedelta(minutes=2),
    reauthentication_window=timedelta(minutes=3),
    mfa_option=session.MfaOption.DISABLED,
    http_only=True,
    secure=True,
    same_site="Strict",
    same_site_exception=None,
    allowed_origins=frozenset({ORIGIN}),
    allow_referer_fallback=False,
    referer_fallback_reference=None,
)
EXCEPTION = session.SameSiteException(
    flow_reference="synthetic-flow-reference",
    authorization_reference="synthetic-authorization-reference",
    independent_test_reference="synthetic-independent-test-reference",
)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.identity = session.Identity(TENANT, USER, Role.TRAINER, 1)
        self.assigned = frozenset({Role.TRAINER})
        self.audit = []
        self.configure_service()

    def configure_service(self, **changes):
        assigned_roles = changes.pop("assigned_roles", None)
        options = {**POLICY, **changes}
        self.service = session.SessionService(
            policy=session.SessionPolicy(**options),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: (
                self.identity if (tenant, user) == (TENANT, USER) else None
            ),
            authenticate=lambda handle, password: (
                self.identity
                if (handle, password) == ("synthetic-handle", SYNTHETIC_PASSWORD)
                else None
            ),
            reauthenticate_identity=lambda identity, password: (
                identity == self.identity and password == SYNTHETIC_PASSWORD
            ),
            verify_factor=lambda identity, option, proof: proof == "synthetic-factor",
            record_event=self.audit.append,
            assigned_roles=(assigned_roles
                            if assigned_roles is not None
                            else (lambda identity: self.assigned)),
        )

    def context(self, token, **changes):
        return session.RequestProof(**{
            "token": token, "origin": ORIGIN, "referer": None,
            "fetch_site": "same-origin", **changes,
        })

    def sign_in(self, pre=None, **changes):
        pre = pre or self.service.issue_pre_session()
        return self.service.sign_in(**{
            "pre_session_id": pre.identifier,
            "handle": "synthetic-handle", "password": SYNTHETIC_PASSWORD,
            "proof": self.context(pre.csrf_token), **changes,
        })

    def login(self, pre=None, **changes):
        result = self.sign_in(pre, **changes)
        self.assertEqual(result.status, session.SessionStatus.ACTIVE)
        self.assertIsNotNone(result.session)
        return result.session

    def login_pending_mfa(self, pre=None, **changes):
        result = self.sign_in(pre, **changes)
        self.assertEqual(result.status, session.SessionStatus.MFA_PENDING)
        return result.session

    def test_01_ac252_missing_or_invalid_session_denies_protected_access(self):
        for identifier in (None, 7, "", "   ", "synthetic-unknown-id", object()):
            with self.subTest(identifier=repr(identifier)):
                result = self.service.resolve(identifier)
                self.assertEqual(result.status, session.SessionStatus.UNAUTHENTICATED)
                self.assertIsNone(result.identity)
                self.assertIsNone(self.service.current(identifier))

    def test_02_csrf_missing_wrong_or_wrong_origin_is_denied(self):
        for changes in (
            {"token": None}, {"token": "synthetic-wrong-token"},
            {"origin": None}, {"origin": "https://other.example.test"},
            {"origin": "http://qisha.example.test"},
            {"origin": ORIGIN + "/path"},
            {"fetch_site": "cross-site"},
        ):
            with self.subTest(changes=changes):
                pre = self.service.issue_pre_session()
                token = changes.get("token", pre.csrf_token)
                context = self.context(token, **{k: v for k, v in changes.items() if k != "token"})
                result = self.sign_in(pre, proof=context)
                self.assertEqual(result.status, session.SessionStatus.CSRF_REJECTED)
                self.assertIsNone(result.session)
                self.assertEqual(self.audit[-1].event_type, "auth.csrf")
                self.assertEqual(self.audit[-1].reason_code, "csrf_rejected")

    def test_03_old_pre_session_and_rotated_tokens_cannot_be_reused(self):
        pre = self.service.issue_pre_session()
        initial = self.login(pre)
        self.assertEqual(self.sign_in(pre).status, session.SessionStatus.UNAUTHENTICATED)
        rotated = self.service.reauthenticate(
            initial.identifier, SYNTHETIC_PASSWORD, self.context(initial.csrf_token)
        )
        self.assertEqual(rotated.status, session.SessionStatus.ACTIVE)
        self.assertIsNone(self.service.current(initial.identifier))
        self.assertEqual(self.service.check_unsafe(
            rotated.session.identifier, self.context(initial.csrf_token)
        ), session.SessionCheck.CSRF_REJECTED)
        self.assertEqual(self.service.check_unsafe(
            rotated.session.identifier, self.context(rotated.session.csrf_token)
        ), session.SessionCheck.ALLOWED)

    def test_04_revoked_expired_or_stale_account_session_denies(self):
        signed_in = self.login()
        self.assertTrue(self.service.revoke_session(signed_in.identifier))
        self.assertFalse(self.service.revoke_session(signed_in.identifier))
        self.assertIsNone(self.service.current(signed_in.identifier))
        signed_in = self.login()
        self.now += POLICY["idle_lifetime"]
        self.assertEqual(self.service.resolve(signed_in.identifier).status,
                         session.SessionStatus.UNAUTHENTICATED)
        signed_in = self.login()
        self.identity = None
        self.assertEqual(self.service.resolve(signed_in.identifier).status,
                         session.SessionStatus.UNAUTHENTICATED)
        self.assertEqual(self.audit[-1].reason_code, "identity_changed")

    def test_05_absolute_lifetime_and_role_or_epoch_change_invalidate(self):
        self.configure_service(idle_lifetime=POLICY["absolute_lifetime"])
        signed_in = self.login()
        self.now += POLICY["absolute_lifetime"] - timedelta(seconds=1)
        self.assertIsNotNone(self.service.current(signed_in.identifier))
        self.now += timedelta(seconds=1)
        self.assertIsNone(self.service.current(signed_in.identifier))
        signed_in = self.login()
        self.identity = dataclasses.replace(self.identity, role=Role.ME_OFFICER)
        self.assertIsNone(self.service.current(signed_in.identifier))
        self.identity = session.Identity(TENANT, USER, Role.TRAINER, 1)
        signed_in = self.login()
        self.assigned = frozenset()
        self.assertIsNone(self.service.current(signed_in.identifier))
        self.assertEqual(self.audit[-1].reason_code, "role_invalid")
        self.identity = session.Identity(TENANT, USER, Role.TRAINER, 2)
        signed_in = self.login()
        self.identity = session.Identity(TENANT, USER, Role.TRAINER, 3)
        self.assertIsNone(self.service.current(signed_in.identifier))
        self.configure_service(
            idle_lifetime=POLICY["absolute_lifetime"],
            assigned_roles=lambda identity: (_ for _ in ()).throw(
                RuntimeError("assignment store down")),
        )
        signed_in = self.login()
        self.assertIsNone(self.service.current(signed_in.identifier))
        self.assertEqual(self.audit[-1].reason_code, "role_invalid")

    def test_06_mfa_is_required_for_sensitive_roles_and_pending_is_never_a_session(self):
        self.identity = session.Identity(TENANT, USER, Role.ME_OFFICER, 1)
        self.assigned = frozenset({Role.ME_OFFICER})
        self.configure_service(mfa_option=session.MfaOption.DISABLED)
        result = self.sign_in()
        self.assertEqual(result.status, session.SessionStatus.UNAUTHENTICATED)
        self.assertEqual(result.reason_code, session.AuthReasonCode.MFA_POLICY_DENIED)
        self.assertEqual(self.audit[-1].reason_code, "mfa_policy_denied")

        self.configure_service(mfa_option=session.MfaOption.TOTP)
        challenge = self.login_pending_mfa()
        self.assertIsNone(self.service.current(challenge.identifier))
        wrong = self.service.complete_mfa(
            challenge.identifier, "synthetic-wrong-factor", self.context(challenge.csrf_token)
        )
        self.assertEqual(wrong.status, session.SessionStatus.UNAUTHENTICATED)
        verified = self.service.complete_mfa(
            challenge.identifier, "synthetic-factor", self.context(challenge.csrf_token)
        )
        self.assertEqual(verified.status, session.SessionStatus.ACTIVE)
        self.assertNotEqual(verified.session.identifier, challenge.identifier)
        self.assertEqual(self.service.current(verified.session.identifier), self.identity)
        self.assertEqual(self.audit[-1].event_type, "auth.mfa")
        self.assertEqual(self.audit[-1].outcome, AuditOutcome.SUCCEEDED)

    def test_07_non_sensitive_role_does_not_require_a_factor(self):
        self.configure_service(mfa_option=session.MfaOption.TOTP)
        signed_in = self.login()
        self.assertEqual(self.service.current(signed_in.identifier), self.identity)
        rotated = self.service.reauthenticate(
            signed_in.identifier, SYNTHETIC_PASSWORD, self.context(signed_in.csrf_token)
        )
        self.assertEqual(rotated.status, session.SessionStatus.ACTIVE)
        self.assertTrue(self.service.has_fresh_step_up(rotated.session.identifier))

    def test_08_cookie_flags_and_same_site_direction_are_explicit(self):
        for name in POLICY:
            self.assertIs(inspect.signature(session.SessionPolicy).parameters[name].default,
                          inspect.Parameter.empty)
        cookie = self.login().cookie
        self.assertTrue(cookie.http_only)
        self.assertTrue(cookie.secure)
        self.assertEqual(cookie.same_site, "Strict")
        self.assertTrue(cookie.name.startswith("__Host-"))
        self.assertEqual(cookie.path, "/")
        self.assertIsNone(cookie.domain)
        for flag in ("http_only", "secure"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                session.SessionPolicy(**{**POLICY, flag: False})
        with self.assertRaises(ValueError):
            session.SessionPolicy(**{**POLICY, "same_site": "Lax"})
        with self.assertRaises(ValueError):
            session.SessionPolicy(**{**POLICY, "same_site": "None"})
        with self.assertRaises(ValueError):
            session.SessionPolicy(**{**POLICY, "same_site": "Strict",
                                     "same_site_exception": EXCEPTION})
        lax = session.SessionPolicy(**{**POLICY, "same_site": "Lax",
                                       "same_site_exception": EXCEPTION})
        self.assertEqual(lax.same_site, "Lax")

    def test_09_referer_exception_requires_documented_authorization(self):
        pre = self.service.issue_pre_session()
        proof = self.context(pre.csrf_token, origin=None, referer=ORIGIN + "/synthetic")
        self.assertEqual(self.sign_in(pre, proof=proof).status,
                         session.SessionStatus.CSRF_REJECTED)
        with self.assertRaises(ValueError):
            session.SessionPolicy(**{**POLICY, "allow_referer_fallback": True})
        self.configure_service(allow_referer_fallback=True,
                               referer_fallback_reference="synthetic-csrf-exception")
        pre = self.service.issue_pre_session()
        proof = self.context(pre.csrf_token, origin=None, referer=ORIGIN + "/synthetic")
        self.assertEqual(self.sign_in(pre, proof=proof).status, session.SessionStatus.ACTIVE)

    def test_10_step_up_window_uses_explicit_boundary_and_rotates(self):
        signed_in = self.login()
        self.assertFalse(self.service.has_fresh_step_up(signed_in.identifier))
        rotated = self.service.reauthenticate(
            signed_in.identifier, SYNTHETIC_PASSWORD, self.context(signed_in.csrf_token)
        )
        self.assertTrue(self.service.has_fresh_step_up(rotated.session.identifier))
        self.now += POLICY["reauthentication_window"]
        self.assertFalse(self.service.has_fresh_step_up(rotated.session.identifier))
        self.assertIsNotNone(self.service.current(rotated.session.identifier))

    def test_11_sensitive_reauthentication_requires_the_configured_factor(self):
        self.identity = session.Identity(TENANT, USER, Role.ME_OFFICER, 1)
        self.assigned = frozenset({Role.ME_OFFICER})
        self.configure_service(mfa_option=session.MfaOption.TOTP)
        challenge = self.login_pending_mfa()
        verified = self.service.complete_mfa(
            challenge.identifier, "synthetic-factor", self.context(challenge.csrf_token)
        )
        rejected = self.service.reauthenticate(
            verified.session.identifier, SYNTHETIC_PASSWORD,
            self.context(verified.session.csrf_token), factor_proof="wrong",
        )
        self.assertEqual(rejected.status, session.SessionStatus.UNAUTHENTICATED)
        accepted = self.service.reauthenticate(
            verified.session.identifier, SYNTHETIC_PASSWORD,
            self.context(verified.session.csrf_token), factor_proof="synthetic-factor",
        )
        self.assertEqual(accepted.status, session.SessionStatus.ACTIVE)

    def test_12_role_switch_validates_current_assignment_and_requires_step_up(self):
        self.assigned = frozenset({Role.TRAINER, Role.ME_OFFICER})
        self.configure_service(mfa_option=session.MfaOption.TOTP)
        signed_in = self.login()
        denied = self.service.switch_role(
            signed_in.identifier, Role.ME_OFFICER, self.context(signed_in.csrf_token)
        )
        self.assertEqual(denied.status, session.SessionStatus.REAUTH_REQUIRED)
        fresh = self.service.reauthenticate(
            signed_in.identifier, SYNTHETIC_PASSWORD, self.context(signed_in.csrf_token)
        )
        unfactored = self.service.switch_role(
            fresh.session.identifier, Role.ME_OFFICER,
            self.context(fresh.session.csrf_token)
        )
        self.assertEqual(unfactored.status, session.SessionStatus.UNAUTHENTICATED)
        self.assertEqual(unfactored.reason_code, session.AuthReasonCode.MFA_REJECTED)
        self.assertIsNotNone(self.service.current(fresh.session.identifier))
        switched = self.service.switch_role(
            fresh.session.identifier, Role.ME_OFFICER,
            self.context(fresh.session.csrf_token), factor_proof="synthetic-factor",
        )
        self.assertEqual(switched.status, session.SessionStatus.ACTIVE)
        self.assertEqual(switched.identity.role, Role.ME_OFFICER)
        self.assertEqual(switched.identity.user_id, USER)
        self.assertIsNone(self.service.current(fresh.session.identifier))
        self.identity = switched.identity
        self.assigned = frozenset({Role.ME_OFFICER})
        self.assertEqual(self.service.current(switched.session.identifier),
                         switched.identity)
        self.assertEqual(self.audit[-1].event_type, "auth.role_switched")
        self.assertEqual(self.audit[-1].before_reference, "role:Trainer")
        self.assertEqual(self.audit[-1].after_reference, "role:MEOfficer")

    def test_13_role_switch_rejects_unassigned_or_unknown_role(self):
        signed_in = self.login()
        for target in (Role.ME_OFFICER, "Trainer", None):
            with self.subTest(target=target):
                result = self.service.switch_role(
                    signed_in.identifier, target, self.context(signed_in.csrf_token)
                )
                self.assertEqual(result.status, session.SessionStatus.UNAUTHENTICATED)
                self.assertEqual(result.reason_code, session.AuthReasonCode.ROLE_INVALID)

    def test_14_audit_contract_is_sanitized_and_has_required_fields(self):
        signed_in = self.login()
        events = [event for event in self.audit if isinstance(event, AuditEvent)]
        self.assertTrue(events)
        event = events[-1]
        self.assertTrue(event.event_id)
        self.assertEqual(event.tenant_id, TENANT)
        self.assertEqual(event.actor_id, USER)
        self.assertEqual(event.actor_role, "Trainer")
        self.assertEqual(event.action, "sign_in")
        self.assertEqual(event.outcome, AuditOutcome.SUCCEEDED)
        self.assertEqual(event.policy_version, "session-contract-1.0.0")
        names = {field.name for field in dataclasses.fields(AuditEvent)}
        for prohibited in ("password", "token", "csrf", "handle", "content", "text"):
            self.assertNotIn(prohibited, names)
        self.assertNotIn(signed_in.identifier, repr(event))
        self.assertNotIn(signed_in.csrf_token, repr(event))

    def test_15_audit_failure_prevents_a_new_privilege_grant(self):
        service = session.SessionService(
            policy=session.SessionPolicy(**POLICY),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: self.identity,
            authenticate=lambda handle, password: self.identity,
            reauthenticate_identity=lambda identity, password: True,
            verify_factor=lambda identity, option, proof: True,
            record_event=lambda event: (_ for _ in ()).throw(RuntimeError("audit down")),
        )
        pre = service.issue_pre_session()
        result = service.sign_in(
            pre_session_id=pre.identifier, handle="synthetic-handle",
            password=SYNTHETIC_PASSWORD, proof=self.context(pre.csrf_token),
        )
        self.assertEqual(result.status, session.SessionStatus.UNAUTHENTICATED)
        self.assertEqual(result.reason_code, session.AuthReasonCode.AUDIT_UNAVAILABLE)
        self.assertIsNone(result.session)

    def test_16_uniform_authentication_failure_does_not_expose_which_check_failed(self):
        for handle, password in (
            ("synthetic-handle", "wrong"), ("unknown", SYNTHETIC_PASSWORD),
            (None, None), (7, []),
        ):
            with self.subTest(handle=handle):
                pre = self.service.issue_pre_session()
                result = self.sign_in(pre, handle=handle, password=password)
                self.assertEqual(result.status, session.SessionStatus.UNAUTHENTICATED)
                self.assertEqual(result.reason_code, session.AuthReasonCode.INVALID_CREDENTIALS)
                self.assertIsNone(result.session)

    def test_17_account_revocation_invalidates_all_sessions_and_is_audited(self):
        sessions = [self.login() for _ in range(3)]
        self.assertEqual(self.service.revoke_account(TENANT, USER), 3)
        for signed_in in sessions:
            self.assertIsNone(self.service.current(signed_in.identifier))
        self.assertEqual(sum(1 for event in self.audit
                             if event.action == "revoke_account"), 3)
        self.assertEqual(self.service.revoke_account(TENANT, USER), 0)

    def test_18_identity_and_request_proof_are_explicit(self):
        with self.assertRaises(ValueError):
            session.Identity(TENANT, USER, "Trainer", 1)
        with self.assertRaises(ValueError):
            session.Identity(TENANT, USER, Role.TRAINER, 0)
        with self.assertRaises(ValueError):
            session.Identity("", USER, Role.TRAINER, 1)
        self.assertEqual(self.service.check_unsafe(None, None), session.SessionCheck.UNAUTHENTICATED)

    def test_19_lax_exception_is_scoped_to_the_documented_login_flow(self):
        with self.assertRaises(ValueError):
            self.service.issue_pre_session(flow_reference=EXCEPTION.flow_reference)
        self.configure_service(same_site="Lax", same_site_exception=EXCEPTION)
        with self.assertRaises(ValueError):
            self.service.issue_pre_session()
        with self.assertRaises(ValueError):
            self.service.issue_pre_session(flow_reference="synthetic-other-flow")
        pre = self.service.issue_pre_session(flow_reference=EXCEPTION.flow_reference)
        self.assertEqual(pre.cookie.same_site, "Lax")
        result = self.sign_in(pre)
        self.assertEqual(result.status, session.SessionStatus.ACTIVE)
        self.assertEqual(result.session.cookie.same_site, "Strict")

    def test_20_revocation_audit_names_the_actor_not_the_revoked_subject(self):
        actor = session.Identity(TENANT, "synthetic-admin", Role.ORG_ADMIN, 1)
        signed_in = self.login()
        self.assertTrue(self.service.revoke_session(signed_in.identifier, actor=actor))
        self.assertEqual(self.audit[-1].action, "revoke_session")
        self.assertEqual(self.audit[-1].actor_id, "synthetic-admin")
        self.assertNotEqual(self.audit[-1].actor_id, USER)
        second = self.login()
        foreign = session.Identity("synthetic-other-tenant", "synthetic-admin",
                                   Role.ORG_ADMIN, 1)
        with self.assertRaises(ValueError):
            self.service.revoke_session(second.identifier, actor=foreign)
        with self.assertRaises(ValueError):
            self.service.revoke_account(TENANT, USER, actor=foreign)
        with self.assertRaises(ValueError):
            self.service.revoke_tenant(TENANT, actor=foreign)
        self.assertEqual(self.service.revoke_account(TENANT, USER, actor=actor), 1)
        revocations = [event for event in self.audit
                       if event.action == "revoke_account"]
        self.assertTrue(revocations)
        self.assertTrue(all(event.actor_id == "synthetic-admin"
                            for event in revocations))


if __name__ == "__main__":
    unittest.main()
