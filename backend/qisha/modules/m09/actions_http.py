"""WSGI surface API-C-11..C-15."""
import json
import re

from .review import ReviewError as RecommendationError

MAX_BODY = 64 * 1024
_MESSAGES = {
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "state_conflict": ("State conflict", "تعارض الحالة"),
    "precondition_required": ("Precondition required",
                              "شرط مسبق مطلوب"),
    "precondition_failed": ("Precondition failed", "فشل الشرط"),
    "audit_unavailable": ("Audit unavailable", "التدقيق غير متاح"),
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
}


def create_actions_app(service, *, resolve_principal, check_unsafe=None):
    def respond(sr, status, payload, extra=()):
        body = json.dumps(payload).encode()
        sr(status, [("content-type", "application/json"),
                    ("cache-control", "no-store"), *extra])
        return [body]

    def app(environ, sr):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        language = "ar" if "language=ar" in environ.get(
            "QUERY_STRING", "") else "en"
        try:
            principal = resolve_principal(environ)
            if not principal:
                raise RecommendationError(401, "unauthenticated")

            def body():
                if not check_unsafe or not check_unsafe(
                        environ, principal):
                    raise RecommendationError(403, "forbidden")
                try:
                    length = int(environ.get("CONTENT_LENGTH") or 0)
                except ValueError:
                    raise RecommendationError(422, "validation_failed")
                if length < 0 or length > MAX_BODY:
                    raise RecommendationError(422, "validation_failed")
                raw = environ["wsgi.input"].read(length)
                try:
                    parsed = json.loads(raw or b"{}")
                except ValueError:
                    raise RecommendationError(422, "validation_failed")
                if not isinstance(parsed, dict):
                    raise RecommendationError(422, "validation_failed")
                return parsed

            m = re.fullmatch(
                r"/api/v1/reviews/([^/]+)/corrective-actions", path)
            if m and method == "POST":
                result = service.create(
                    principal, m.group(1), body(),
                    environ.get("HTTP_IDEMPOTENCY_KEY"))
                return respond(sr, "201 Created", result)
            if path == "/api/v1/corrective-actions" and method == "GET":
                qs = environ.get("QUERY_STRING", "")
                params = dict(p.split("=", 1) for p in qs.split("&")
                              if "=" in p)
                overdue = params.get("overdue")
                return respond(sr, "200 OK", {"items": service.list_actions(
                    principal, state=params.get("state"),
                    overdue=(overdue == "true") if overdue else None,
                    owner_me=params.get("owner") == "me")})
            m = re.fullmatch(r"/api/v1/corrective-actions/([^/]+)", path)
            if m and method == "GET":
                result = service.get(principal, m.group(1))
                return respond(sr, "200 OK", result,
                               [("etag", f'"{result["version"]}"')])
            if m and method == "PATCH":
                result = service.patch(
                    principal, m.group(1), body(),
                    environ.get("HTTP_IF_MATCH"))
                return respond(sr, "200 OK", result)
            m = re.fullmatch(
                r"/api/v1/corrective-actions/([^/]+)/archive", path)
            if m and method == "POST":
                result = service.archive(
                    principal, m.group(1), body(),
                    environ.get("HTTP_IF_MATCH"))
                return respond(sr, "200 OK", result)
            raise RecommendationError(404, "not_found")
        except RecommendationError as exc:
            en, ar = _MESSAGES.get(exc.code, (exc.code, exc.code))
            return respond(sr, f"{exc.status} Error", {"error": {
                "code": exc.code,
                "message": ar if language == "ar" else en}})

    return app
