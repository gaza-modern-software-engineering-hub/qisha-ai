"""API-M-02/03/04 on the current session. Refusals never describe a resource."""
import json
import logging
import re
import secrets
from urllib.parse import parse_qs
from uuid import UUID

from qisha.modules.m02.ports import postgres_request_context
from .release_postgres import ResultReleaseService

_log = logging.getLogger(__name__)
_ROOT = "/api/v1/calculation-runs"
_PATH = re.compile(re.escape(_ROOT) + r"(?:/([^/]+)(/metrics)?)?\Z")
_STATUS = {200: "200 OK", 201: "201 Created", 400: "400 Bad Request", 401: "401 Unauthorized",
           403: "403 Forbidden", 404: "404 Not Found", 405: "405 Method Not Allowed",
           409: "409 Conflict", 413: "413 Content Too Large", 415: "415 Unsupported Media Type",
           422: "422 Unprocessable Entity",
           429: "429 Too Many Requests",
           503: "503 Service Unavailable"}
_TITLES = {
    "malformed_request": ("Malformed request", "طلب غير صالح"),
    "forbidden": ("Forbidden", "ممنوع"),
    "csrf_rejected": ("CSRF validation failed", "فشل التحقق من CSRF"),
    "idempotency_key_reused": ("Conflict", "تعارض"),
    "state_conflict": ("Conflict", "تعارض"),
    "reauth_required": ("Reauthentication required", "إعادة المصادقة مطلوبة"),
    "payload_too_large": ("Payload too large", "حجم الطلب كبير جدًا"),
    "unsupported_media_type": ("Unsupported media type", "نوع المحتوى غير مدعوم"),
    "unauthenticated": ("Unauthenticated", "\u063a\u064a\u0631 \u0645\u0635\u0627\u062f\u0642"),
    "not_found": ("Not found", "\u063a\u064a\u0631 \u0645\u0648\u062c\u0648\u062f"),
    "method_not_allowed": ("Method not allowed", "\u0627\u0644\u0637\u0631\u064a\u0642\u0629 \u063a\u064a\u0631 \u0645\u0633\u0645\u0648\u062d\u0629"),
    "validation_failed": ("Validation failed", "\u0641\u0634\u0644 \u0627\u0644\u062a\u062d\u0642\u0642"),
    "rate_limited": ("Too many requests", "طلبات كثيرة جدًا"),
    "unavailable": ("Service unavailable", "\u0627\u0644\u062e\u062f\u0645\u0629 \u063a\u064a\u0631 \u0645\u062a\u0627\u062d\u0629"),
}


class _Refused(Exception):
    def __init__(self, status, code, headers=()):
        super().__init__(code)
        self.status, self.code, self.headers = status, code, headers


def _language(environ):
    first = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0]
    return "ar" if first.strip().lower().split(";", 1)[0].split("-", 1)[0] == "ar" else "en"


_FILTERS = {"temporal_status": ("current", "stale", "superseded"),
            "kind": ("cohort_indicator", "cohort_skill", "aggregate")}
_SCOPES = ("program_id", "cohort_id", "group_id")


def _page(query):
    known = {"limit", "cursor", *_FILTERS, *_SCOPES}
    if not set(query) <= known or any(len(value) != 1 for value in query.values()):
        raise _Refused(422, "validation_failed")
    values = {key: value[0] for key, value in query.items()}
    try:
        limit = int(values.pop("limit", "50"))
        for key in values.keys() - _FILTERS.keys():
            values[key] = str(UUID(values[key]))
    except ValueError:
        raise _Refused(422, "validation_failed") from None
    if not 1 <= limit <= 200 or any(
            values[key] not in allowed for key, allowed in _FILTERS.items() if key in values):
        raise _Refused(422, "validation_failed")
    return limit, values.pop("cursor", None), values


def create_results_app(*, open_application, session_policy, operation=None):
    """operation(proof, id) gives the status of a run that the caller requested, or None."""
    service = ResultReleaseService(open_application=open_application)

    def dispatch(environ):
        match = _PATH.match(environ.get("PATH_INFO", ""))
        if not match:
            raise _Refused(404, "not_found")
        if environ.get("REQUEST_METHOD") != "GET":
            raise _Refused(405, "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, _, _ = postgres_request_context(headers, session_policy)
        if normalized is None or not proof:
            raise _Refused(401, "unauthenticated")
        query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        run_id, metrics = match.groups()
        if run_id is None:
            limit, cursor, filters = _page(query)
            return service.runs(proof, limit=limit, after=cursor, filters=filters)
        if query:
            raise _Refused(422, "validation_failed")
        if metrics:
            return service.metrics(proof, run_id)
        try:
            return service.run(proof, run_id)
        except PermissionError as error:
            requested = None
            if operation is not None and str(error) == "result_unavailable":
                try:
                    requested = operation(proof, str(UUID(run_id)))
                except ValueError:
                    pass
            if requested is None:
                raise
            return requested

    return problem_app(lambda environ: (200, dispatch(environ), ()),
                       "results_request_failed")


def problem_app(dispatch, fault_event):
    """WSGI shell shared by M11: dispatch returns (status, payload, headers) or refuses.

    A payload of bytes is a finished CSV file; anything else is sent as JSON.
    """
    def app(environ, start_response):
        language = _language(environ)
        request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
        environ["qisha.request_id"] = request_id
        extra, failed = (), True
        try:
            status, payload, extra = dispatch(environ)
            failed = False
        except _Refused as refused:
            status, payload, extra = refused.status, {"code": refused.code}, refused.headers
        except PermissionError as error:
            status, code = ((401, "unauthenticated")
                            if str(error) == "result_unauthenticated" else (404, "not_found"))
            payload = {"code": code}
        except Exception as error:
            _log.error("%s type=%s", fault_event, type(error).__name__)
            status, payload = 503, {"code": "unavailable"}
        if failed:
            payload.update(type="about:blank", status=status, request_id=request_id,
                           title=_TITLES[payload["code"]][language == "ar"])
        media = "application/problem+json" if failed else "application/json"
        if isinstance(payload, bytes):
            media, data = "text/csv", payload
        else:
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        start_response(_STATUS[status], [
            ("Content-Type", media + "; charset=utf-8"),
            ("Cache-Control", "no-store"), ("Content-Language", language),
            ("Vary", "Accept-Language"), ("Content-Length", str(len(data))),
            ("X-Request-Id", request_id), *extra])
        return [data]

    return app
