"""API-PP-05..10 + API-I-14/17/18 HTTP surface."""
import hashlib
import json
from urllib.parse import parse_qs, unquote

from .appeals import AppealError, AppealService

_MESSAGES = {
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "conflict": ("Conflict", "تعارض"),
    "escalation_required": ("Escalation required", "يلزم التصعيد"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
}
_STATUSES = {401: "401 Unauthorized", 403: "403 Forbidden",
             404: "404 Not Found", 405: "405 Method Not Allowed",
             409: "409 Conflict", 412: "412 Precondition Failed",
             422: "422 Unprocessable Entity",
             428: "428 Precondition Required",
             503: "503 Service Unavailable"}


def _etag(record):
    return '"' + str(record.get("version", 1)) + '"'


def create_appeals_app(source, *, resolve_principal, permit,
                       record_event, check_unsafe, commit_accept):
    service = AppealService(source, permit=permit,
                            record_event=record_event,
                            commit_accept=commit_accept)

    def respond(sr, status, payload, language, etag=None):
        headers = [("content-type", "application/json"),
                   ("cache-control", "no-store"),
                   ("content-language", language),
                   ("vary", "Accept-Language")]
        if etag:
            headers.append(("etag", etag))
        sr(status, headers)
        return [json.dumps(payload, ensure_ascii=False).encode()]

    def error(sr, status, code, language):
        en, ar = _MESSAGES.get(code, _MESSAGES["validation_failed"])
        return respond(sr, _STATUSES[status], {"error": {
            "code": code,
            "message": ar if language == "ar" else en}}, language)

    def app(environ, sr):
        if not isinstance(environ, dict):
            environ = {}
        query = parse_qs(environ.get("QUERY_STRING", ""),
                         keep_blank_values=True) \
            if isinstance(environ.get("QUERY_STRING", ""), str) else {}
        values = query.get("language", ["en"])
        language = values[0] if len(values) == 1 \
            and values[0] in {"ar", "en"} else None
        if language is None or set(query) - {"language", "state",
                                             "assigned_to"}:
            return error(sr, 422, "validation_failed", "en")
        path = environ.get("PATH_INFO", "")
        method = environ.get("REQUEST_METHOD")
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict):
            return error(sr, 401, "unauthenticated", language)

        def body():
            try:
                csrf_ok = check_unsafe(environ, principal)
            except Exception:
                csrf_ok = False
            if csrf_ok is not True:
                raise AppealError(403, "forbidden")
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except (TypeError, ValueError):
                length = -1
            if length < 0 or length > 65536:
                raise AppealError(422, "validation_failed")
            raw = environ["wsgi.input"].read(length) if length else b""
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                raise AppealError(422, "validation_failed") from None

        def if_match():
            raw = environ.get("HTTP_IF_MATCH")
            if raw is None:
                return None
            try:
                return int(raw.strip('"'))
            except (ValueError, AttributeError):
                return -1

        try:
            if path == "/api/v1/me/appeals":
                if method == "POST":
                    record = service.submit_appeal(
                        principal, body(),
                        environ.get("HTTP_IDEMPOTENCY_KEY", ""))
                    return respond(sr, "201 Created", record, language,
                                   etag=_etag(record))
                if method == "GET":
                    return respond(sr, "200 OK",
                                   service.list_own_appeals(principal),
                                   language)
                return error(sr, 405, "method_not_allowed", language)
            if path == "/api/v1/appeals" and method == "GET":
                state = query.get("state", [None])[0]
                assigned = query.get("assigned_to", [None])[0]
                return respond(sr, "200 OK", service.list_appeals(
                    principal, state=state, assigned_to=assigned),
                    language)
            if path == "/api/v1/corrections" and method == "POST":
                record = service.request_correction(
                    principal, body(),
                    environ.get("HTTP_IDEMPOTENCY_KEY", ""))
                return respond(sr, "201 Created", record, language,
                               etag=_etag(record))
            for prefix, actions in (
                    ("/api/v1/appeals/", {"decision", "escalate"}),
                    ("/api/v1/corrections/", {"approve", "reject"})):
                if path.startswith(prefix):
                    rest = unquote(path[len(prefix):])
                    parts = rest.split("/")
                    if len(parts) == 1 and parts[0] and \
                            prefix.startswith("/api/v1/appeals"):
                        if method != "GET":
                            return error(sr, 405, "method_not_allowed",
                                         language)
                        record = service.get_appeal(principal, parts[0])
                        etag = _etag(record)
                        if environ.get("HTTP_IF_NONE_MATCH") == etag:
                            sr("304 Not Modified",
                               [("etag", etag),
                                ("cache-control", "no-store")])
                            return [b""]
                        return respond(sr, "200 OK", record, language,
                                       etag=etag)
                    if len(parts) == 2 and parts[0] \
                            and parts[1] in actions:
                        if method != "POST":
                            return error(sr, 405, "method_not_allowed",
                                         language)
                        payload = body()
                        if parts[1] == "decision":
                            record = service.decide_appeal(
                                principal, parts[0], payload, if_match())
                        elif parts[1] == "escalate":
                            record = service.escalate_appeal(
                                principal, parts[0], payload, if_match())
                        elif parts[1] == "approve":
                            record = service.approve_correction(
                                principal, parts[0], payload, if_match())
                        else:
                            record = service.reject_correction(
                                principal, parts[0], payload, if_match())
                        return respond(sr, "200 OK", record, language,
                                       etag=_etag(record))
                    return error(sr, 404, "not_found", language)
            return error(sr, 404, "not_found", language)
        except AppealError as exc:
            return error(sr, exc.status, exc.code, language)

    return app
