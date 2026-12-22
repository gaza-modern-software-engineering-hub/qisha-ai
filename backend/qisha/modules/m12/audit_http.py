"""Inactive WSGI audit boundary, with no authority or persistence callbacks."""
import json


def create_audit_app(service, *, resolve_principal):
    def app(environ, start_response):
        start_response("403 Forbidden", [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Cache-Control", "no-store"),
        ])
        return [json.dumps({"error": {
            "code": "forbidden",
            "message": {"en": "Access denied", "ar": "الوصول مرفوض"},
        }}, ensure_ascii=False).encode("utf-8")]
    return app
