"""Batch 1: real HTTP network tests over the unified runtime (S-01..S-08)."""
import http.client
import json
import threading
import unittest
from contextlib import closing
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
        service = session.SessionService(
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
            current_identity=lambda t, u: IDENTITY
            if (t, u) == (IDENTITY.tenant_id, IDENTITY.user_id) else None,
            authenticate=lambda h, p: IDENTITY
            if (h, p) == ("synthetic-user", "synthetic-password") else None,
            reauthenticate_identity=lambda i, p: p == "synthetic-password",
            verify_factor=lambda i, o, proof: proof == "synthetic-factor",
            record_event=self.audit.append)
        self.server = make_server("127.0.0.1", 0, create_app(sessions=service))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, cookie=None, csrf=None):
        headers = {"Origin": ORIGIN, "Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            conn.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            payload = json.loads(response.read() or b"{}")
            return response.status, dict(response.getheaders()), payload

    def login(self):
        status, headers, payload = self.call("GET", "/api/v1/session/csrf")
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        status, headers, payload = self.call(
            "POST", "/api/v1/session",
            {"login_handle": "synthetic-user", "password": "synthetic-password"},
            cookie, payload["csrf_token"])
        self.assertEqual(status, 200, payload)
        return headers["Set-Cookie"].split(";")[0], payload["csrf_token"]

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

    def test_wrong_password_and_missing_csrf_rejected(self):
        status, headers, payload = self.call("GET", "/api/v1/session/csrf")
        cookie = headers["Set-Cookie"].split(";")[0]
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
        first_cookie = headers["Set-Cookie"].split(";")[0]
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
