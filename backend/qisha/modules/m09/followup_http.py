"""API-C-16/17/18 on the current session, and the transport that the decision loop shares.

A refusal never describes a resource.
"""

import json
import logging
import re
import secrets

from qisha.modules.m02.ports import postgres_request_context

from .followup_postgres import FollowUpPostgres
from .review import ReviewError

_log = logging.getLogger(__name__)
_MAX_BODY = 16 * 1024
_ROUTES = (
    (re.compile(r"/api/v1/corrective-actions/([^/]+)/follow-ups"), "POST", "C"),
    (re.compile(r"/api/v1/follow-ups/([^/]+)/outcome"), "POST", "U"),
    (re.compile(r"/api/v1/follow-ups/([^/]+)"), "GET", "R"),
)
_PROBLEMS = {
    "malformed_request": ("400 Bad Request", "Malformed request", "طلب غير صالح"),
    "unknown_parameter": ("400 Bad Request", "Unknown parameter", "معامل غير معروف"),
    "unauthenticated": ("401 Unauthorized", "Authentication required", "المصادقة مطلوبة"),
    "csrf_rejected": ("403 Forbidden", "CSRF validation failed", "فشل التحقق من CSRF"),
    "forbidden": ("403 Forbidden", "Access denied", "الوصول مرفوض"),
    "reauth_required": ("403 Forbidden", "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "not_found": ("404 Not Found", "Not found", "غير موجود"),
    "method_not_allowed": ("405 Method Not Allowed", "Method not allowed", "الطريقة غير مسموحة"),
    "state_conflict": ("409 Conflict", "Conflict with the current state", "تعارض مع الحالة الحالية"),
    "idempotency_key_reused": ("409 Conflict", "Idempotency key already used", "مفتاح عدم التكرار مستخدم من قبل"),
    "precondition_failed": ("412 Precondition Failed", "The resource has changed", "تغيّر المورد"),
    "payload_too_large": ("413 Content Too Large", "Request too large", "الطلب كبير جدًا"),
    "unsupported_media_type": ("415 Unsupported Media Type", "Unsupported media type", "نوع المحتوى غير مدعوم"),
    "validation_failed": ("422 Unprocessable Entity", "Validation failed", "فشل التحقق"),
    "precondition_required": ("428 Precondition Required", "Precondition required", "الشرط المسبق مطلوب"),
    "unavailable": ("503 Service Unavailable", "Service unavailable", "الخدمة غير متاحة"),
}


class Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field")
    return value


def read_body(environ):
    if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
        raise Refused("unsupported_media_type")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        if length > _MAX_BODY:
            raise Refused("payload_too_large")
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        if len(raw) != length:
            raise ValueError
        return json.loads(raw, object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise Refused("malformed_request") from None


def problem_status(code):
    return int(_PROBLEMS[code][0][:3])


def request_credentials(environ, session_policy, wrong_method):
    """Return the request headers and the session credentials."""
    headers, proof, csrf, _ = postgres_request_context(
        {key[5:].replace("_", "-").lower(): value
         for key, value in environ.items() if key.startswith("HTTP_")}, session_policy)
    if headers is None or not proof:
        # Without a session there is no tenant, and so no audit trail to write to.
        raise Refused("method_not_allowed" if wrong_method else "unauthenticated")
    return headers, {"session_proof": proof, "csrf_proof": csrf}


def respond(environ, start_response, dispatch):
    """Answer with the status, payload and headers of dispatch, or with a localized problem."""
    request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
    language = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
    arabic = language.strip().lower().split("-", 1)[0] == "ar"
    content_type = "application/json"
    try:
        status, payload, extra = dispatch(environ)
    except Exception as error:
        code = error.code if isinstance(error, (Refused, ReviewError)) else "unavailable"
        if code not in _PROBLEMS or code == "unavailable":
            _log.error("decision_request_failed type=%s", type(error).__name__)
            code = "unavailable"
        status, *titles = _PROBLEMS[code]
        payload = {"type": "urn:qisha:problem:" + code, "title": titles[arabic],
                   "status": int(status[:3]), "code": code, "request_id": request_id}
        if code != "unavailable" and getattr(error, "errors", ()):
            payload["errors"] = error.errors
        content_type, extra = "application/problem+json", []
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    start_response(status, [
        ("Content-Type", content_type + "; charset=utf-8"), ("Cache-Control", "no-store"),
        ("Content-Language", "ar" if arabic else "en"), ("Vary", "Accept-Language"),
        ("Content-Length", str(len(data))), ("X-Request-Id", request_id), *extra])
    return [data]


def create_followups_app(*, open_application, session_policy, authorize):
    store = FollowUpPostgres(open_application, authorize=authorize)

    def dispatch(environ):
        for pattern, method, verb in _ROUTES:
            match = pattern.fullmatch(environ.get("PATH_INFO", ""))
            if match:
                break
        else:
            raise Refused("not_found")
        wrong_method = environ.get("REQUEST_METHOD") != method
        headers, credentials = request_credentials(environ, session_policy, wrong_method)
        identifier = match.group(1)
        try:
            if wrong_method:
                raise Refused("method_not_allowed")
            if verb != "R":
                store.authorize_write(credentials, verb)
            if environ.get("QUERY_STRING"):
                raise Refused("unknown_parameter")
            body = None if verb == "R" else read_body(environ)
        except Refused as refusal:
            store.refuse(credentials, verb, problem_status(refusal.code), refusal.code)
        if verb == "R":
            payload, tag = store.read(credentials, identifier)
        elif verb == "U":
            payload, tag = store.record(credentials, identifier, body, if_match=headers.get("if-match"))
        else:
            payload, tag, replayed = store.declare(
                credentials, identifier, body, idempotency_key=headers.get("idempotency-key"))
            return "201 Created", payload, [("ETag", tag), *([("Idempotent-Replayed", "true")] if replayed else [])]
        return "200 OK", payload, [("ETag", tag)]

    return lambda environ, start_response: respond(environ, start_response, dispatch)
