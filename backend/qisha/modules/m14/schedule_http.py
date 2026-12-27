"""API-RT-01/02: list and propose retention schedules on the current session.

The database authorizes, stores and audits. A proposal never takes effect, and
approval (API-RT-03) and deletion have no route here. W04-04 section 13.1 keeps
the period null until the institution decides, so any other value is refused.
"""
import json
import logging
import re
import secrets
from uuid import UUID

from psycopg.rows import tuple_row

from qisha.modules.m02.ports import postgres_request_context

_log = logging.getLogger(__name__)
_PATH = "/api/v1/retention-schedules"
_MAX_BODY = 64 * 1024
_CATEGORIES = frozenset((
    "source_record", "staging_uncommitted", "rejection_receipts", "import_diagnostics",
    "idempotency_keys", "correction", "results", "feedback_text", "audit", "grants", "sessions",
    "redaction_review_evidence", "recovery_proof_evidence"))
_PROBLEMS = {
    "malformed_request": ("400 Bad Request", "Malformed request", "طلب غير صالح"),
    "unknown_parameter": ("400 Bad Request", "Unknown parameter", "معامل غير معروف"),
    "unauthenticated": ("401 Unauthorized", "Authentication required", "المصادقة مطلوبة"),
    "csrf_rejected": ("403 Forbidden", "CSRF validation failed", "فشل التحقق من CSRF"),
    "forbidden": ("403 Forbidden", "Access denied", "الوصول مرفوض"),
    "reauth_required": ("403 Forbidden", "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "not_found": ("404 Not Found", "Not found", "غير موجود"),
    "method_not_allowed": ("405 Method Not Allowed", "Method not allowed", "الطريقة غير مسموحة"),
    "idempotency_key_reused": ("409 Conflict", "Idempotency key already used",
                               "مفتاح عدم التكرار مستخدم من قبل"),
    "payload_too_large": ("413 Content Too Large", "Request too large", "الطلب كبير جدًا"),
    "unsupported_media_type": ("415 Unsupported Media Type", "Unsupported media type",
                               "نوع المحتوى غير مدعوم"),
    "validation_failed": ("422 Unprocessable Entity", "Validation failed", "فشل التحقق"),
    "field_not_permitted": ("422 Unprocessable Entity", "Field not permitted", "حقل غير مسموح"),
    "unavailable": ("503 Service Unavailable", "Service unavailable", "الخدمة غير متاحة"),
}


class _Refused(Exception):
    def __init__(self, code, errors=()):
        super().__init__(code)
        self.code, self.errors = code, errors


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field")
    return value


def _constant(_):
    raise ValueError("not a JSON value")


def _body(environ):
    if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
        raise _Refused("unsupported_media_type")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        if length > _MAX_BODY:
            raise _Refused("payload_too_large")
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        body = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
    except (ValueError, RecursionError):
        raise _Refused("malformed_request") from None
    if len(raw) != length or not isinstance(body, dict):
        raise _Refused("malformed_request")
    return body


def _proposal(body, key):
    """Return the storable values, or None and the refusal to give once authorized."""
    def refuse(pointer, code):
        return None, _Refused("validation_failed", [{"pointer": pointer, "code": code}])

    reason = body.get("justification")
    if (body.keys() - {"data_category", "period", "justification"}
            or (isinstance(reason, dict) and reason.keys() - {"code", "note"})):
        return None, _Refused("field_not_permitted")
    category = body.get("data_category")
    if not isinstance(category, str) or category not in _CATEGORIES:
        return refuse("/data_category", "not_permitted" if "data_category" in body else "required")
    if body.get("period") is not None:
        return refuse("/period", "not_permitted")
    if not isinstance(reason, dict):
        return refuse("/justification", "not_permitted" if "justification" in body else "required")
    code, note = reason.get("code"), reason.get("note")
    # No approved catalogue lists these codes yet, so only their form is checked.
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code):
        return refuse("/justification/code", "not_permitted" if "code" in reason else "required")
    if "note" in reason and (not isinstance(note, str) or len(note) > 1000
                             or not note.isprintable()):
        return refuse("/justification/note", "not_permitted")
    try:
        key = str(UUID(key or ""))
    except ValueError:
        return refuse("Idempotency-Key", "not_permitted" if key else "required")
    return (key, category, code, note), None


def create_retention_app(*, open_application, session_policy):
    if not callable(open_application):
        raise ValueError("application_transaction_required")

    def query(proof, statement, *values):
        # The transaction commits before a refusal is raised, so its audit event persists.
        with open_application(proof) as sql, sql.cursor(row_factory=tuple_row) as cursor:
            answer = cursor.execute(statement, (proof, *values)).fetchone()[0]
        return answer

    def dispatch(environ, request_id):
        if environ.get("PATH_INFO") != _PATH:
            raise _Refused("not_found")
        method = environ.get("REQUEST_METHOD")
        if method not in ("GET", "POST"):
            raise _Refused("method_not_allowed")
        headers, proof, csrf, policy_version = postgres_request_context(
            {key[5:].replace("_", "-").lower(): value
             for key, value in environ.items() if key.startswith("HTTP_")}, session_policy)
        if headers is None or not proof:
            raise _Refused("unauthenticated")
        if environ.get("QUERY_STRING"):
            raise _Refused("unknown_parameter")
        if method == "GET":
            answer = query(proof, "SELECT app.m14_list_retention_schedules(%s)")
            if "code" in answer:
                raise _Refused(answer["code"])
            return "200 OK", {
                "data": answer["data"],
                # One current version per category: the list is complete and bounded.
                "page": {"has_more": False, "next_cursor": None},
                "meta": {"privacy_level": "L2", "synthetic": True, "request_id": request_id,
                         "policy_version": policy_version}}, []
        values, problem = _proposal(_body(environ), headers.get("idempotency-key"))
        answer = query(proof, "SELECT app.m14_propose_retention_schedule(%s,%s,%s,%s,%s,%s)",
                       csrf, *(values or (None,) * 4))
        if "code" in answer:
            if problem is not None and answer["code"] == "validation_failed":
                raise problem
            raise _Refused(answer["code"])
        return "201 Created", answer["schedule"], (
            [("Idempotent-Replayed", "true")] if answer["replayed"] else [])

    def app(environ, start_response):
        request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
        language = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
        arabic = language.strip().lower().split("-", 1)[0] == "ar"
        content_type = "application/problem+json"
        try:
            status, payload, extra = dispatch(environ, request_id)
            content_type = "application/json"
        except Exception as error:
            if isinstance(error, _Refused):
                code, errors = error.code, error.errors
            else:
                _log.error("retention_request_failed type=%s", type(error).__name__)
                code, errors = "unavailable", ()
            status, *titles = _PROBLEMS[code]
            payload = {"type": "urn:qisha:problem:" + code, "title": titles[arabic],
                       "status": int(status[:3]), "code": code, "request_id": request_id}
            if errors:
                payload["errors"] = errors
            extra = [("Allow", "GET, POST")] if code == "method_not_allowed" else []
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        start_response(status, [
            ("Content-Type", content_type + "; charset=utf-8"), ("Cache-Control", "no-store"),
            ("Content-Language", "ar" if arabic else "en"), ("Vary", "Accept-Language"),
            ("Content-Length", str(len(data))), ("X-Request-Id", request_id), *extra])
        return [data]

    return app
