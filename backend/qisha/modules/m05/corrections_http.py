"""API-I-14 to API-I-18, corrections of committed records. Authority lives in the database."""
import json
import logging
import re
import secrets
from urllib.parse import parse_qs
from uuid import UUID

from qisha.modules.m02.ports import postgres_request_context

_log = logging.getLogger(__name__)
CORRECTIONS = "/api/v1/corrections"
_ONE = re.compile(re.escape(CORRECTIONS) + r"/([^/]+)(?:/(approve|reject))?\Z")
_MAX_BODY = 16 * 1024
_STATES = ("requested", "approved", "rejected")
_STATUS = {200: "200 OK", 201: "201 Created", 400: "400 Bad Request", 401: "401 Unauthorized",
           403: "403 Forbidden", 404: "404 Not Found", 405: "405 Method Not Allowed", 409: "409 Conflict",
           412: "412 Precondition Failed", 413: "413 Content Too Large", 415: "415 Unsupported Media Type",
           422: "422 Unprocessable Entity", 428: "428 Precondition Required", 503: "503 Service Unavailable"}
_PROBLEMS = {
    "malformed_request": (400, "Malformed request", "طلب غير صالح"),
    "unauthenticated": (401, "Unauthenticated", "غير مصادق"),
    "forbidden": (403, "Forbidden", "ممنوع"),
    "csrf_rejected": (403, "CSRF validation failed", "فشل التحقق من CSRF"),
    "reauth_required": (403, "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "separation_of_duties": (403, "Alternative reviewer required", "يتطلّب مراجعًا بديلًا"),
    "not_found": (404, "Not found", "غير موجود"),
    "method_not_allowed": (405, "Method not allowed", "الطريقة غير مسموحة"),
    "state_conflict": (409, "State conflict", "تعارض في الحالة"),
    "idempotency_key_reused": (409, "Idempotency key reused", "أُعيد استخدام مفتاح التكرار"),
    "precondition_failed": (412, "Precondition failed", "لم يتحقق الشرط المسبق"),
    "payload_too_large": (413, "Payload too large", "حجم الطلب كبير جدًا"),
    "unsupported_media_type": (415, "Unsupported media type", "نوع المحتوى غير مدعوم"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "precondition_required": (428, "Precondition required", "الشرط المسبق مطلوب"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _require(ok, code="validation_failed"):
    if not ok:
        raise _Refused(code)


def _uuid(value, code="validation_failed"):
    try:
        _require(isinstance(value, str), code)
        return str(UUID(value))
    except ValueError:
        raise _Refused(code) from None


def _text(value, limit):
    # PostgreSQL text holds neither a null character nor half of a surrogate pair.
    _require(isinstance(value, str) and len(value) <= limit and "\0" not in value
             and not any("\ud800" <= character <= "\udfff" for character in value))
    return value


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate_field")
    return value


def _finite(_):
    raise ValueError("non_finite_number")


def _body(environ, fields):
    _require(environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() == "application/json",
             "unsupported_media_type")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        _require(length <= _MAX_BODY, "payload_too_large")
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        _require(raw and len(raw) == length, "malformed_request")
        body = json.loads(raw, object_pairs_hook=_unique, parse_constant=_finite)
    except (ValueError, RecursionError):
        raise _Refused("malformed_request") from None
    _require(isinstance(body, dict) and set(body) == fields)
    reason = body["reason"]
    _require(isinstance(reason, dict) and {"code"} <= set(reason) <= {"code", "note"})
    note = _text(reason["note"], 1000) if "note" in reason else None
    return body, _text(reason["code"], 64), note


def _version(headers):
    tag = headers.get("if-match")
    if tag is None:
        return None
    found = re.fullmatch(r'"([1-9][0-9]{0,8})"', tag.strip())
    _require(found is not None, "precondition_failed")
    return int(found.group(1))


def create_corrections_app(*, open_application, session_policy):
    """open_application(proof) binds the tenant for one transaction, which commits when it returns."""
    def call(event, proof, statement, *values, correction=None, source=None):
        # The transaction commits before a refusal is raised, so its audit event persists.
        try:
            with open_application(proof) as sql:
                with sql.cursor() as cursor:
                    row = cursor.execute(statement, values).fetchone()
        except Exception:
            # The fault undid its own transaction, so the record of it needs another one.
            try:
                with open_application(proof) as sql:
                    sql.execute("SELECT app.m05_record_correction_fault(%s, %s, %s, %s)",
                                (proof, event, correction, source))
            except Exception as error:
                _log.error("correction_fault_unrecorded type=%s", type(error).__name__)
            raise
        outcome = next(iter(row.values())) if isinstance(row, dict) else row[0]
        if "refusal" in outcome:
            raise _Refused(outcome["refusal"])
        return outcome

    def collection(environ, proof, request_id):
        try:
            query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=4)
        except ValueError:
            raise _Refused("malformed_request") from None
        _require(set(query) <= {"cursor", "limit", "state"} and all(len(value) == 1 for value in query.values()))
        limit = query.get("limit", ["50"])[0]
        _require(re.fullmatch(r"[1-9][0-9]{0,2}", limit) is not None and int(limit) <= 200)
        state = query.get("state", [None])[0]
        _require(state is None or state in _STATES)
        after = _uuid(query["cursor"][0]) if "cursor" in query else None
        found = call("correction.read", proof, "SELECT app.m05_list_corrections(%s, %s, %s, %s)", proof, state, after, int(limit) + 1)
        data = found["data"]
        more = len(data) > int(limit)
        data = data[:int(limit)]
        return {"data": data, "page": {"next_cursor": data[-1]["id"] if more else None, "has_more": more},
                "meta": {"privacy_level": "L2", "synthetic": True, "request_id": request_id}}

    def dispatch(environ, request_id):
        path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD")
        one = _ONE.match(path)
        _require(path == CORRECTIONS or one is not None, "not_found")
        allowed = ("GET", "POST") if one is None else ("POST",) if one.group(2) else ("GET",)
        _require(method in allowed, "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, csrf, _ = postgres_request_context(headers, session_policy)
        _require(normalized is not None and bool(proof), "unauthenticated")
        if one is None and method == "GET":
            return 200, collection(environ, proof, request_id), []
        _require(not environ.get("QUERY_STRING"))
        if one is None:
            body, code, note = _body(environ, {"source_record_id", "field", "new_value", "reason"})
            key = headers.get("idempotency-key", "")
            _require(1 <= len(key) <= 128 and key.isascii() and key.isprintable())
            source = _uuid(body["source_record_id"])
            done = call("correction.requested", proof,
                        "SELECT app.m05_request_correction(%s, %s, %s, %s, %s, %s, %s, %s)", proof, csrf, key,
                        source, _text(body["field"], 64), _text(body["new_value"], 200),
                        code, note, source=source)
            return 201, done["resource"], [("Idempotent-Replayed", "true")] if done["replayed"] else []
        identifier = _uuid(one.group(1), "not_found")
        if one.group(2):
            _, code, note = _body(environ, {"reason"})
            decision = {"approve": "approved", "reject": "rejected"}[one.group(2)]
            done = call("correction." + decision, proof,
                        "SELECT app.m05_decide_correction(%s, %s, %s, %s, %s, %s, %s)", proof, csrf,
                        identifier, _version(headers), decision, code, note, correction=identifier)
        else:
            done = call("correction.read", proof, "SELECT app.m05_read_correction(%s, %s)", proof, identifier,
                        correction=identifier)
        resource = done["resource"]
        return 200, resource, [("ETag", f'"{resource["version"]}"')]

    def app(environ, start_response):
        language = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
        language = "ar" if language.strip().lower().split("-", 1)[0] == "ar" else "en"
        request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
        extra, media = [], "application/json"
        try:
            status, payload, extra = dispatch(environ, request_id)
        except Exception as error:
            if isinstance(error, _Refused):
                code = error.code
            else:
                # Class name only: driver messages can carry the corrected value.
                _log.error("correction_request_failed type=%s", type(error).__name__)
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
