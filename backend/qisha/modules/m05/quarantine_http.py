"""API-I-12/I-13 HTTP surface for quarantine resolution."""
import json
import re

from .quarantine import QuarantineError

MESSAGES = {
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "invalid_request": ("Invalid request", "طلب غير صالح"),
    "state_conflict": ("State conflict", "تعارض حالة"),
    "escalation_required": ("Escalation required", "يلزم التصعيد"),
    "version_conflict": ("Version conflict", "تعارض إصدار"),
    "if_match_required": ("If-Match required", "يلزم If-Match"),
    "audit_unavailable": ("Audit unavailable", "التدقيق غير متاح"),
}


def create_quarantine_app(service, *, resolve_principal,
                          check_unsafe=None):
    def app(environ, start_response):
        def send(status, payload):
            body = json.dumps(payload).encode()
            start_response(status, [
                ("Content-Type", "application/json"),
                ("Cache-Control", "no-store"),
                ("Content-Length", str(len(body)))])
            return [body]
        match = re.fullmatch(
            r"/api/v1/quarantine-cases/([A-Za-z0-9-]+)/"
            r"(resolve|escalate)", environ.get("PATH_INFO", ""))
        if not match or environ.get("REQUEST_METHOD") != "POST":
            return send("404 Not Found", {"error": {
                "code": "not_found", "message_en": "Not found",
                "message_ar": "غير موجود"}})
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not principal:
            return send("401 Unauthorized", {"error": {
                "code": "unauthenticated",
                "message_en": "Unauthenticated",
                "message_ar": "غير مصادق"}})
        if not check_unsafe or not check_unsafe(environ, principal):
            return send("403 Forbidden", {"error": {
                "code": "forbidden", "message_en": "Forbidden",
                "message_ar": "ممنوع"}})
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
            if length < 0 or length > 65536:
                raise ValueError
            body = json.loads(
                environ["wsgi.input"].read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except Exception:
            return send("422 Unprocessable Entity", {"error": {
                "code": "invalid_request",
                "message_en": "Invalid request",
                "message_ar": "طلب غير صالح"}})
        try:
            result = getattr(service, match.group(2))(
                principal, match.group(1), body,
                if_match=environ.get("HTTP_IF_MATCH"))
        except QuarantineError as error:
            en, ar = MESSAGES.get(error.code, MESSAGES["forbidden"])
            return send(f"{error.status} Error", {"error": {
                "code": error.code, "message_en": en,
                "message_ar": ar}})
        return send("200 OK", result)
    return app
