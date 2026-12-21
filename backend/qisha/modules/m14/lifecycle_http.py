"""API-RT-01/02/04 HTTP surface; no deletion trigger endpoint."""
import json
from urllib.parse import urlparse

from .lifecycle import LifecycleError

_MESSAGES = {
    "unauthenticated": ("Authentication required", "يلزم تسجيل الدخول"),
    "forbidden": ("Forbidden", "غير مسموح"),
    "not_found": ("Not found", "غير موجود"),
    "conflict": ("Conflict", "تعارض"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "unavailable": ("Unavailable", "غير متاح"),
    "method_not_allowed": ("Method not allowed", "طريقة غير مسموحة"),
}


def create_lifecycle_app(service, *, resolve_principal, check_unsafe):
    def app(environ, start_response):
        path = urlparse(environ.get("PATH_INFO", "")).path
        method = environ.get("REQUEST_METHOD", "GET")
        lang = "ar" if "ar" in environ.get(
            "HTTP_ACCEPT_LANGUAGE", "") else "en"

        def send(status, payload):
            body = json.dumps(payload).encode()
            start_response(f"{status} X", [
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                ("Content-Language", lang)])
            return [body]

        def error(status, code):
            en, ar = _MESSAGES[code]
            return send(status, {"error": {
                "code": code, "message": ar if lang == "ar" else en}})

        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict):
            return error(401, "unauthenticated")
        try:
            if path == "/api/v1/retention-schedules" and method == "GET":
                return send(200, service.list_schedules(principal))
            if path == "/api/v1/retention-schedules" and method == "POST":
                if check_unsafe(environ, principal) is not True:
                    return error(403, "forbidden")
                length = int(environ.get("CONTENT_LENGTH") or 0)
                if length < 0 or length > 65536:
                    return error(422, "validation_failed")
                payload = json.loads(
                    environ["wsgi.input"].read(length) or b"{}")
                return send(201, service.propose_schedule(
                    principal, payload,
                    environ.get("HTTP_IDEMPOTENCY_KEY", "")))
            if path == "/api/v1/deletion-jobs" and method == "GET":
                return send(200, service.list_deletion_jobs(principal))
            if path in {"/api/v1/retention-schedules",
                        "/api/v1/deletion-jobs"}:
                return error(405, "method_not_allowed")
            return error(404, "not_found")
        except LifecycleError as exc:
            return error(exc.status, exc.code)
        except Exception:
            return error(422, "validation_failed")
    return app
