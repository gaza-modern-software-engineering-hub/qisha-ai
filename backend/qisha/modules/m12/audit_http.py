"""WSGI API-AU-01/02/04 read-only."""
import json
import re
from urllib.parse import parse_qs

from .audit_read import ReviewError


def create_audit_app(service, *, resolve_principal):
    def respond(sr, status, payload):
        sr(status, [("content-type", "application/json"),
                    ("cache-control", "no-store")])
        return [json.dumps(payload).encode()]

    def app(environ, sr):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        try:
            principal = resolve_principal(environ)
            if not principal:
                raise ReviewError(401, "unauthenticated")
            if method != "GET":
                return respond(sr, "405 Method Not Allowed",
                               {"error": {"code": "method_not_allowed"}})
            if path == "/api/v1/audit-events":
                qs = environ.get("QUERY_STRING", "")
                params = {k: v[0] for k, v in
                          parse_qs(qs, keep_blank_values=True).items()}
                return respond(sr, "200 OK", {"items":
                    service.list_events(
                        principal,
                        resource_type=params.get("resource_type"),
                        resource_ref=params.get("resource_ref"),
                        action=params.get("action"),
                        from_time=params.get("from"),
                        to_time=params.get("to"))})
            if path == "/api/v1/audit/chain-status":
                return respond(sr, "200 OK",
                               service.chain_status(principal))
            m = re.fullmatch(r"/api/v1/audit-events/([^/]+)", path)
            if m:
                return respond(sr, "200 OK",
                               service.get_event(principal, m.group(1)))
            raise ReviewError(404, "not_found")
        except ReviewError as exc:
            return respond(sr, f"{exc.status} Error",
                           {"error": {"code": exc.code}})

    return app
