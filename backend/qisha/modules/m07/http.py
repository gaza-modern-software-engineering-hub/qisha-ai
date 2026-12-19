"""WSGI surface for API-F-01..04 (manual triage, NLP OFF).

Bounded JSON, closed schemas, safe error envelope, CSRF check on the
unsafe route through the injected session guard, and principal
resolution injected by composition (canonical M01/M02 binding).
"""
import json
from urllib.parse import parse_qs

from .triage import TriageError

MAX_BODY = 64 * 1024
_MESSAGES = {
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "field_not_permitted": ("Field not permitted", "حقل غير مسموح"),
    "invalid_request": ("Invalid request", "طلب غير صالح"),
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "audit_unavailable": ("Audit unavailable", "التدقيق غير متاح"),
}


def create_feedback_app(service, *, resolve_principal, check_unsafe):
    def respond(start_response, status, payload, extra=()):
        body = json.dumps(payload).encode()
        start_response(status, [("content-type", "application/json"),
                                ("cache-control", "no-store"),
                                *extra])
        return [body]

    def error(start_response, exc, language):
        en, ar = _MESSAGES.get(exc.code, (exc.code, exc.code))
        return respond(start_response, f"{exc.status} Error", {
            "error": {"code": exc.code,
                      "message": ar if language == "ar" else en}})

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        query = {k: v[0] for k, v in
                 parse_qs(environ.get("QUERY_STRING", "")).items()}
        language = query.get("language", "en")
        headers = {k[5:].lower().replace("_", "-"): v
                   for k, v in environ.items() if k.startswith("HTTP_")}
        principal = resolve_principal(headers)
        if not principal:
            return error(start_response,
                         TriageError(401, "unauthenticated"), language)
        try:
            if method == "GET" and path == "/api/v1/feedback-responses":
                if "cohort_id" not in query:
                    raise TriageError(422, "invalid_request")
                items = service.list_responses(
                    principal, cohort_id=query["cohort_id"],
                    triage_state=query.get("triage_state"))
                return respond(start_response, "200 OK",
                               {"items": items})
            if method == "GET" and \
                    path == "/api/v1/feedback-theme-aggregates":
                if "cohort_id" not in query \
                        or "taxonomy_version" not in query:
                    raise TriageError(422, "invalid_request")
                return respond(start_response, "200 OK",
                               service.aggregates(
                                   principal,
                                   cohort_id=query["cohort_id"],
                                   taxonomy_version=
                                   query["taxonomy_version"]))
            prefix = "/api/v1/feedback-responses/"
            if path.startswith(prefix):
                rest = path[len(prefix):]
                if method == "GET" and "/" not in rest and rest:
                    item = service.get_response(principal, rest)
                    return respond(
                        start_response, "200 OK", item,
                        extra=[("etag", f'"{item["version"]}"')])
                if method == "POST" and rest.endswith("/triage-labels"):
                    if not check_unsafe(headers):
                        raise TriageError(403, "forbidden")
                    try:
                        length = int(environ.get("CONTENT_LENGTH") or 0)
                    except ValueError:
                        raise TriageError(422, "invalid_request")
                    if length < 0 or length > MAX_BODY:
                        raise TriageError(422, "invalid_request")
                    raw = environ["wsgi.input"].read(length)
                    try:
                        body = json.loads(raw or b"{}")
                    except ValueError:
                        raise TriageError(422, "invalid_request")
                    label = service.label(
                        principal, rest[:-len("/triage-labels")], body,
                        idempotency_key=headers.get("idempotency-key"),
                        if_match=headers.get("if-match"))
                    return respond(start_response, "201 Created", label)
            raise TriageError(404, "not_found")
        except TriageError as exc:
            return error(start_response, exc, language)

    return app
