"""F05-04 M01 contract checks. All fixture values are SYNTHETIC TEST VALUES."""

import inspect
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01 import session

# SYNTHETIC TEST VALUES. These durations and settings supply no product defaults.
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
    allowed_origins=frozenset({ORIGIN}),
    allow_referer_fallback=False,
)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.identity = session.Identity(TENANT, USER, "synthetic-role", 1)
        self.audit = []
        self.configure_service()

    def configure_service(self, **changes):
        self.service = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, **changes}),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: (
                self.identity if (tenant, user) == (TENANT, USER) else None
            ),
            authenticate=lambda handle, password: (
                self.identity
                if (handle, password) == ("synthetic-handle", "synthetic-password")
                else None
            ),
            reauthenticate_identity=lambda identity, password: (
                identity == self.identity and password == "synthetic-password"
            ),
            verify_factor=lambda identity, option, proof: proof == "synthetic-factor",
            record_denial=self.audit.append,
        )

    def context(self, token, **changes):
        return session.RequestProof(**{
            "token": token, "origin": ORIGIN, "referer": None,
            "fetch_site": "same-origin", **changes,
        })

    def login(self, pre, **changes):
        return self.service.sign_in(**{
            "pre_session_id": pre.identifier,
            "handle": "synthetic-handle", "password": "synthetic-password",
            "proof": self.context(pre.csrf_token), **changes,
        })

    def test_01_ac252_missing_or_invalid_session_denies_protected_access(self):
        for identifier in (None, "synthetic-unknown-id"):
            with self.subTest(identifier=identifier):
                self.assertIsNone(self.service.current(identifier))

    def test_02_csrf_missing_wrong_or_wrong_origin_is_denied(self):
        for changes in (
            {"token": None}, {"token": "synthetic-wrong-token"},
            {"origin": None}, {"origin": "https://other.example.test"},
            {"fetch_site": "cross-site"},
        ):
            with self.subTest(changes=changes):
                pre = self.service.issue_pre_session()
                token = changes.get("token", pre.csrf_token)
                context = self.context(token, **{k: v for k, v in changes.items() if k != "token"})
                self.assertIsNone(self.login(pre, proof=context))
                self.assertEqual(self.audit[-1], "csrf_denied")

    def test_03_old_pre_session_and_rotated_tokens_cannot_be_reused(self):
        pre = self.service.issue_pre_session()
        initial = self.login(pre)
        self.assertIsNone(self.login(pre))
        rotated = self.service.reauthenticate(
            initial.identifier, "synthetic-password", self.context(initial.csrf_token)
        )
        self.assertIsNone(self.service.current(initial.identifier))
        self.assertFalse(self.service.check_unsafe(
            rotated.identifier, self.context(initial.csrf_token)
        ))
        self.assertTrue(self.service.check_unsafe(
            rotated.identifier, self.context(rotated.csrf_token)
        ))

    def test_04_revoked_expired_or_stale_account_session_denies(self):
        signed_in = self.login(self.service.issue_pre_session())
        self.service.revoke_account(TENANT, USER)
        self.assertIsNone(self.service.current(signed_in.identifier))
        signed_in = self.login(self.service.issue_pre_session())
        self.now += POLICY["idle_lifetime"]
        self.assertIsNone(self.service.current(signed_in.identifier))
        signed_in = self.login(self.service.issue_pre_session())
        self.identity = None
        self.assertIsNone(self.service.current(signed_in.identifier))

    def test_05_pending_mfa_cannot_be_used_as_a_session(self):
        self.configure_service(mfa_option=session.MfaOption.TOTP)
        challenge = self.login(self.service.issue_pre_session())
        self.assertIsNone(self.service.current(challenge.identifier))
        self.assertIsNone(self.service.complete_mfa(
            challenge.identifier, "synthetic-wrong-factor", self.context(challenge.csrf_token)
        ))
        verified = self.service.complete_mfa(
            challenge.identifier, "synthetic-factor", self.context(challenge.csrf_token)
        )
        self.assertNotEqual(verified.identifier, challenge.identifier)
        self.assertEqual(self.service.current(verified.identifier), self.identity)

    def test_06_login_and_reauthentication_generate_new_session_identifiers(self):
        pre = self.service.issue_pre_session()
        initial = self.login(pre)
        rotated = self.service.reauthenticate(
            initial.identifier, "synthetic-password", self.context(initial.csrf_token)
        )
        self.assertEqual(len({pre.identifier, initial.identifier, rotated.identifier}), 3)
        self.assertEqual(self.service.current(rotated.identifier), self.identity)

    def test_07_cookie_flags_are_required_and_policy_is_explicit(self):
        for name in POLICY:
            self.assertIs(inspect.signature(session.SessionPolicy).parameters[name].default,
                          inspect.Parameter.empty)
        for same_site in ("Strict", "Lax"):
            with self.subTest(same_site=same_site):
                self.configure_service(same_site=same_site)
                cookie = self.login(self.service.issue_pre_session()).cookie
                self.assertTrue(cookie.http_only)
                self.assertTrue(cookie.secure)
                self.assertEqual(cookie.same_site, same_site)
                self.assertTrue(cookie.name.startswith("__Host-"))
                self.assertEqual(cookie.path, "/")
                self.assertIsNone(cookie.domain)
        for flag in ("http_only", "secure"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                session.SessionPolicy(**{**POLICY, flag: False})

    def test_08_referer_exception_requires_explicit_enablement(self):
        pre = self.service.issue_pre_session()
        proof = self.context(pre.csrf_token, origin=None, referer=ORIGIN + "/synthetic")
        self.assertIsNone(self.login(pre, proof=proof))
        self.configure_service(allow_referer_fallback=True)
        pre = self.service.issue_pre_session()
        proof = self.context(pre.csrf_token, origin=None, referer=ORIGIN + "/synthetic")
        self.assertIsNotNone(self.login(pre, proof=proof))


    def test_09_step_up_window_uses_explicit_boundary(self):
        signed_in = self.login(self.service.issue_pre_session())
        self.assertFalse(self.service.has_fresh_step_up(signed_in.identifier))
        rotated = self.service.reauthenticate(
            signed_in.identifier, "synthetic-password", self.context(signed_in.csrf_token)
        )
        self.assertTrue(self.service.has_fresh_step_up(rotated.identifier))
        self.now += POLICY["reauthentication_window"]
        self.assertFalse(self.service.has_fresh_step_up(rotated.identifier))
