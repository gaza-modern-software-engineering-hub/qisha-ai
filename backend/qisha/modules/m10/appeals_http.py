"""API-PP-05 to API-PP-10, appeals on an item of the trainee's own Passport.

Authority, routing and every state live in the database (migration 068). An appeal is answered by its
status, reason and the handler's role; no response names a member of staff.
"""
import json
import logging
import re
import secrets
from urllib.parse import parse_qs
from uuid import UUID

from qisha.modules.m02.ports import postgres_request_context

_log = logging.getLogger(__name__)
_OWN, _QUEUE = "/api/v1/me/appeals", "/api/v1/appeals"
_ONE = re.compile(re.escape(_QUEUE) + r"/([^/]+)(?:/(decision|escalate))?\Z")
_MAX_BODY = 16 * 1024
_STATES = ("submitted", "pending_reviewer", "in_review", "escalated", "accepted", "rejected")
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
    "escalation_required": (409, "Escalation to an Expert required", "يلزم التصعيد إلى خبير"),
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


def _body(environ, fields, note_limit):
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
    note = _text(reason["note"], note_limit) if "note" in reason else None
    return body, _text(reason["code"], 64), note


def _version(headers):
    tag = headers.get("if-match")
    if tag is None:
        return None
    found = re.fullmatch(r'"([1-9][0-9]{0,8})"', tag.strip())
    _require(found is not None, "precondition_failed")
    return int(found.group(1))


def _meta(outcome, request_id):
    return {"privacy_level": "L2", "synthetic": outcome["synthetic"], "request_id": request_id}


def create_appeals_app(*, open_application, session_policy):
    """open_application(proof) binds the tenant for one transaction, which commits when it returns."""
    def call(event, proof, statement, *values, appeal=None):
        # The transaction commits before a refusal is raised, so its audit event persists.
        try:
            with open_application(proof) as sql:
                with sql.cursor() as cursor:
                    row = cursor.execute(f"{statement}, app.m10_synthetic_label()", values).fetchone()
        except Exception:
            # The fault undid its own transaction, so the record of it needs another one.
            try:
                with open_application(proof) as sql:
                    sql.execute("SELECT app.m10_record_appeal_fault(%s, %s, %s)", (proof, event, appeal))
            except Exception as error:
                _log.error("appeal_fault_unrecorded type=%s", type(error).__name__)
            raise
        outcome, synthetic = row.values() if isinstance(row, dict) else row
        if "refusal" in outcome:
            raise _Refused(outcome["refusal"])
        return {**outcome, "synthetic": synthetic}

    def collection(environ, proof, request_id, own):
        try:
            query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=5)
        except ValueError:
            raise _Refused("malformed_request") from None
        known = set() if own else {"cursor", "limit", "state", "assigned_to"}
        _require(set(query) <= known and all(len(value) == 1 for value in query.values()))
        limit = query.get("limit", ["200" if own else "50"])[0]
        _require(re.fullmatch(r"[1-9][0-9]{0,2}", limit) is not None and int(limit) <= 200)
        state = query.get("state", [None])[0]
        _require(state is None or state in _STATES)
        _require(query.get("assigned_to", ["me"]) == ["me"])
        after = _uuid(query["cursor"][0]) if "cursor" in query else None
        found = call("appeal.read", proof, "SELECT app.m10_list_appeals(%s, %s, %s, %s, %s, %s)", proof, own, state,
                     "assigned_to" in query, after, int(limit) + 1)
        more = len(found["data"]) > int(limit)
        data = found["data"][:int(limit)]
        # The contract gives the caller's own appeals no cursor.
        following = found["after"] if not more else None if own else data[-1]["id"]
        return {"data": data, "meta": _meta(found, request_id),
                "page": {"next_cursor": following, "has_more": more or following is not None}}

    def dispatch(environ, request_id):
        path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD")
        one = _ONE.match(path)
        _require(path in (_OWN, _QUEUE) or one is not None, "not_found")
        verb = one.group(2) if one else None
        allowed = ("GET", "POST") if path == _OWN else ("POST",) if verb else ("GET",)
        _require(method in allowed, "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, csrf, _ = postgres_request_context(headers, session_policy)
        _require(normalized is not None and bool(proof), "unauthenticated")
        if one is None and method == "GET":
            return 200, collection(environ, proof, request_id, path == _OWN), []
        _require(not environ.get("QUERY_STRING"))
        if one is None:
            body, code, note = _body(environ, {"evidence_item_ref", "reason"}, 500)
            key, item = headers.get("idempotency-key", ""), body["evidence_item_ref"]
            _require(1 <= len(key) <= 128 and key.isascii() and key.isprintable())
            _require(isinstance(item, dict) and {"dimension"} <= set(item) <= {
                "dimension", "skill_version_id", "source_ref"})
            skill = _uuid(item["skill_version_id"]) if "skill_version_id" in item else None
            source = _text(item["source_ref"], 200) if "source_ref" in item else None
            done = call("appeal.submitted", proof, "SELECT app.m10_submit_appeal(%s, %s, %s, %s, %s, %s, %s, %s)",
                        proof, csrf, key, skill, _text(item["dimension"], 64), source, code, note)
            status, extra = 201, [("Idempotent-Replayed", "true")] if done["replayed"] else []
        else:
            identifier = _uuid(one.group(1), "not_found")
            if verb:
                body, code, note = _body(environ, {"reason"} | ({"decision"} if verb == "decision" else set()), 1000)
                if verb == "decision":
                    _require(body["decision"] in ("accept", "reject"))
                state = "escalated" if verb == "escalate" else body["decision"] + "ed"
                done = call("appeal.escalated" if verb == "escalate" else "appeal.decided", proof,
                            "SELECT app.m10_decide_appeal(%s, %s, %s, %s, %s, %s, %s)", proof, csrf, identifier,
                            _version(headers), state, code, note, appeal=identifier)
            else:
                done = call("appeal.read", proof, "SELECT app.m10_read_appeal(%s, %s)", proof, identifier,
                            appeal=identifier)
            status, extra = 200, [("ETag", f'"{done["resource"]["version"]}"')]
        return status, {**done["resource"], "meta": _meta(done, request_id)}, extra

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
                # Class name only: driver messages can carry the note.
                _log.error("appeal_request_failed type=%s", type(error).__name__)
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
