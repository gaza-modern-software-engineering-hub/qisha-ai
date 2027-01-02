"""Composition for local QISHA fixtures and the integrated L2 authority profile."""

import json
import logging
import os
import re
import secrets
import sys
from dataclasses import dataclass
from http import HTTPStatus
from typing import Callable

from qisha.modules.m00.ports import handle_by_type, run_job_worker
from qisha.modules.m01.contracts import RequestProof, Role, SessionCheck
from qisha.modules.m01.ports import check_postgres_authority_binding, create_postgres_session_service
from qisha.modules.m02.ports import (
    create_canonical_roster_access, create_postgres_account_state_handler, create_postgres_audit_authority,
    create_postgres_coordination_authority, create_postgres_feedback_authority, create_postgres_followup_authority,
    create_postgres_governance_handler, create_postgres_loop_authority, create_postgres_review_authority, create_postgres_teach_results_handler,
    postgres_request_context,
)
from qisha.modules.m03.ports import (
    create_postgres_roster_routes, create_postgres_staff_reader, create_postgres_staff_routes, create_sqlite_program_store,
)
from qisha.modules.m05.ports import create_corrections_app, create_import_profile
from qisha.modules.m04.ports import create_postgres_definitions_routes
from qisha.modules.m08.ports import (
    create_postgres_feedback_command, generate_drafts, generation_requester, link_feedback,
)
from qisha.modules.m09.ports import (
    create_decisions_app, create_followups_app, create_generation_jobs_app, create_postgres_coordination_command,
    create_postgres_decision_loop,
    create_postgres_review_publication, create_review_authority,
)
from qisha.modules.m12.ports import (
    append_postgres_event, create_audit_http_app, create_postgres_audit_service, local_audit_binding,
)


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


def run_import_worker(*, open_dispatcher, open_worker, run_worker=None, worker_current=None, **options):
    """Process imports, recomputations and requested runs until SIGINT or SIGTERM; the leased job finishes first.

    ``run_worker`` is the third value of ``create_postgres_import_profile``.
    Without it the process leaves import jobs for a process that has it. Both
    connection factories return autocommit connections on their own login.
    """
    from qisha.modules.m06.ports import perform_recompute, perform_run

    handlers = {"calc.recompute_stale": perform_recompute, "calc.run": perform_run}
    if run_worker is not None:
        def perform_import(db, proof, job):
            return run_worker(db, proof, job, worker_current)

        handlers.update({"import.validate": perform_import, "import.commit": perform_import})
    run_job_worker(open_dispatcher, open_worker, handle_by_type(handlers), types=handlers, **options)


def worker_main(environment, *, bind_imports=None):
    """Run the job process, ``python -m qisha.composition``; return its exit status.

    ``QISHA_DISPATCHER_DSN`` and ``QISHA_WORKER_DSN`` are the libpq connection
    strings of the two logins; keep a password in a libpq password file. An
    import is judged with the assessment context that an institution approved,
    so a deployment passes ``bind_imports()``, which returns ``(run_worker,
    worker_current)``. Without it the process performs calculations only.
    """
    names = ("QISHA_DISPATCHER_DSN", "QISHA_WORKER_DSN")
    missing = [name for name in names if not environment.get(name, "").strip()]
    if missing:
        print("missing settings: " + ", ".join(missing), file=sys.stderr)
        return 2
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    # Named here, because the driver's own message quotes a part of the text, which may be a secret.
    for name in names:
        try:
            conninfo_to_dict(environment[name])
        except psycopg.Error:
            print("unreadable settings: " + name, file=sys.stderr)
            return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run_worker, worker_current = bind_imports() if bind_imports else (None, None)
    logging.getLogger(__name__).info("qisha.worker.started imports=%s", "bound" if run_worker else "left")

    def opener(name):
        return lambda: psycopg.connect(environment[name], autocommit=True, connect_timeout=10)

    run_import_worker(open_dispatcher=opener(names[0]), open_worker=opener(names[1]),
                      run_worker=run_worker, worker_current=worker_current)
    return 0


def create_postgres_definitions_profile(*, application_dsn, open_application, session_policy, **options):
    """Compose L2 skill definitions on the tenant-bound INT-001 transaction factory."""
    return create_postgres_definitions_routes(application_dsn=application_dsn,
        open_application=open_application, session_policy=session_policy,
        staff_reader=create_postgres_staff_reader, **options)

_DEFINITIONS = "/api/v1/definitions/"
_RUNS = "/api/v1/calculation-runs"
_MAX_DEFINITION_BODY = 192 * 1024  # 128 KiB of content plus its envelope
_DEFINITION_TITLES = {400: "Invalid request", 413: "Request too large"}


_COMPETENCY = re.compile(r"/api/v1/(assessor-scores|competency-decisions(/[^/]+)?)")
_CORRECTIONS = re.compile(r"/api/v1/corrections(/[^/]+(/(approve|reject))?)?")
_APPEALS = re.compile(r"/api/v1/(me/appeals|appeals(/[^/]+(/(decision|escalate))?)?)")


def create_postgres_competency_app(**bindings):
    from qisha.modules.m10.ports import create_competency_app
    return create_competency_app(**bindings)


def _finite_only(_):
    raise ValueError("non_finite_number")


def create_definitions_app(handler):
    """WSGI transport for the M04 definition handler, which owns authority and audit."""
    def app(env, start_response):
        def send(status, headers, payload):
            body = json.dumps(payload).encode("utf-8")
            start_response(f"{status} {HTTPStatus(status).phrase}",
                           [*headers.items(), ("Content-Length", str(len(body)))])
            return [body]

        def refuse(status):
            return send(status, {"Content-Type": "application/problem+json", "Cache-Control": "no-store"},
                        {"type": "about:blank", "status": status, "code": "bad_request",
                         "title": _DEFINITION_TITLES[status], "request_id": env.get("qisha.request_id", "")})

        try:
            length = int(env.get("CONTENT_LENGTH") or 0)
            if length < 0:
                return refuse(400)
            if length > _MAX_DEFINITION_BODY:
                return refuse(413)
            raw = env["wsgi.input"].read(length) if length else b""
            body = json.loads(raw, parse_constant=_finite_only) if raw else None
            if len(raw) != length or (raw and not isinstance(body, dict)):
                return refuse(400)
        except (ValueError, RecursionError):
            return refuse(400)
        headers = {key[5:].replace("_", "-").title(): value
                   for key, value in env.items() if key.startswith("HTTP_")}
        if env.get("CONTENT_TYPE"):
            headers["Content-Type"] = env["CONTENT_TYPE"]
        query = env.get("QUERY_STRING", "")
        path = env.get("PATH_INFO", "") + ("?" + query if query else "")
        return send(*handler(env["REQUEST_METHOD"], path, headers, body))

    return app


_MESSAGES = {
    "unauthenticated": ("Authentication required", "المصادقة مطلوبة"),
    "csrf_rejected": ("CSRF validation failed", "فشل التحقق من CSRF"),
    "invalid_credentials": ("Invalid credentials", "بيانات الدخول غير صحيحة"),
    "forbidden": ("Access denied", "الوصول مرفوض"),
    "reauth_required": ("Reauthentication required", "إعادة المصادقة مطلوبة"),
    "not_found": ("Not found", "غير موجود"),
    "bad_request": ("Invalid request", "طلب غير صالح"),
    "rate_limited": ("Too many requests", "طلبات كثيرة جدًا"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
}
_SESSION = "/api/v1/session"
_ROUTES = {
    ("GET", _SESSION): "current",
    ("GET", _SESSION + "/csrf"): "csrf",
    ("POST", _SESSION): "login",
    **{("POST", _SESSION + "/" + name): name for name in
       ("mfa", "role-switch", "reauth", "logout", "revoke-others")},
}
_MAX_BODY = 64 * 1024
_EXPORTS = re.compile(r"/api/v1/(?:reports/[^/]+/exports|export-requests)")
_CSRF_COOKIE = "__Host-qisha_csrf"


def _cookie_value(environ, name):
    values = []
    for part in environ.get("HTTP_COOKIE", "").split(";"):
        key, separator, value = part.strip().partition("=")
        if key == name and separator:
            values.append(value)
    return values[0] if len(values) == 1 and len(values[0]) <= 256 else ""


def _set_session_cookie(issued):
    cookie = issued.cookie
    return ("Set-Cookie", f"{cookie.name}={issued.identifier}; Path={cookie.path}; "
            f"HttpOnly; Secure; SameSite={cookie.same_site}")


def _csrf_cookie(token, *, clear=False):
    expiry = "; Max-Age=0" if clear else ""
    return ("Set-Cookie", f"{_CSRF_COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Strict{expiry}")


def _session_payload(locale, state, identity, csrf=None):
    payload = {"state": state, "locale": locale}
    if csrf is not None:
        payload["csrf_token"] = csrf
    if state == "active":
        payload.update(user_id=str(identity.user_id), active_role=identity.role.value,
                       kind="trainee" if identity.role is Role.TRAINEE else "staff")
    return payload


def _valid_password(data):
    password = data.get("password")
    return isinstance(password, str) and 1 <= len(password) <= 256


def _valid_factor(data):
    assertion = data.get("assertion")
    return (data.get("factor_type") in ("totp", "webauthn")
            and isinstance(assertion, str) and 1 <= len(assertion) <= 4096)


_FOLLOW_UPS = re.compile(r"/api/v1/(?:corrective-actions/[^/]+/follow-ups|follow-ups/[^/]+(?:/outcome)?)")
_DECISIONS = re.compile(
    r"/api/v1/(?:recommendation-generations|reviews/[^/]+/corrective-actions|corrective-actions(?:/[^/]+)?"
    r"|recommendations(?:/[^/]+(?:/(?:feedback-evidence|reviewer-assignment|reviews|escalations|loop-events))?)?)")


def create_app(*, sessions, import_app=None, audit_app=None, results_app=None, locale_app=None, retention_app=None,
               reports_app=None, passport_app=None, exports_app=None, definitions_app=None, competency_app=None,
               followups_app=None, decisions_app=None, jobs_app=None, corrections_app=None, runs_app=None,
               appeals_app=None,
               allowed_origins=(), retry_after=None):
    """Bind the W04 session routes to M01 and retain the import transport.

    A trusted optional limiter returns a positive Retry-After delay or None.
    """
    if sessions is None:
        raise ValueError("approved session service binder required")
    allowed_origins = frozenset(allowed_origins)
    if not allowed_origins <= sessions.policy.allowed_origins:
        raise ValueError("CORS origins must be explicit")

    def app(env, start_response):
        request_id = secrets.token_hex(16)
        env["qisha.request_id"] = request_id
        origin = env.get("HTTP_ORIGIN")
        language = env.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
        locale = "ar" if language.strip().lower().split("-", 1)[0] == "ar" else "en"
        method, path = env["REQUEST_METHOD"], env.get("PATH_INFO", "")
        route = _ROUTES.get((method, path))

        def respond(status, payload=None, extra=(), *, problem=False):
            headers = [("X-Request-Id", request_id), ("Cache-Control", "no-store"), *extra]
            body = b""
            if payload is not None:
                body = json.dumps(payload).encode("utf-8")
                headers += [("Content-Length", str(len(body))),
                            ("Content-Type", "application/problem+json" if problem else "application/json")]
            if allowed_origins:
                headers.append(("Vary", "Origin"))
            if route != "current" and origin in allowed_origins:
                headers += [("Access-Control-Allow-Origin", origin),
                            ("Access-Control-Allow-Credentials", "true")]
            start_response(f"{status} {HTTPStatus(status).phrase}", headers)
            return [body]

        def error(status, code, extra=()):
            return respond(status, {"type": "about:blank", "status": status, "code": code,
                                    "title": _MESSAGES[code][locale == "ar"], "request_id": request_id},
                           extra, problem=True)

        if method == "OPTIONS":
            if origin not in allowed_origins:
                return error(403, "csrf_rejected")
            allowed = "Content-Type, X-CSRF-Token"
            if path == "/api/v1/reports":
                allowed += ", Idempotency-Key"
            elif _FOLLOW_UPS.fullmatch(path) or _DECISIONS.fullmatch(path):
                allowed += ", Idempotency-Key, If-Match"
            elif definitions_app is not None and path.startswith(_DEFINITIONS):
                allowed += ", Idempotency-Key, If-Match"
            elif competency_app is not None and _COMPETENCY.fullmatch(path):
                allowed += ", Idempotency-Key"
            elif (corrections_app is not None and _CORRECTIONS.fullmatch(path)
                  or appeals_app is not None and _APPEALS.fullmatch(path)):
                allowed += ", Idempotency-Key, If-Match"
            elif runs_app is not None and path == _RUNS:
                allowed += ", Idempotency-Key"
            return respond(204, extra=[("Access-Control-Allow-Methods", "GET, POST, PATCH"),
                                       ("Access-Control-Allow-Headers", allowed)])
        if route is None:
            mounted = None
            reports = path == "/api/v1/reports" or path.startswith("/api/v1/reports/")
            exports = exports_app is not None and _EXPORTS.fullmatch(path) is not None
            if path == _RUNS and method == "POST" and runs_app is not None:
                mounted = runs_app
            elif path == _RUNS or path.startswith(_RUNS + "/"):
                mounted = results_app
            elif exports:
                mounted = exports_app
            elif reports:
                mounted = reports_app
            elif path.startswith(_DEFINITIONS):
                mounted = definitions_app
            elif _COMPETENCY.fullmatch(path):
                mounted = competency_app
            elif _CORRECTIONS.fullmatch(path):
                mounted = corrections_app
            elif _APPEALS.fullmatch(path):
                mounted = appeals_app
            elif path in ("/api/v1/i18n/catalog", "/api/v1/me/preferences"):
                mounted = locale_app
            elif _FOLLOW_UPS.fullmatch(path):
                mounted = followups_app
            elif _DECISIONS.fullmatch(path):
                mounted = decisions_app
            elif path == "/api/v1/me/passport":
                mounted = passport_app
            generation_jobs = jobs_app is not None and method == "GET" and path.startswith("/api/v1/jobs/")
            if mounted is not None or generation_jobs:
                extra = [("Vary", "Origin")] if allowed_origins else []
                if origin in allowed_origins:
                    extra += [("Access-Control-Allow-Origin", origin),
                              ("Access-Control-Allow-Credentials", "true")]
                    if exports:
                        extra.append(("Access-Control-Expose-Headers", "Content-Disposition"))
                    elif reports or mounted is runs_app:
                        extra.append(("Access-Control-Expose-Headers", "Idempotent-Replayed"))
                    elif mounted in (followups_app, decisions_app) or _CORRECTIONS.fullmatch(path) \
                            or _APPEALS.fullmatch(path):
                        extra.append(("Access-Control-Expose-Headers", "ETag, Idempotent-Replayed"))
                    elif path.startswith(_DEFINITIONS):
                        extra.append(("Access-Control-Expose-Headers", "ETag, Idempotent-Replayed"))
                    elif _COMPETENCY.fullmatch(path):
                        extra.append(("Access-Control-Expose-Headers", "ETag, Idempotent-Replayed"))
                shared = lambda status, headers: start_response(status, [*headers, *extra])
                if mounted is not None:
                    return mounted(env, shared)
                # Any other job, known or not, is the import application's to answer and audit.
                answer = jobs_app(env, shared, final=import_app is None)
                if answer is not None:
                    return answer
            if retention_app is not None and path == "/api/v1/retention-schedules":
                return retention_app(env, start_response)
            if audit_app is not None and (
                    path in ("/api/v1/audit-events", "/api/v1/audit/chain-status")
                    or path.startswith("/api/v1/audit-events/")):
                return audit_app(env, start_response)
            if import_app is not None and (
                    path in ("/api/v1/import-batches", "/api/v1/quarantine-cases")
                    or path.startswith(("/api/v1/import-batches/", "/api/v1/quarantine-cases/", "/api/v1/jobs/"))
                    or (path.startswith("/api/v1/programs/") and path.endswith("/trainees"))):
                return import_app(env, start_response)
            return error(404, "not_found")

        try:
            length = int(env.get("CONTENT_LENGTH") or 0)
            if length < 0 or (length and route in ("csrf", "current", "logout", "revoke-others")):
                raise ValueError
            if length > _MAX_BODY:
                return error(413, "bad_request")
            raw = env["wsgi.input"].read(length) if length else b""
            data = json.loads(raw) if raw else {}
            if len(raw) != length or not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return error(422 if route == "role-switch" else 400, "bad_request")

        cookie_name = "__Host-qisha_pre_session" if route == "login" else "__Host-qisha_session"
        identifier = _cookie_value(env, cookie_name)
        proof = RequestProof(env.get("HTTP_X_CSRF_TOKEN"), origin,
                             env.get("HTTP_REFERER"), env.get("HTTP_SEC_FETCH_SITE"))

        def denied(*, step_up=False):
            check = sessions.check_unsafe(identifier, proof, allow_scoped=True)
            if check is SessionCheck.CSRF_REJECTED:
                return error(403, "csrf_rejected")
            if check is SessionCheck.ALLOWED:
                return error(403, "reauth_required" if step_up else "forbidden")
            return error(401, "unauthenticated")

        def result_response(result):
            status = result.status.value
            reason = result.reason_code.value if result.reason_code else None
            if status in ("active", "mfa_pending"):
                return respond(200, _session_payload(locale, status, result.identity, result.session.csrf_token),
                               [_set_session_cookie(result.session), _csrf_cookie(result.session.csrf_token)])
            if reason == "audit_unavailable":
                return error(503, "unavailable")
            if status == "csrf_rejected":
                return error(403, "csrf_rejected")
            if route == "role-switch":
                return error(403, "reauth_required") if status == "reauth_required" else denied()
            # Refusals share one code per route, so they never confirm a password.
            # The cause is recorded in the audit event only.
            uniform = route == "login" or reason == "invalid_credentials"
            return error(401, "invalid_credentials" if uniform else "unauthenticated")


        try:
            if retry_after is not None and route in ("csrf", "login", "mfa", "reauth"):
                handle = data.get("login_handle")
                seconds = retry_after(env, (method, path), handle if isinstance(handle, str) else None)
                if seconds is not None:
                    if type(seconds) is not int or seconds < 1:
                        raise ValueError("invalid delay from rate limiter")
                    return error(429, "rate_limited", [("Retry-After", str(seconds))])
            if route == "csrf":
                issued = sessions.issue_pre_session()
                return respond(200, {"csrf_token": issued.csrf_token}, [_set_session_cookie(issued)])
            if route == "login":
                handle = data.get("login_handle")
                if (data.keys() != {"login_handle", "password"} or not isinstance(handle, str)
                        or not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", handle) or not _valid_password(data)):
                    return error(400, "bad_request")
                return result_response(sessions.sign_in(pre_session_id=identifier, handle=handle,
                                                        password=data["password"], proof=proof))
            if route == "mfa":
                if data.keys() != {"factor_type", "assertion"} or not _valid_factor(data):
                    return error(400, "bad_request")
                if data["factor_type"] != sessions.policy.mfa_option.value:
                    return error(401, "unauthenticated")
                return result_response(sessions.complete_mfa(identifier, data["assertion"], proof))
            if route == "current":
                fetch_site = env.get("HTTP_SEC_FETCH_SITE")
                if (fetch_site not in (None, "same-origin", "none")
                        or (origin is not None and origin not in sessions.policy.allowed_origins)):
                    return error(403, "forbidden")
                token = _cookie_value(env, _CSRF_COOKIE) if fetch_site == "same-origin" else None
                view = sessions.describe(identifier, token)
                if view is None:
                    return error(401, "unauthenticated")
                label = view.tenant_label
                tenant = {"privacy_level": label.privacy_level, "synthetic": label.synthetic}
                if label.display_name is not None:
                    tenant["display_name"] = label.display_name
                payload = _session_payload(locale, "active", view.identity, view.csrf_token)
                payload.update(available_roles=[role.value for role in view.available_roles], tenant=tenant)
                return respond(200, payload)
            if route == "role-switch":
                try:
                    role = Role(data.get("role")) if data.keys() == {"role"} else None
                except ValueError:
                    role = None
                if role is None:
                    return error(422, "bad_request")
                return result_response(sessions.switch_role(identifier, role, proof))
            if route == "reauth":
                fields = data.keys()
                if (not _valid_password(data) or (fields != {"password"} and
                        (fields != {"password", "factor_type", "assertion"} or not _valid_factor(data)))):
                    return error(400, "bad_request")
                if "factor_type" in data and data["factor_type"] != sessions.policy.mfa_option.value:
                    return error(401, "unauthenticated")
                return result_response(sessions.reauthenticate(identifier, data["password"], proof,
                                                               factor_proof=data.get("assertion")))
            if route == "logout":
                status = sessions.logout(identifier, proof)
                if status == "csrf_rejected":
                    return error(403, "csrf_rejected")
                if status != "revoked":
                    return error(401, "unauthenticated")
                return respond(204, extra=[
                    ("Set-Cookie", "__Host-qisha_session=; Path=/; HttpOnly; Secure; "
                     "SameSite=Strict; Max-Age=0"), _csrf_cookie("", clear=True)])
            if sessions.revoke_others(identifier, proof) is None:
                return denied(step_up=True)
            return respond(204)
        except Exception:
            return error(503, "unavailable")

    return app


def create_postgres_recommendation_feedback_command(*, connect, prove_feedback):
    """Build the unmounted C-04 command for a trusted L2 binder.

    The connection factory owns the tenant-bound transaction. The M11 provider
    must evaluate the actual audience and release history on that connection.
    """
    authority = create_postgres_feedback_authority(
        reader_factory=create_postgres_staff_reader,
        record_event=append_postgres_event,
    )
    return create_postgres_feedback_command(
        connect, authorize=authority, prove_feedback=prove_feedback,
    )


def create_postgres_reviewer_coordination(*, connect, resolve_context, prove_release, clock):
    """Build unmounted C-05/C-07 commands for a trusted L2 binder.

    The binder supplies a tenant-bound transaction, authoritative current
    person/eligibility resolution and certified M11 release proof. Public
    request payloads are never passed as credentials or resolver facts.
    """
    authority = create_postgres_coordination_authority(
        reader_factory=create_postgres_staff_reader,
        record_event=append_postgres_event,
    )
    return create_postgres_coordination_command(
        connect, authorize=authority, resolve_context=resolve_context,
        prove_release=prove_release, record_event=append_postgres_event, clock=clock,
    )


def _recorded_requester(sql, scope):
    return generation_requester(sql, tenant_id=scope.tenant_id, recommendation_id=scope.recommendation_id)


def create_postgres_followups_app(*, open_application, session_policy):
    """C-16/C-17/C-18 with canonical R19 authority; measured outcomes stay withheld."""
    return create_followups_app(
        open_application=open_application, session_policy=session_policy,
        authorize=create_postgres_followup_authority(
            reader_factory=create_postgres_staff_reader, record_event=append_postgres_event,
        ))


def _loop_authority():
    return create_postgres_loop_authority(
        reader_factory=create_postgres_staff_reader, record_event=append_postgres_event)


def create_postgres_decisions_app(*, open_application, session_policy):
    """C-01 to C-07 and C-10 to C-13 on persisted authority."""
    return create_decisions_app(
        open_application=open_application, session_policy=session_policy,
        generate=generate_drafts, link_feedback=link_feedback, authorize=_loop_authority())


def create_postgres_corrections_app(*, open_application, session_policy):
    """API-I-14 to API-I-18. Every write answers 503 until an approved reason catalogue is recorded."""
    return create_corrections_app(open_application=open_application, session_policy=session_policy)


def create_postgres_appeals_app(*, open_application, session_policy):
    """API-PP-05 to API-PP-10. Every write answers 503 until an approved reason catalogue is recorded."""
    from qisha.modules.m10.ports import create_appeals_app
    return create_appeals_app(open_application=open_application, session_policy=session_policy)


def create_postgres_generation_jobs_app(*, open_application, session_policy):
    """The caller's own C-01 jobs for API-M-10."""
    return create_generation_jobs_app(
        open_application=open_application, session_policy=session_policy, authorize=_loop_authority())


def create_postgres_decision_loop_command(*, connect, validate_reason):
    """Build the unmounted C-10 command. The mounted one is that of migration 057."""
    return create_postgres_decision_loop(
        connect, resolve_requester=_recorded_requester, validate_reason=validate_reason,
        authorize=create_postgres_review_authority(
            reader_factory=create_postgres_staff_reader, record_event=append_postgres_event,
        ),
    )


def create_postgres_review_publication_command(*, connect, validate_content, prove_release):
    """Build the unmounted C-06 command with canonical PostgreSQL authority."""
    permit = create_postgres_review_authority(
        reader_factory=create_postgres_staff_reader, record_event=append_postgres_event,
    )

    def authorize_review(sql, session_proof, scope, version, reviewer, as_of, *, group_id, party_ids):
        facts = permit(
            sql, session_proof, tenant_id=scope.tenant_id, recommendation_id=scope.recommendation_id,
            program_id=scope.program_id, cohort_id=scope.cohort_id, group_id=group_id,
            reviewer_user_id=reviewer.user_id, reviewer_role=reviewer.role, party_ids=party_ids,
        )
        if facts is None:
            return None
        return create_review_authority(scope, reviewer, *facts)

    return create_postgres_review_publication(
        connect, resolve_requester=_recorded_requester, authorize=authorize_review,
        validate_content=validate_content, prove_release=prove_release,
    )


def serve(app, host="127.0.0.1", port=8000):
    """Serve the application supplied by the approved binder."""
    if app is None:
        raise ValueError("approved deployment binder required")
    from wsgiref.simple_server import make_server

    with make_server(host, port, app) as server:
        server.serve_forever()


def create_postgres_audit_profile(*, application_dsn, open_application,
                                  session_policy, cursor_key, retry_after=None):
    """Compose R24 reads with the current M01/M02/M03 PostgreSQL authority."""
    checked = check_postgres_authority_binding(
        open_application, application_dsn, "qisha_app",
    )
    authority = create_postgres_audit_authority(
        staff_reader=create_postgres_staff_reader, record_event=append_postgres_event,
    )
    service = create_postgres_audit_service(
        open_application=checked, authority=authority, cursor_key=cursor_key,
    )

    def resolve_proof(environ):
        headers = {
            key[5:].lower().replace("_", "-"): value
            for key, value in environ.items() if key.startswith("HTTP_")
        }
        _, proof, _, _ = postgres_request_context(headers, session_policy)
        return proof

    return create_audit_http_app(service=service, resolve_principal=resolve_proof, retry_after=retry_after)


def create_postgres_aggregation_profile(*, open_application):
    """Bind R13 aggregation to canonical database authority and committed runs."""
    from qisha.modules.m11.ports import create_postgres_aggregation_service
    return create_postgres_aggregation_service(open_application=open_application)


def create_postgres_aggregate_app(*,open_application,session_policy):
    """Mount API-M-08 using canonical session, source and receipt persistence."""
    from qisha.modules.m11.ports import create_postgres_aggregate_app as create
    return create(open_application=open_application,session_policy=session_policy)


def create_postgres_results_app(*,open_application,session_policy):
    """Calculation-run reads; disclosure is decided by the M11 release ledger."""
    from qisha.modules.m06.ports import create_run_operation
    from qisha.modules.m11.ports import create_results_app
    return create_results_app(open_application=open_application,session_policy=session_policy,
                              operation=create_run_operation(open_application=open_application))


def create_postgres_runs_app(*, open_application, session_policy):
    """API-M-01. A run that exists already is shown as its release allows."""
    from qisha.modules.m06.ports import create_runs_app
    from qisha.modules.m11.ports import create_result_release_service
    return create_runs_app(open_application=open_application,
                           request_context=lambda headers: postgres_request_context(headers, session_policy)[:3],
                           read_run=create_result_release_service(open_application=open_application).run)


def create_postgres_reports_app(*,open_application,session_policy):
    """Report snapshots; every value comes from a replayed M11 release.

    Decision traces need their own recorded decision on the drafts (R16) of the report's group.
    """
    from qisha.modules.m11.ports import create_reports_app
    authorize = _loop_authority()

    def authorize_traces(sql, proof, scope):
        return authorize(sql, {"session_proof": proof}, "API-C-02", {**scope, "level": "group"})

    return create_reports_app(open_application=open_application,session_policy=session_policy,
                              authorize_traces=authorize_traces)


def create_postgres_exports_app(*,open_application,session_policy,retry_after=None):
    """CSV exports of stored reports, and their history; both need a replayable release."""
    from qisha.modules.m11.ports import create_exports_app
    return create_exports_app(open_application=open_application,session_policy=session_policy,
                              retry_after=retry_after)


def create_postgres_retention_app(*, open_application, session_policy):
    """Retention schedule list and non-effective proposals; approval stays closed."""
    from qisha.modules.m14.ports import create_retention_app
    return create_retention_app(open_application=open_application, session_policy=session_policy)


def create_postgres_passport_app(*, open_application, session_policy):
    """The signed-in trainee's own Passport; no staff view, decision or download."""
    from qisha.modules.m10.ports import create_passport_app
    return create_passport_app(open_application=open_application, session_policy=session_policy)


def create_postgres_locale_app(*, open_application, session_policy):
    """Catalogue read and own display preferences on the current M01 session."""
    from qisha.modules.m02.ports import postgres_current_session
    from qisha.modules.m15.ports import create_locale_app

    return create_locale_app(
        open_application=open_application, current_session=postgres_current_session,
        request_context=lambda headers: postgres_request_context(headers, session_policy)[:3])


def create_metrics_profile(*,service,resolve_principal,permit,proof_key):
    """PR46 read adapter. Every disclosure stays withheld: no M11 release-history proof exists."""
    if service is None or not all(callable(value) for value in (resolve_principal,permit)) or not proof_key:
        raise ValueError("metrics_bindings_required")
    try:
        if isinstance(proof_key,str):proof_key.encode("utf-8")
        elif not isinstance(proof_key,bytes):raise ValueError
    except (UnicodeError,ValueError):
        raise ValueError("metrics_bindings_required") from None
    from qisha.modules.m06.ports import create_metrics_app
    return create_metrics_app(service,resolve_principal=resolve_principal,permit=permit,
                              proof_key=proof_key,disclosure_proof=None)


if __name__ == "__main__":
    sys.exit(worker_main(os.environ))
