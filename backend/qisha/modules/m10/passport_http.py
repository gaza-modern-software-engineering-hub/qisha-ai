"""API-PP-01/02, API-M-09, API-AU-03 HTTP surface.

No download, share, public-link, or certificate route exists.
"""
import json
from urllib.parse import parse_qs, unquote

from .passport import PassportError, PassportService

_MESSAGES = {
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
}
_STATUSES = {
    401: "401 Unauthorized", 403: "403 Forbidden",
    404: "404 Not Found", 405: "405 Method Not Allowed",
    422: "422 Unprocessable Entity",
    503: "503 Service Unavailable",
}


def create_passport_app(source, *, resolve_principal, permit,
                        record_event):
    service = PassportService(
        source, permit=permit, record_event=record_event)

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
        values = query.get("language", ["en"])
        language = values[0] if len(values) == 1 \
            and values[0] in {"ar", "en"} else None
        if language is None or set(query) - {"language"}:
            return error(sr, 422, "validation_failed", "en")
        if environ.get("REQUEST_METHOD") != "GET":
            return error(sr, 405, "method_not_allowed", language)
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict):
            return error(sr, 401, "unauthenticated", language)
        path = environ.get("PATH_INFO", "")
        try:
            if path == "/api/v1/me/passport":
                payload = service.own(principal, language)
            elif path == "/api/v1/me/results":
                payload = service.own_results(principal, language)
            elif path == "/api/v1/me/activity":
                payload = service.own_activity(principal)
            elif path.startswith("/api/v1/passports/"):
                ident = unquote(path[len("/api/v1/passports/"):])
                if not ident or "/" in ident or "\\" in ident:
                    raise PassportError(404, "not_found")
                payload = service.institutional(
                    principal, ident, language)
            else:
                raise PassportError(404, "not_found")
        except PassportError as exc:
            return error(sr, exc.status, exc.code, language)
        return respond(sr, "200 OK", payload, language)

    return app
