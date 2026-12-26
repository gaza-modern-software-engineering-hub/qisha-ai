"""API-AS-07, the evidence read, API-PP-03 and API-PP-04. Authority lives in the database."""
import hashlib
import json
import logging
import re
import secrets
from fractions import Fraction
from urllib.parse import parse_qs
from uuid import UUID

from qisha.modules.m02.ports import postgres_request_context

_log = logging.getLogger(__name__)
SCORES, DECISIONS = "/api/v1/assessor-scores", "/api/v1/competency-decisions"
_ONE = re.compile(re.escape(DECISIONS) + r"/([^/]+)\Z")
_MAX_BODY = 64 * 1024
_MAX_SCORES = 600
_RATIONAL = re.compile(r"-?[0-9]{1,11}(/[1-9][0-9]{0,4})?\Z")
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}\Z")
_STATUS = {200: "200 OK", 201: "201 Created", 400: "400 Bad Request", 401: "401 Unauthorized",
           403: "403 Forbidden", 404: "404 Not Found", 405: "405 Method Not Allowed", 409: "409 Conflict",
           413: "413 Content Too Large", 415: "415 Unsupported Media Type", 422: "422 Unprocessable Entity",
           503: "503 Service Unavailable"}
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
    "payload_too_large": (413, "Payload too large", "حجم الطلب كبير جدًا"),
    "unsupported_media_type": (415, "Unsupported media type", "نوع المحتوى غير مدعوم"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}
_REFUSALS = {"step_up_required": "reauth_required", "conflict": "state_conflict", "invalid": "validation_failed",
             "identity_unverified": "forbidden", "missing_evidence": "state_conflict",
             "invalid_evidence": "state_conflict", "invalid_configuration": "state_conflict",
             "unresolved_disagreement": "state_conflict", "demonstrated_failure": "state_conflict"}


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _require(ok, code="validation_failed"):
    if not ok:
        raise _Refused(code)


def _uuid(value):
    try:
        _require(isinstance(value, str))
        return str(UUID(value))
    except ValueError:
        raise _Refused("validation_failed") from None


def _decimal(value):
    """The contract's exact rational, as the finite decimal the rubric scales use."""
    _require(isinstance(value, str) and _RATIONAL.match(value) is not None)
    number = Fraction(value) * 10000
    _require(number.denominator == 1 and abs(number) <= 10 ** 10)
    whole, part = divmod(abs(number.numerator), 10000)
    text = f"{'-' if number < 0 else ''}{whole}"
    return f"{text}.{part:04d}".rstrip("0") if part else text


def _exact(value):
    return {"state": "available", "exact": str(Fraction(value)), "unit": "raw"}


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
    return body


def _score_request(environ):
    body = _body(environ, {"membership_id", "instrument_version_id", "occurrence_id", "indicator_code",
                           "rubric_version_id", "score"})
    code = body["indicator_code"]
    _require(isinstance(code, str) and _CODE.match(code) is not None)
    return {**{name: _uuid(body[name]) for name in
               ("membership_id", "instrument_version_id", "occurrence_id", "rubric_version_id")},
            "indicator_code": code, "value": _decimal(body["score"])}


def _decision_request(environ):
    body = _body(environ, {"trainee_in_program_id", "skill_version_id", "rubric_version_id",
                           "assessor_score_ids", "decision", "reason"})
    ids, reason = body["assessor_score_ids"], body["reason"]
    _require(isinstance(ids, list) and 1 <= len(ids) <= _MAX_SCORES)
    ids = [_uuid(value) for value in ids]
    _require(len(set(ids)) == len(ids))
    _require(body["decision"] in ("reviewed_met", "reviewed_not_met"))
    _require(isinstance(reason, dict) and {"code"} <= set(reason) <= {"code", "note"}
             and all(isinstance(value, str) and len(value) <= 1000 for value in reason.values()))
    return {**{name: _uuid(body[name]) for name in
               ("trainee_in_program_id", "skill_version_id", "rubric_version_id")},
            "assessor_score_ids": sorted(ids), "decision": body["decision"], "reason": reason}


def _score(resource):
    resource["score"] = _exact(resource.pop("value"))
    return resource


def _envelope(resource, request_id):
    """The W04-03 single-resource and list envelope; the synthetic marker travels in meta."""
    synthetic = resource.pop("synthetic")
    return {**resource, "meta": {"privacy_level": "L2", "synthetic": synthetic, "request_id": request_id}}


def create_competency_app(*, open_application, session_policy):
    """open_application(proof) must only bind the tenant for one transaction. It must not take
    app.lock_int001_session, not even shared: each command takes the exclusive authority lock first,
    and upgrading from a shared lock deadlocks concurrent requests."""
    def call(proof, statement, *values):
        # The transaction commits before a refusal is raised, so its audit event persists.
        with open_application(proof) as sql:
            with sql.cursor() as cursor:
                row = cursor.execute(statement, values).fetchone()
        outcome = next(iter(row.values())) if isinstance(row, dict) else row[0]
        if "refusal" in outcome:
            raise _Refused(_REFUSALS.get(outcome["refusal"], outcome["refusal"]))
        return outcome

    def dispatch(environ, request_id):
        path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD")
        one = _ONE.match(path)
        _require(path in (SCORES, DECISIONS) or one is not None, "not_found")
        allowed = ("GET",) if one else ("GET", "POST") if path == SCORES else ("POST",)
        _require(method in allowed, "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, csrf, _ = postgres_request_context(headers, session_policy)
        _require(normalized is not None and bool(proof), "unauthenticated")
        try:
            query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=4)
        except ValueError:
            raise _Refused("malformed_request") from None
        if method == "GET":
            if one:
                _require(not query)
                found = call(proof, "SELECT app.m10_read_decision(%s, %s)", proof, _uuid(one.group(1)))
                resource = found["resource"]
            else:
                names = ("trainee_in_program_id", "rubric_version_id")
                _require(set(query) == set(names) and all(len(value) == 1 for value in query.values()))
                found = call(proof, "SELECT app.m10_read_scores(%s, %s, %s)", proof,
                             *(_uuid(query[name][0]) for name in names))
                resource = found["resource"]
                resource["data"] = [_score(row) for row in resource["data"]]
                resource["page"] = {"next_cursor": None, "has_more": False}
            tag = hashlib.sha256(json.dumps(resource, sort_keys=True).encode()).hexdigest()
            return 200, _envelope(resource, request_id), [("ETag", f'"{tag}"')]
        _require(not query)
        key = headers.get("idempotency-key", "")
        _require(1 <= len(key) <= 128 and key.isascii() and key.isprintable())
        scoring = path == SCORES
        request = (_score_request if scoring else _decision_request)(environ)
        statement = ("SELECT app.m10_record_score(%s, %s, %s, %s::jsonb)" if scoring
                     else "SELECT app.m10_decide(%s, %s, %s, %s::jsonb)")
        done = call(proof, statement, proof, csrf, key, json.dumps(request, sort_keys=True))
        resource = _score(done["resource"]) if scoring else done["resource"]
        return 201, _envelope(resource, request_id), [("Idempotent-Replayed", "true")] if done["replayed"] else []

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
                _log.error("competency_request_failed type=%s", type(error).__name__)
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
