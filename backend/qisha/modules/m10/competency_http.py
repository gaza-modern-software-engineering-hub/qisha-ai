"""API-PP-03/04 HTTP surface for competency decisions."""
import hashlib
import json
from urllib.parse import parse_qs, unquote

from .competency import CompetencyError, CompetencyService

_MESSAGES = {
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "conflict": ("Conflict", "تعارض"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
}
_STATUSES = {401: "401 Unauthorized", 403: "403 Forbidden",
             404: "404 Not Found", 405: "405 Method Not Allowed",
             409: "409 Conflict", 422: "422 Unprocessable Entity",
             503: "503 Service Unavailable"}


def _etag(record):
    raw = json.dumps(record, sort_keys=True).encode()
    return '"' + hashlib.sha256(raw).hexdigest()[:32] + '"'


def create_competency_app(source, *, resolve_principal, permit,
                          record_event, check_unsafe):
    service = CompetencyService(
        source, permit=permit, record_event=record_event)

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
        values = query.get("language", ["en"])
        language = values[0] if len(values) == 1 \
            and values[0] in {"ar", "en"} else None
        if language is None or set(query) - {"language"}:
            return error(sr, 422, "validation_failed", "en")
        path = environ.get("PATH_INFO", "")
        method = environ.get("REQUEST_METHOD")
        is_collection = path == "/api/v1/competency-decisions"
        ident = None
        if path.startswith("/api/v1/competency-decisions/"):
            ident = unquote(path[len("/api/v1/competency-decisions/"):])
        if not is_collection and not ident:
            return error(sr, 404, "not_found", language)
        if (is_collection and method != "POST") or \
                (ident and method != "GET"):
            return error(sr, 405, "method_not_allowed", language)
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict):
            return error(sr, 401, "unauthenticated", language)
        try:
            if is_collection:
                try:
                    csrf_ok = check_unsafe(environ, principal)
                except Exception:
                    csrf_ok = False
                if csrf_ok is not True:
                    raise CompetencyError(403, "forbidden")
                try:
                    length = int(environ.get("CONTENT_LENGTH") or 0)
                except (TypeError, ValueError):
                    length = -1
                if length < 0 or length > 65536:
                    raise CompetencyError(422, "validation_failed")
                raw = environ["wsgi.input"].read(length) \
                    if length else b""
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    raise CompetencyError(
                        422, "validation_failed") from None
                record = service.decide(
                    principal, payload,
                    environ.get("HTTP_IDEMPOTENCY_KEY", ""))
                return respond(sr, "201 Created", record, language,
                               etag=_etag(record))
            if not ident or "/" in ident or "\\" in ident:
                raise CompetencyError(404, "not_found")
            record = service.get(principal, ident)
            etag = _etag(record)
            if environ.get("HTTP_IF_NONE_MATCH") == etag:
                sr("304 Not Modified", [("etag", etag),
                                        ("cache-control", "no-store")])
                return [b""]
            return respond(sr, "200 OK", record, language, etag=etag)
        except CompetencyError as exc:
            return error(sr, exc.status, exc.code, language)

    return app
