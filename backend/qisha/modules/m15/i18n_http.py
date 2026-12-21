"""API-L-01 catalog and API-S-09 preferences HTTP surface."""
import hashlib
import json
from urllib.parse import parse_qs

from .catalog import DIGITS, LOCALES, catalog


class I18nError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


class PreferenceService:
    def __init__(self, store=None):
        self.store = store if store is not None else {}

    def patch(self, principal, payload):
        if not isinstance(principal, dict) \
                or not principal.get("user_id") \
                or not principal.get("tenant_id"):
            raise I18nError(401, "unauthenticated")
        if not isinstance(payload, dict) or not payload \
                or not set(payload) <= {"locale", "digits"}:
            raise I18nError(422, "validation_failed")
        if "locale" in payload and payload["locale"] not in LOCALES:
            raise I18nError(422, "validation_failed")
        if "digits" in payload and payload["digits"] not in DIGITS:
            raise I18nError(422, "validation_failed")
        key = (principal["tenant_id"], principal["user_id"])
        current = dict(self.store.get(
            key, {"locale": "ar", "digits": "western"}))
        current.update(payload)  # last-write-wins, display only
        self.store[key] = current
        return {**current, "direction": LOCALES[current["locale"]]}


def create_i18n_app(*, resolve_principal, check_unsafe,
                    preferences=None):
    service = preferences or PreferenceService()

    def app(environ, start_response):
        def send(status, payload, extra=()):
            body = json.dumps(payload, ensure_ascii=False).encode()
            start_response(status, [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"), *extra])
            return [body]
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict) \
                or not principal.get("user_id"):
            return send("401 Unauthorized",
                        {"error": {"code": "unauthenticated"}})
        method, path = environ.get("REQUEST_METHOD"), \
            environ.get("PATH_INFO", "")
        if path == "/api/v1/i18n/catalog":
            if method != "GET":
                return send("405 Method Not Allowed",
                            {"error": {"code": "method_not_allowed"}})
            query = parse_qs(environ.get("QUERY_STRING", ""),
                             keep_blank_values=True)
            if set(query) - {"locale"}:
                return send("422 Unprocessable Entity",
                            {"error": {"code": "validation_failed"}})
            locale = query.get("locale", ["ar"])[0]
            if locale not in LOCALES:
                return send("422 Unprocessable Entity",
                            {"error": {"code": "validation_failed"}})
            payload = catalog(locale)
            etag = '"' + hashlib.sha256(json.dumps(
                payload, sort_keys=True,
                ensure_ascii=False).encode()).hexdigest()[:32] + '"'
            if environ.get("HTTP_IF_NONE_MATCH") == etag:
                start_response("304 Not Modified",
                               [("ETag", etag),
                                ("Cache-Control", "private, max-age=60")])
                return [b""]
            body = json.dumps(payload, ensure_ascii=False).encode()
            start_response("200 OK", [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))), ("ETag", etag),
                ("Cache-Control", "private, max-age=60"),
                ("Content-Language", locale)])
            return [body]
        if path == "/api/v1/me/preferences":
            if method != "PATCH":
                return send("405 Method Not Allowed",
                            {"error": {"code": "method_not_allowed"}})
            try:
                if check_unsafe(environ, principal) is not True:
                    raise I18nError(403, "forbidden")
            except I18nError as exc:
                return send("403 Forbidden",
                            {"error": {"code": exc.code}})
            except Exception:
                return send("403 Forbidden",
                            {"error": {"code": "forbidden"}})
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > 65536:
                return send("413 Payload Too Large",
                            {"error": {"code": "too_large"}})
            try:
                payload = json.loads(
                    environ["wsgi.input"].read(length) or b"{}")
                result = service.patch(principal, payload)
            except I18nError as exc:
                return send(f"{exc.status} Error",
                            {"error": {"code": exc.code}})
            except Exception:
                return send("422 Unprocessable Entity",
                            {"error": {"code": "validation_failed"}})
            return send("200 OK", result)
        return send("404 Not Found", {"error": {"code": "not_found"}})
    return app
