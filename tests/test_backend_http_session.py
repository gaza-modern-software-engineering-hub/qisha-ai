"""Batch 1: real HTTP network tests over the unified runtime (S-01..S-08)."""
import http.client
import json
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from wsgiref.simple_server import make_server

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.composition import create_app

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
ORIGIN = "https://qisha.example.test"
IDENTITY = session.Identity(tenant_id="synthetic-tenant",
                            user_id="synthetic-user",
                            role=Role.TRAINER, auth_epoch=1)


class HttpSessionTests(unittest.TestCase):
    def setUp(self):
        self.audit = []
        self.now = NOW
        self.identity = IDENTITY
        self.assigned_roles = {Role.TRAINER, Role.TRAINING_MANAGER}
        self.tenant_label = session.TenantLabel("L2", True, "Synthetic institution")
        self.service = service = session.SessionService(
            policy=session.SessionPolicy(
                idle_lifetime=timedelta(minutes=10),
                absolute_lifetime=timedelta(hours=1),
                pre_session_lifetime=timedelta(minutes=2),
                reauthentication_window=timedelta(minutes=3),
                mfa_option=session.MfaOption.TOTP, http_only=True,
                secure=True, same_site="Strict", same_site_exception=None,
                allowed_origins=frozenset({ORIGIN}),
                allow_referer_fallback=False,
                referer_fallback_reference=None),
            clock=lambda: self.now,
            current_identity=lambda t, u: self.identity
            if (t, u) == (IDENTITY.tenant_id, IDENTITY.user_id) else None,
            authenticate=lambda h, p: IDENTITY
            if (h, p) == ("synthetic-user", "synthetic-password") else None,
            reauthenticate_identity=lambda i, p: p == "synthetic-password",
            verify_factor=lambda i, o, proof: proof == "synthetic-factor",
            record_event=self.audit.append,
            assigned_roles=lambda identity: self.assigned_roles,
            tenant_label=lambda tenant_id: self.tenant_label if tenant_id == IDENTITY.tenant_id else None)
        self.server = make_server("127.0.0.1", 0, create_app(sessions=service))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, cookie=None, csrf=None, *, origin=ORIGIN, fetch_site=None):
        headers = {"Content-Type": "application/json"}
        if origin is not None:
            headers["Origin"] = origin
        if fetch_site is not None:
            headers["Sec-Fetch-Site"] = fetch_site
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            conn.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            payload = json.loads(response.read() or b"{}")
            response_headers = dict(response.getheaders())
            cookies = [value for name, value in response.getheaders() if name.lower() == "set-cookie"]
            if cookies:
                response_headers["Set-Cookie"] = cookies
            return response.status, response_headers, payload

    def cookie_header(self, headers):
        return "; ".join(cookie.split(";", 1)[0] for cookie in headers["Set-Cookie"])

    def login(self):
        status, headers, payload = self.call("GET", "/api/v1/session/csrf")
        self.assertEqual(status, 200)
        cookie = self.cookie_header(headers)
        status, headers, payload = self.call(
            "POST", "/api/v1/session",
            {"login_handle": "synthetic-user", "password": "synthetic-password"},
            cookie, payload["csrf_token"])
        self.assertEqual(status, 200, payload)
        companion = next(cookie for cookie in headers["Set-Cookie"] if cookie.startswith("__Host-qisha_csrf="))
        self.assertIn("Path=/", companion)
        self.assertIn("HttpOnly", companion)
        self.assertIn("Secure", companion)
        self.assertIn("SameSite=Strict", companion)
        self.assertNotIn("Domain=", companion)
        return self.cookie_header(headers), payload["csrf_token"]

    def test_full_session_journey_over_real_http(self):
        cookie, csrf = self.login()
        status, _, payload = self.call("GET", "/api/v1/session", cookie=cookie)
        self.assertEqual((status, payload["active_role"]),
                         (200, "Trainer"))
        status, _, _ = self.call(
            "POST", "/api/v1/session/logout", cookie=cookie, csrf=csrf
        )
        self.assertEqual(status, 204)
        status, _, _ = self.call("GET", "/api/v1/session", cookie=cookie)
        self.assertEqual(status, 401)

    def test_current_session_projects_live_roles_and_recovers_csrf_on_reload(self):
        cookie, csrf = self.login()
        status, headers, payload = self.call(
            "GET", "/api/v1/session", cookie=cookie, origin=None, fetch_site="same-origin"
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", headers)
        self.assertEqual(payload["state"], "active")
        self.assertEqual(payload["user_id"], IDENTITY.user_id)
        self.assertEqual(payload["kind"], "staff")
        self.assertEqual(payload["active_role"], "Trainer")
        self.assertCountEqual(payload["available_roles"], ["Trainer", "TrainingManager"])
        self.assertEqual(payload["tenant"], {
            "privacy_level": "L2", "synthetic": True, "display_name": "Synthetic institution",
        })
        self.assertNotIn("tenant_id", payload)
        self.assertEqual(payload["csrf_token"], csrf)

        self.assigned_roles.remove(Role.TRAINING_MANAGER)
        status, _, payload = self.call(
            "GET", "/api/v1/session", cookie=cookie, origin=ORIGIN, fetch_site="same-origin"
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["available_roles"], ["Trainer"])
        status, _, _ = self.call(
            "POST", "/api/v1/session/logout", cookie=cookie, csrf=payload["csrf_token"]
        )
        self.assertEqual(status, 204)

    def test_current_session_recovers_csrf_only_with_bound_cookie_and_same_origin(self):
        cookie, csrf = self.login()
        other_cookie, other_csrf = self.login()
        session_cookie = next(value for value in cookie.split("; ") if value.startswith("__Host-qisha_session="))
        other_companion = next(value for value in other_cookie.split("; ") if value.startswith("__Host-qisha_csrf="))
        self.assertNotEqual(csrf, other_csrf)
        cases = (
            ("no companion", session_cookie, None, "same-origin"),
            ("unrelated session companion", f"{session_cookie}; {other_companion}", None, "same-origin"),
            ("no fetch metadata", cookie, ORIGIN, None),
            ("other origin", cookie, "https://other.example.test", "same-origin"),
            ("cross-site", cookie, None, "cross-site"),
        )
        for reason, presented, origin, fetch_site in cases:
            with self.subTest(reason=reason):
                _, headers, payload = self.call(
                    "GET", "/api/v1/session", cookie=presented, origin=origin, fetch_site=fetch_site
                )
                self.assertNotIn("csrf_token", payload)
                self.assertNotIn("Set-Cookie", headers)

    def test_current_session_fails_closed_without_current_identity_or_tenant_label(self):
        cookie, _ = self.login()
        self.tenant_label = None
        status, _, payload = self.call(
            "GET", "/api/v1/session", cookie=cookie, origin=None, fetch_site="same-origin"
        )
        self.assertEqual(status, 503, payload)
        for key in ("tenant", "user_id", "available_roles", "csrf_token"):
            self.assertNotIn(key, payload)

        self.identity = None
        status, _, payload = self.call(
            "GET", "/api/v1/session", cookie=cookie, origin=None, fetch_site="same-origin"
        )
        self.assertEqual(status, 401, payload)
        for key in ("tenant", "user_id", "available_roles", "csrf_token"):
            self.assertNotIn(key, payload)

    def test_wrong_password_and_missing_csrf_rejected(self):
        status, headers, payload = self.call("GET", "/api/v1/session/csrf")
        cookie = self.cookie_header(headers)
        status, _, _ = self.call(
            "POST", "/api/v1/session",
            {"login_handle": "synthetic-user", "password": "incorrect-password"},
            cookie, payload["csrf_token"])
        self.assertEqual(status, 401)
        cookie, csrf = self.login()
        status, headers, _ = self.call(
            "POST", "/api/v1/session/logout", cookie=cookie, csrf="invalid-csrf"
        )
        self.assertEqual(status, 403)
        self.assertEqual(headers["Content-Type"].split(";")[0], "application/problem+json")
        status, _, _ = self.call("GET", "/api/v1/session", cookie=cookie)
        self.assertEqual(status, 200)

    def test_refused_sign_in_does_not_reveal_a_correct_password(self):
        self.service._policy = replace(self.service.policy, mfa_option=session.MfaOption.DISABLED)
        sensitive = replace(IDENTITY, role=Role.ORG_ADMIN)
        self.identity = sensitive
        self.assigned_roles = {Role.ORG_ADMIN}
        self.service._authenticate = lambda handle, password: (
            sensitive if (handle, password) == ("synthetic-user", "synthetic-password") else None)
        replies = []
        for password in ("synthetic-password", "synthetic-wrong-password"):
            _, headers, issued = self.call("GET", "/api/v1/session/csrf")
            status, headers, payload = self.call(
                "POST", "/api/v1/session", {"login_handle": "synthetic-user", "password": password},
                self.cookie_header(headers), issued["csrf_token"])
            self.assertNotIn("Set-Cookie", headers)
            payload.pop("request_id")
            replies.append((status, payload))
        self.assertEqual(replies[0], replies[1])
        self.assertEqual((replies[0][0], replies[0][1]["code"]), (401, "invalid_credentials"))
        self.assertEqual([event.reason_code for event in self.audit if event.reason_code],
                         ["mfa_policy_denied", "invalid_credentials"])

    def test_expired_pre_session_gets_the_same_sign_in_refusal(self):
        _, headers, issued = self.call("GET", "/api/v1/session/csrf")
        self.now += timedelta(minutes=5)
        status, _, payload = self.call(
            "POST", "/api/v1/session", {"login_handle": "synthetic-user", "password": "synthetic-password"},
            self.cookie_header(headers), issued["csrf_token"])
        self.assertEqual((status, payload["code"]), (401, "invalid_credentials"))

    def test_expired_session_is_rejected(self):
        cookie, _ = self.login()
        self.now += timedelta(minutes=11)
        status, _, _ = self.call("GET", "/api/v1/session", cookie=cookie)
        self.assertEqual(status, 401)

    def test_revoke_others_keeps_current_session(self):
        first_cookie, first_csrf = self.login()
        second_cookie, _ = self.login()
        status, _, _ = self.call("POST", "/api/v1/session/revoke-others")
        self.assertEqual(status, 401)
        status, _, _ = self.call(
            "POST", "/api/v1/session/revoke-others", cookie=first_cookie, csrf=first_csrf
        )
        self.assertEqual(status, 403)
        status, _, _ = self.call("GET", "/api/v1/session", cookie=second_cookie)
        self.assertEqual(status, 200)
        status, headers, payload = self.call(
            "POST", "/api/v1/session/reauth",
            {"password": "synthetic-password"}, first_cookie, first_csrf)
        self.assertEqual(status, 200, payload)
        first_cookie = self.cookie_header(headers)
        first_csrf = payload["csrf_token"]
        status, _, _ = self.call(
            "POST", "/api/v1/session/revoke-others", cookie=first_cookie, csrf=first_csrf
        )
        self.assertEqual(status, 204)
        status, _, _ = self.call("GET", "/api/v1/session",
                                 cookie=first_cookie)
        self.assertEqual(status, 200)
        status, _, _ = self.call("GET", "/api/v1/session",
                                 cookie=second_cookie)
        self.assertEqual(status, 401)
        # Idempotent repeat.
        status, _, _ = self.call(
            "POST", "/api/v1/session/revoke-others", cookie=first_cookie, csrf=first_csrf
        )
        self.assertEqual(status, 204)
        self.assertTrue(any(e.action == "auth.sessions_revoked"
                            for e in self.audit))
