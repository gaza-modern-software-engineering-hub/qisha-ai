"""API-M-10 job status HTTP surface (S4-BL-030)."""
import json
import secrets
from urllib.parse import unquote, urlsplit

from .jobs import JobError

_MSG = {
    "unauthenticated": ("Authentication required", "المصادقة مطلوبة"),
    "forbidden": ("Access denied", "الوصول مرفوض"),
    "not_found": ("Not found", "غير موجود"),
    "invalid_request": ("Invalid request", "طلب غير صالح"),
    "conflict": ("Conflict", "تعارض"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "l3_not_authorized": ("Level 3 not authorized",
                          "المستوى الثالث غير مصرح"),
    "secret_in_output": ("Output refused", "رُفض المخرج"),
}


def create_jobs_app(service, *, resolve_principal):
    if service is None or not callable(resolve_principal):
        raise ValueError("jobs_bindings_required")

    def app(env, start_response):
        request_id = secrets.token_hex(16)
        lang = env.get("HTTP_ACCEPT_LANGUAGE", "")
        ar = lang.strip().lower().startswith("ar")

        def respond(status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            start_response(f"{status} X", [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                ("X-Request-Id", request_id),
                ("Content-Language", "ar" if ar else "en")])
            return [body]

        def error(status, code):
            return respond(status, {
                "error": {"code": code,
                          "message": _MSG.get(code, _MSG["unavailable"])
                          [ar]},
                "request_id": request_id})

        path = urlsplit(env.get("PATH_INFO", "")).path
        prefix = "/api/v1/jobs/"
        if env.get("REQUEST_METHOD") != "GET" \
                or not path.startswith(prefix):
            return error(404, "not_found")
        job_id = unquote(path[len(prefix):])
        if not job_id or "/" in job_id or "\\" in job_id:
            return error(404, "not_found")
        try:
            principal = resolve_principal(env)
        except Exception:
            principal = None
        if not isinstance(principal, dict):
            return error(401, "unauthenticated")
        try:
            return respond(200, service.status(principal, job_id))
        except JobError as exc:
            return error(exc.status, exc.code)
        except Exception:
            return error(503, "unavailable")

    return app
