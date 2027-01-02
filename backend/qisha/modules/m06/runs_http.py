"""API-M-01, the request of a deterministic run. Authority and every gate live in the database."""
import json
import logging
import re
import secrets
from uuid import UUID

from psycopg.types.json import Jsonb

_log = logging.getLogger(__name__)
RUNS = "/api/v1/calculation-runs"
_MAX_BODY = 16 * 1024
_KINDS = ("cohort_indicator", "cohort_skill")
_SCOPE = {"program_id", "cohort_id", "group_id"}
_REQUIRED = {"roster_version_id", "post_instrument_version_id", "post_occurrence_id", "attempt_policy_version_id"}
_VERSIONS = _REQUIRED | {"pre_instrument_version_id", "pre_occurrence_id", "map_version_id", "target_version_id"}
_STATUS = {200: "200 OK", 202: "202 Accepted", 400: "400 Bad Request", 401: "401 Unauthorized", 403: "403 Forbidden",
           404: "404 Not Found", 405: "405 Method Not Allowed", 409: "409 Conflict", 413: "413 Content Too Large",
           415: "415 Unsupported Media Type", 422: "422 Unprocessable Entity", 503: "503 Service Unavailable"}
_PROBLEMS = {
    "malformed_request": (400, "Malformed request", "طلب غير صالح"),
    "unauthenticated": (401, "Unauthenticated", "غير مصادق"),
    "forbidden": (403, "Forbidden", "ممنوع"),
    "csrf_rejected": (403, "CSRF validation failed", "فشل التحقق من CSRF"),
    "not_found": (404, "Not found", "غير موجود"),
    "method_not_allowed": (405, "Method not allowed", "الطريقة غير مسموحة"),
    "idempotency_key_reused": (409, "Idempotency key reused", "أُعيد استخدام مفتاح التكرار"),
    "payload_too_large": (413, "Payload too large", "حجم الطلب كبير جدًا"),
    "unsupported_media_type": (415, "Unsupported media type", "نوع المحتوى غير مدعوم"),
    "unauthorized_override": (422, "Field not allowed in a run request", "حقل غير مسموح في طلب التشغيل"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _require(ok, code="validation_failed"):
    if not ok:
        raise _Refused(code)


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate_field")
    return value


def _identifiers(value, allowed, required):
    _require(isinstance(value, dict))
    # Weights, targets, items and thresholds are approved definitions and never come from a client.
    _require(set(value) <= allowed, "unauthorized_override")
    _require(required <= set(value) and all(isinstance(item, str) for item in value.values()))
    try:
        return {key: str(UUID(item)) for key, item in value.items()}
    except ValueError:
        raise _Refused("validation_failed") from None


def _body(environ):
    _require(environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() == "application/json",
             "unsupported_media_type")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        _require(length <= _MAX_BODY, "payload_too_large")
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        _require(raw and len(raw) == length, "malformed_request")
        body = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise _Refused("malformed_request") from None
    _require(isinstance(body, dict))
    _require(set(body) <= {"kind", "scope", "version_set"}, "unauthorized_override")
    _require(set(body) == {"kind", "scope", "version_set"} and body["kind"] in _KINDS)
    return (body["kind"], _identifiers(body["scope"], _SCOPE, {"program_id"}),
            _identifiers(body["version_set"], _VERSIONS, _REQUIRED))


def run_projection(operation):
    """The safe status of a requested run: no count, digest or value."""
    if operation["execution"] is None:
        return {"state": "withheld"}
    return {"state": "operation_status", "id": operation["id"], "execution_state": operation["execution"]}


def create_run_operation(*, open_application):
    """Return the status of a run that this caller requested, or None."""
    def read(proof, run_id):
        with open_application(proof) as sql:
            with sql.cursor() as cursor:
                row = cursor.execute("SELECT app.m06_run_operation(%s, %s)", (proof, run_id)).fetchone()
        found = next(iter(row.values())) if isinstance(row, dict) else row[0]
        return None if found is None else run_projection(found)
    return read


def create_runs_app(*, open_application, request_context, read_run):
    """Bind API-M-01.

    request_context(headers) gives the accepted headers, or None, the session proof and the CSRF token.
    read_run(proof, id) gives the released projection of an existing run or raises PermissionError.
    """
    def dispatch(environ):
        _require(environ.get("PATH_INFO") == RUNS, "not_found")
        _require(environ.get("REQUEST_METHOD") == "POST", "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        accepted, proof, csrf = request_context(headers)
        _require(accepted is not None and bool(proof), "unauthenticated")
        _require(not environ.get("QUERY_STRING"))
        kind, scope, versions = _body(environ)
        key = headers.get("idempotency-key", "")
        _require(1 <= len(key) <= 128 and key.isascii() and key.isprintable())
        # The transaction commits before a refusal is raised, so its audit event persists.
        with open_application(proof) as sql:
            with sql.cursor() as cursor:
                row = cursor.execute(
                    "SELECT app.m06_request_run(%s, %s, %s, %s, %s, %s, %s, %s)",
                    (proof, csrf, key, kind, scope["program_id"], scope.get("cohort_id"), scope.get("group_id"),
                     Jsonb(versions))).fetchone()
        outcome = next(iter(row.values())) if isinstance(row, dict) else row[0]
        if "refusal" in outcome:
            raise _Refused(outcome["refusal"])
        extra = [("Idempotent-Replayed", "true")] if outcome["replayed"] else []
        if outcome["execution"] is not None:
            return 202, run_projection(outcome), extra
        try:
            return 200, read_run(proof, outcome["id"]), extra
        except PermissionError:
            return 200, run_projection(outcome), extra

    def app(environ, start_response):
        language = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
        language = "ar" if language.strip().lower().split("-", 1)[0] == "ar" else "en"
        request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
        extra, media = [], "application/json"
        try:
            status, payload, extra = dispatch(environ)
        except Exception as error:
            if isinstance(error, _Refused):
                code = error.code
            else:
                _log.error("run_request_failed type=%s", type(error).__name__)
                code = "unavailable"
            status, english, arabic = _PROBLEMS[code]
            media = "application/problem+json"
            payload = {"type": "about:blank", "status": status, "code": code,
                       "title": arabic if language == "ar" else english, "request_id": request_id}
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        start_response(_STATUS[status], [
            ("Content-Type", media + "; charset=utf-8"), ("Cache-Control", "no-store"),
            ("Content-Language", language), ("Vary", "Accept-Language"), ("Content-Length", str(len(data))),
            ("X-Request-Id", request_id), *extra])
        return [data]

    return app
