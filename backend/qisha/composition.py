"""Composition for local QISHA fixtures and the integrated L2 authority profile."""

from dataclasses import dataclass
from typing import Callable

from qisha.modules.m01.ports import check_postgres_authority_binding, create_postgres_session_service
from qisha.modules.m02.ports import (
    create_canonical_roster_access, create_postgres_account_state_handler, create_postgres_governance_handler,
    create_postgres_teach_results_handler,
)
from qisha.modules.m03.ports import (
    create_postgres_roster_routes, create_postgres_staff_reader, create_postgres_staff_routes, create_sqlite_program_store,
)
from qisha.modules.m05.ports import create_import_profile
from qisha.modules.m12.ports import local_audit_binding


def create_local_program_store(directory, *, checkpoint=None):
    """Bind a new synthetic M03 store to M12's SQLite audit transaction runner."""
    initialize, run, resolve_checkpoint = local_audit_binding(checkpoint)
    return create_sqlite_program_store(
        directory, initialize_audit=initialize, run_audited=run, checkpoint=resolve_checkpoint,
    )


@dataclass(frozen=True)
class PostgresAuthorityProfile:
    sessions: object
    governance: Callable
    account_state: Callable
    staff: Callable
    teach_results: Callable


def create_postgres_authority_profile(*, application_dsn, resolve_db_proof, open_application, open_credential,
                                      session_policy, authenticate, reauthenticate_identity, verify_factor,
                                      record_staff_denial, read_run, clock, cursor_key, reason_codes,
                                      account_request_lifetime):
    """Bind participating normal operations exclusively to the durable stores.

    The two transaction factories use the same disposable cluster, trusted
    tenant proof issuer, and separate runtime and credential logins.
    """
    open_application = check_postgres_authority_binding(open_application, application_dsn, "qisha_app")
    open_credential = check_postgres_authority_binding(open_credential, application_dsn, "qisha_int001_m01")
    sessions = create_postgres_session_service(policy=session_policy, open_application=open_application,
        open_credential=open_credential, authenticate=authenticate, reauthenticate_identity=reauthenticate_identity,
        verify_factor=verify_factor)
    governance = create_postgres_governance_handler(open_application=open_application, session_policy=session_policy,
        cursor_key=cursor_key, reason_codes=reason_codes, sessions=sessions)
    account_state = create_postgres_account_state_handler(open_application=open_application, session_policy=session_policy,
        reason_codes=reason_codes, request_lifetime=account_request_lifetime)
    staff = create_postgres_staff_routes(application_dsn=application_dsn, resolve_db_proof=resolve_db_proof,
        session_policy=session_policy, record_denial=record_staff_denial, clock=clock, cursor_key=cursor_key)
    teach = create_postgres_teach_results_handler(open_application=open_application, read_run=read_run,
        staff_reader=create_postgres_staff_reader)
    return PostgresAuthorityProfile(sessions, governance, account_state, staff, teach)


def create_postgres_roster_profile(*, application_dsn, resolve_db_proof, open_application,
                                  session_policy, record_event, replay_secret, **options):
    """Compose the L2 roster with the same durable authority as its writers."""
    open_application = check_postgres_authority_binding(open_application, application_dsn, "qisha_app")
    access = create_canonical_roster_access(open_session=open_application, reader_factory=create_postgres_staff_reader,
                                            session_policy=session_policy, record_event=record_event)
    return create_postgres_roster_routes(access=access, application_dsn=application_dsn,
        resolve_db_proof=resolve_db_proof, assignment_guard=None, replay_secret=replay_secret, **options)


def create_postgres_import_profile(**bindings):
    """Compose S1-BL-025 secure import (store, HTTP app, worker runner)."""
    return create_import_profile(**bindings)

# --- Unified HTTP runtime (Batch 1) ---

import json
import os
import secrets
from http import HTTPStatus


_MESSAGES = {
    "en": {"unauthenticated": "Authentication required",
           "csrf_rejected": "CSRF validation failed",
           "invalid_credentials": "Invalid credentials",
           "not_found": "Not found", "bad_request": "Bad request",
           "unavailable": "Service unavailable"},
    "ar": {"unauthenticated": "المصادقة مطلوبة",
           "csrf_rejected": "فشل التحقق من CSRF",
           "invalid_credentials": "بيانات الدخول غير صحيحة",
           "not_found": "غير موجود", "bad_request": "طلب غير صالح",
           "unavailable": "الخدمة غير متاحة"},
}
_MAX_BODY = 64 * 1024


def _locale(env):
    return "ar" if "ar" in env.get("HTTP_ACCEPT_LANGUAGE", "") else "en"


def _proof_type(sessions):
    return type(sessions).__init__.__globals__["RequestProof"]


def _role_type(sessions):
    return type(sessions).__init__.__globals__["Role"]


def create_app(*, sessions, import_app=None, allowed_origins=()):
    """Build the unified WSGI application around existing services."""
    if sessions is None:
        raise ValueError("approved session service binder required")

    def respond(start_response, env, status, payload, extra=()):
        body = json.dumps(payload).encode()
        headers = [("Content-Type", "application/json"),
                   ("Content-Length", str(len(body))),
                   ("X-Request-Id", env["qisha.request_id"]),
                   ("Cache-Control", "no-store"), *extra]
        origin = env.get("HTTP_ORIGIN")
        if origin and origin in allowed_origins:
            headers += [("Access-Control-Allow-Origin", origin),
                        ("Access-Control-Allow-Credentials", "true"),
                        ("Vary", "Origin")]
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [body]

    def error(start_response, env, status, code):
        return respond(start_response, env, status,
                       {"error": {"code": code,
                                  "message": _MESSAGES[_locale(env)][code],
                                  "request_id": env["qisha.request_id"]}})

    def proof(env):
        return _proof_type(sessions)(env.get("HTTP_X_CSRF_TOKEN"),
                            env.get("HTTP_ORIGIN"), env.get("HTTP_REFERER"),
                            env.get("HTTP_SEC_FETCH_SITE"))

    def session_payload(result):
        identity = result.identity
        return {"status": result.status.value,
                "csrf_token": result.session.csrf_token,
                "identity": {"tenant_id": str(identity.tenant_id),
                             "user_id": str(identity.user_id),
                             "role": identity.role.value}}

    def with_cookie(result):
        cookie = result.session.cookie
        return [("Set-Cookie",
                 f"{cookie.name}={result.session.identifier}; "
                 f"Path={cookie.path}; HttpOnly; Secure; "
                 f"SameSite={cookie.same_site}")]

    def result_response(start_response, env, result):
        if result.status.value in ("active", "mfa_pending"):
            return respond(start_response, env, 200, session_payload(result),
                           with_cookie(result))
        if result.status.value == "csrf_rejected":
            return error(start_response, env, 403, "csrf_rejected")
        if result.status.value == "reauth_required":
            return error(start_response, env, 401, "unauthenticated")
        code = ("invalid_credentials"
                if result.reason_code
                and result.reason_code.value == "invalid_credentials"
                else "unauthenticated")
        return error(start_response, env, 401, code)

    def app(env, start_response):
        env["qisha.request_id"] = secrets.token_hex(16)
        method, path = env["REQUEST_METHOD"], env.get("PATH_INFO", "")
        try:
            length = int(env.get("CONTENT_LENGTH") or 0)
        except ValueError:
            return error(start_response, env, 400, "bad_request")
        if length < 0:
            return error(start_response, env, 400, "bad_request")
        if length > _MAX_BODY:
            return error(start_response, env, 413, "bad_request")
        raw = env["wsgi.input"].read(length) if length else b""
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            return error(start_response, env, 400, "bad_request")
        if not isinstance(data, dict):
            return error(start_response, env, 400, "bad_request")
        cookies = {}
        for pair in env.get("HTTP_COOKIE", "").split(";"):
            name, _, value = pair.strip().partition("=")
            cookies.setdefault(name, value)
        identifier = (cookies.get("__Host-qisha_pre_session", "")
                      if path == "/api/v1/session" and method == "POST"
                      else cookies.get("__Host-qisha_session", ""))
        try:
            if method == "OPTIONS":
                origin = env.get("HTTP_ORIGIN")
                if origin not in allowed_origins:
                    return error(start_response, env, 403, "csrf_rejected")
                return respond(start_response, env, 204, {},
                               [("Access-Control-Allow-Methods",
                                 "GET, POST, PATCH"),
                                ("Access-Control-Allow-Headers",
                                 "Content-Type, X-CSRF-Token")])
            if (method, path) == ("GET", "/api/v1/session/csrf"):
                issued = sessions.issue_pre_session()
                return respond(start_response, env, 200,
                               {"csrf_token": issued.csrf_token},
                               [("Set-Cookie",
                                 f"{issued.cookie.name}={issued.identifier}; "
                                 f"Path={issued.cookie.path}; HttpOnly; "
                                 f"Secure; SameSite={issued.cookie.same_site}")])
            if (method, path) == ("POST", "/api/v1/session"):
                return result_response(start_response, env, sessions.sign_in(
                    pre_session_id=identifier, handle=data.get("handle"),
                    password=data.get("password"), proof=proof(env)))
            if (method, path) == ("POST", "/api/v1/session/mfa"):
                return result_response(start_response, env,
                                       sessions.complete_mfa(
                                           identifier,
                                           data.get("factor_proof"),
                                           proof(env)))
            if (method, path) == ("GET", "/api/v1/session"):
                identity = sessions.current(identifier, allow_scoped=True)
                if identity is None:
                    return error(start_response, env, 401, "unauthenticated")
                return respond(start_response, env, 200,
                               {"status": "active",
                                "identity": {
                                    "tenant_id": str(identity.tenant_id),
                                    "user_id": str(identity.user_id),
                                    "role": identity.role.value}})
            if (method, path) == ("POST", "/api/v1/session/role-switch"):
                try:
                    role = _role_type(sessions)(data.get("role"))
                except ValueError:
                    return error(start_response, env, 400, "bad_request")
                return result_response(start_response, env,
                                       sessions.switch_role(
                                           identifier, role, proof(env),
                                           factor_proof=data.get(
                                               "factor_proof")))
            if (method, path) == ("POST", "/api/v1/session/reauth"):
                return result_response(start_response, env,
                                       sessions.reauthenticate(
                                           identifier, data.get("password"),
                                           proof(env),
                                           factor_proof=data.get(
                                               "factor_proof")))
            if (method, path) == ("POST", "/api/v1/session/logout"):
                problem = sessions.check_unsafe(identifier, proof(env), allow_scoped=True)
                if problem.value != "allowed":
                    return error(start_response, env, 403, "csrf_rejected")
                sessions.revoke_session(identifier)
                return respond(start_response, env, 200, {"status": "revoked"},
                               [("Set-Cookie",
                                 "__Host-qisha_session=; Path=/; HttpOnly; "
                                 "Secure; SameSite=Lax; Max-Age=0")])
            if (method, path) == ("POST", "/api/v1/session/revoke-others"):
                identity = sessions.current(identifier, allow_scoped=True)
                if identity is None:
                    return error(start_response, env, 401, "unauthenticated")
                problem = sessions.check_unsafe(identifier, proof(env), allow_scoped=True)
                if problem.value != "allowed":
                    return error(start_response, env, 403, "csrf_rejected")
                revoked = sessions.revoke_others(identifier, proof(env))
                if revoked is None:
                    return error(start_response, env, 401, "unauthenticated")
                start_response("204 No Content",
                               [("Content-Length", "0"),
                                ("X-Request-Id", env["qisha.request_id"]),
                                ("Cache-Control", "no-store")])
                return [b""]
            if import_app is not None and (
                    path.startswith(("/api/v1/import-batches",
                                     "/api/v1/quarantine-cases"))
                    or (path.startswith("/api/v1/programs/")
                        and path.endswith("/trainees"))):
                env["wsgi.input"] = _Replay(raw)
                return import_app(env, start_response)
            return error(start_response, env, 404, "not_found")
        except Exception:
            return error(start_response, env, 503, "unavailable")

    return app


class _Replay:
    def __init__(self, raw):
        self._raw = raw

    def read(self, size=-1):
        return self._raw if size < 0 else self._raw[:size]


def serve(app, host="127.0.0.1", port=8000):
    """Serve the composed app; deployment binder supplies ``app``.

    No binder means no server: there is no fake-authentication fallback.
    """
    if app is None:
        raise ValueError("approved deployment binder required")
    from wsgiref.simple_server import make_server
    with make_server(host, port, app) as server:
        server.serve_forever()
