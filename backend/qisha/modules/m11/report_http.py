"""API-RP-01/02/03/04/05 and API-M-07 HTTP surface."""

import json
import re
from urllib.parse import parse_qs, unquote

from .export import ExportService
from .report import ReportError, ReportService


_MESSAGES = {
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "conflict": ("Conflict", "تعارض"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
    "step_up_required": ("Step-up required", "يلزم إعادة تحقق"),
}
_STATUSES = {
    401: "401 Unauthorized", 403: "403 Forbidden",
    404: "404 Not Found", 409: "409 Conflict",
    422: "422 Unprocessable Entity",
    503: "503 Service Unavailable",
}
# An export attempt is any request to the exports path, including
# an empty, literal-slash or encoded-slash report id and any
# trailing slash/dot variant (exports/, exports//, exports/.,
# exports/./, exports., exports./, mixed repeats, and the
# percent-encoded or backslash forms of those separators):
# pre-routing refusals of such attempts by an identified
# principal are denial-audited like routed refusals.  Only the
# canonical path with an empty suffix may reach the export.
_EXPORT_PATH = re.compile(
    r"/api/v1/reports/([\s\S]*)/exports"
    r"((?:[/.\\]|%2[fF]|%2[eE]|%5[cC])*)\Z")


def create_report_app(source, *, resolve_principal, permit, proof_key,
                      disclosure_proof, commit_report,
                      commit_reproduction, check_unsafe,
                      verify_export_grant=None, check_step_up=None,
                      commit_export=None, record_export_denial=None,
                      load_export_requests=None, export_clock=None):
    # Export bindings are all-or-none in this factory too: a
    # partial set (including a missing denial sink, RP-05 loader
    # or clock) refuses composition; no set leaves the export
    # routes unbound (404).
    export_bindings = (verify_export_grant, check_step_up,
                       commit_export, record_export_denial,
                       load_export_requests, export_clock)
    if any(binding is not None for binding in export_bindings) \
            and not all(callable(binding)
                        for binding in export_bindings):
        raise ValueError("export_bindings_required")
    service = ReportService(
        source, permit=permit, proof_key=proof_key,
        disclosure_proof=disclosure_proof,
        commit_report=commit_report,
        commit_reproduction=commit_reproduction)
    export_service = None
    if all(callable(binding) for binding in export_bindings):
        export_service = ExportService(
            service, verify_grant=verify_export_grant,
            check_step_up=check_step_up, commit_export=commit_export,
            record_denial=record_export_denial,
            load_export_requests=load_export_requests,
            clock=export_clock)

    def respond(sr, status, payload, language):
        sr(status, [("content-type", "application/json"),
                    ("cache-control", "no-store"),
                    ("content-language", language),
                    ("vary", "Accept-Language")])
        return [json.dumps(payload, ensure_ascii=False).encode()]

    def error(sr, status, code, language):
        en, ar = _MESSAGES[code]
        return respond(sr, _STATUSES[status], {"error": {
            "code": code,
            "message": ar if language == "ar" else en}}, language)

    def app(environ, sr):
        if not isinstance(environ, dict):
            environ = {}
        method = environ.get("REQUEST_METHOD")
        path = environ.get("PATH_INFO", "")
        if not isinstance(path, str):
            path = ""
        export_match = _EXPORT_PATH.fullmatch(path)
        export_id = unquote(export_match.group(1)) \
            if export_match is not None else None
        export_suffix = export_match.group(2) \
            if export_match is not None else ""
        # Resolve the principal before query validation for an
        # export attempt so a pre-routing refusal (bad, duplicate
        # or extra query) by an identified principal can be
        # denial-audited.  Unauthenticated attempts cannot be
        # attributed to a tenant/actor here -- the documented
        # exception: a well-formed export POST returns 401 and
        # the session binder owns auditing unauthenticated
        # attempts; no export is possible either way.
        principal = None
        resolved = False
        if export_match is not None and export_service is not None:
            try:
                principal = resolve_principal(environ)
            except Exception:
                principal = None
            resolved = True

        def deny_export(code):
            # Record export.denied for an identified principal;
            # a denial-sink failure raises ReportError(503),
            # handled below.  No principal (or one that cannot be
            # validated) records nothing: see the 401 exception
            # documented above.
            if export_service is not None \
                    and export_match is not None \
                    and principal is not None:
                export_service.record_http_denial(
                    principal, export_id, code)

        query = parse_qs(environ.get("QUERY_STRING", ""),
                         keep_blank_values=True) \
            if isinstance(environ.get("QUERY_STRING", ""), str) else {}
        language_values = query.get("language", ["en"])
        language = language_values[0] \
            if len(language_values) == 1 \
            and language_values[0] in {"ar", "en"} else None
        try:
            if language is None or set(query) - {
                    "language", "limit", "cursor"} or (
                    export_match is not None
                    and export_service is not None
                    and set(query) - {"language"}):
                # Bad/duplicate language or an extra query key.
                # The exports route accepts only an optional
                # single language; limit/cursor are extra there.
                deny_export("validation_failed")
                return error(sr, 422, "validation_failed", "en")
            if not resolved:
                try:
                    principal = resolve_principal(environ)
                except Exception:
                    principal = None
            if path == "/api/v1/reports" and method == "POST":
                if not callable(check_unsafe) \
                        or check_unsafe(environ, principal) is not True:
                    return error(sr, 403, "forbidden", language)
                length = environ.get("CONTENT_LENGTH") or "0"
                try:
                    size = int(length)
                except (TypeError, ValueError):
                    size = -1
                if size < 0 or size > 65536:
                    return error(sr, 422, "validation_failed", language)
                raw = environ["wsgi.input"].read(size)
                try:
                    body = json.loads(raw.decode())
                except Exception:
                    return error(sr, 422, "validation_failed", language)
                if isinstance(body, dict):
                    body.setdefault("language", language)
                result = service.create(
                    principal, body,
                    idempotency_key=environ.get(
                        "HTTP_IDEMPOTENCY_KEY"))
                return respond(sr, "201 Created", result, language)
            if path == "/api/v1/reports" and method == "GET":
                limit_values = query.get("limit", ["50"])
                cursor_values = query.get("cursor", [None])
                if len(limit_values) != 1 or len(cursor_values) != 1:
                    return error(sr, 422, "validation_failed", language)
                try:
                    limit = int(limit_values[0])
                except (TypeError, ValueError):
                    return error(sr, 422, "validation_failed", language)
                return respond(
                    sr, "200 OK",
                    service.list_reports(
                        principal, limit=limit,
                        cursor=cursor_values[0]),
                    language)
            match = re.fullmatch(r"/api/v1/reports/([^/]+)", path)
            if match and method == "GET":
                report_id = unquote(match.group(1))
                if "/" in report_id or "\\" in report_id:
                    return error(sr, 404, "not_found", language)
                return respond(
                    sr, "200 OK",
                    service.get_report(principal, report_id), language)
            if export_match is not None:
                if export_service is None:
                    # Export routes unbound: no denial sink exists.
                    return error(sr, 422, "validation_failed",
                                 language) \
                        if method not in {"GET", "POST"} else error(
                            sr, 404, "not_found", language)
                if method != "POST":
                    # Wrong method on the exports path is an
                    # export attempt: denial-audited for an
                    # identified principal, statuses unchanged.
                    if method == "GET":
                        deny_export("not_found")
                        return error(sr, 404, "not_found", language)
                    deny_export("validation_failed")
                    return error(sr, 422, "validation_failed",
                                 language)
                if not export_id or "/" in export_id \
                        or "\\" in export_id \
                        or export_suffix:
                    # Empty/slash/backslash report id (literal or
                    # percent-encoded) or any trailing slash/dot
                    # variant after exports: non-canonical, so it
                    # is refused here and never reaches the export.
                    deny_export("not_found")
                    return error(sr, 404, "not_found", language)
                if principal is None:
                    # Unauthenticated attempts cannot be attributed
                    # to a tenant/actor here; the session binder
                    # owns auditing them.  No export is possible.
                    return error(sr, 401, "unauthenticated", language)
                try:
                    unsafe_ok = callable(check_unsafe) \
                        and check_unsafe(environ, principal) is True
                except Exception:
                    unsafe_ok = False
                if not unsafe_ok:
                    # CSRF refusal for an identified principal is
                    # denial-audited (503 if the sink fails).
                    deny_export("forbidden")
                    return error(sr, 403, "forbidden", language)
                length = environ.get("CONTENT_LENGTH") or "0"
                try:
                    size = int(length)
                except (TypeError, ValueError):
                    size = -1
                if size < 0 or size > 65536:
                    deny_export("validation_failed")
                    return error(sr, 422, "validation_failed", language)
                try:
                    raw = environ["wsgi.input"].read(size)
                except Exception:
                    deny_export("unavailable")
                    return error(sr, 503, "unavailable", language)
                try:
                    body = json.loads(raw.decode())
                except Exception:
                    deny_export("validation_failed")
                    return error(sr, 422, "validation_failed", language)
                payload, _record = export_service.export(
                    principal, export_id, body)
                sr("200 OK", [
                    ("content-type", "text/csv; charset=utf-8"),
                    ("content-disposition",
                     'attachment; filename='
                     '"qisha_aggregate_SYNTHETIC.csv"'),
                    ("cache-control", "no-store"),
                    ("x-content-type-options", "nosniff"),
                ])
                return [payload]
            if path == "/api/v1/export-requests" and method == "GET":
                if export_service is None:
                    return error(sr, 404, "not_found", language)
                limit_values = query.get("limit", ["50"])
                if len(limit_values) != 1 or "cursor" in query:
                    return error(sr, 422, "validation_failed", language)
                try:
                    limit = int(limit_values[0])
                except (TypeError, ValueError):
                    return error(sr, 422, "validation_failed", language)
                return respond(
                    sr, "200 OK",
                    export_service.list_export_requests(
                        principal, limit=limit),
                    language)
            match = re.fullmatch(
                r"/api/v1/calculation-runs/([^/]+)/reproduce", path)
            if match and method == "POST":
                if not callable(check_unsafe) \
                        or check_unsafe(environ, principal) is not True:
                    return error(sr, 403, "forbidden", language)
                run_id = unquote(match.group(1))
                result = service.reproduce(
                    principal, run_id,
                    idempotency_key=environ.get(
                        "HTTP_IDEMPOTENCY_KEY"))
                return respond(sr, "202 Accepted", result, language)
            if path.startswith("/api/v1/reports") \
                    or path.endswith("/reproduce"):
                return error(sr, 422, "validation_failed", language) \
                    if method not in {"GET", "POST"} else error(
                        sr, 404, "not_found", language)
            return error(sr, 404, "not_found", language)
        except ReportError as exc:
            # language is None only when query validation itself
            # failed and denial recording raised 503.
            return error(sr, exc.status, exc.code, language or "en")
        except Exception:
            return error(sr, 503, "unavailable", language or "en")

    return app
