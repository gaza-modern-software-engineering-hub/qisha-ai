"""API-RP-01/02/03 and API-M-07 HTTP surface (no export in S2)."""

import json
import re
from urllib.parse import parse_qs, unquote

from .report import ReportError, ReportService


_MESSAGES = {
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "conflict": ("Conflict", "تعارض"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
}
_STATUSES = {
    401: "401 Unauthorized", 403: "403 Forbidden",
    404: "404 Not Found", 409: "409 Conflict",
    422: "422 Unprocessable Entity",
    503: "503 Service Unavailable",
}


def create_report_app(source, *, resolve_principal, permit, proof_key,
                      disclosure_proof, commit_report,
                      commit_reproduction, check_unsafe):
    service = ReportService(
        source, permit=permit, proof_key=proof_key,
        disclosure_proof=disclosure_proof,
        commit_report=commit_report,
        commit_reproduction=commit_reproduction)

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
        query = parse_qs(environ.get("QUERY_STRING", ""),
                         keep_blank_values=True) \
            if isinstance(environ.get("QUERY_STRING", ""), str) else {}
        language_values = query.get("language", ["en"])
        language = language_values[0] \
            if len(language_values) == 1 \
            and language_values[0] in {"ar", "en"} else None
        if language is None or set(query) - {
                "language", "limit", "cursor"}:
            return error(sr, 422, "validation_failed", "en")
        method = environ.get("REQUEST_METHOD")
        path = environ.get("PATH_INFO", "")
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        try:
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
            return error(sr, exc.status, exc.code, language)
        except Exception:
            return error(sr, 503, "unavailable", language)

    return app
