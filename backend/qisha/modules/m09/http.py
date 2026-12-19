"""WSGI surface for API-C-05..C-09."""
import json

from .review import ReviewError

MAX_BODY = 64 * 1024
_MESSAGES = {
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "invalid_request": ("Invalid request", "طلب غير صالح"),
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "audit_unavailable": ("Audit unavailable", "التدقيق غير متاح"),
    "coi_violation": ("Reviewer is a party to this draft",
                      "المراجع طرف في هذه المسودة"),
    "state_conflict": ("State conflict", "تعارض الحالة"),
    "version_conflict": ("Version conflict", "تعارض الإصدار"),
    "if_match_required": ("If-Match required", "If-Match مطلوب"),
    "idempotency_key_required": ("Idempotency-Key required",
                                 "مفتاح عدم التكرار مطلوب"),
    "idempotency_conflict": ("Idempotency conflict",
                             "تعارض مفتاح عدم التكرار"),
}


def create_review_app(service, *, resolve_principal, check_unsafe):
    def respond(start_response, status, payload):
        body = json.dumps(payload).encode()
        start_response(status, [("content-type", "application/json"),
                                ("cache-control", "no-store")])
        return [body]

    def error(start_response, exc, language):
        en, ar = _MESSAGES.get(exc.code, (exc.code, exc.code))
        return respond(start_response, f"{exc.status} Error", {
            "error": {"code": exc.code,
                      "message": ar if language == "ar" else en}})

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        language = "ar" if "language=ar" in environ.get(
            "QUERY_STRING", "") else "en"
        headers = {k[5:].lower().replace("_", "-"): v
                   for k, v in environ.items() if k.startswith("HTTP_")}
        try:
            principal = resolve_principal(headers)
        except Exception:
            return error(start_response,
                         ReviewError(503, "audit_unavailable"),
                         language)
        if not principal:
            return error(start_response,
                         ReviewError(401, "unauthenticated"), language)

        def body():
            if not check_unsafe(headers):
                raise ReviewError(403, "forbidden")
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                raise ReviewError(422, "invalid_request")
            if length < 0 or length > MAX_BODY:
                raise ReviewError(422, "invalid_request")
            raw = environ["wsgi.input"].read(length)
            try:
                parsed = json.loads(raw or b"{}")
            except ValueError:
                raise ReviewError(422, "invalid_request")
            if not isinstance(parsed, dict):
                raise ReviewError(422, "invalid_request")
            return parsed

        try:
            prefix = "/api/v1/recommendations/"
            if method == "POST" and path.startswith(prefix):
                rest = path[len(prefix):]
                if rest.endswith("/reviewer-assignment"):
                    out = service.assign(
                        principal,
                        rest[:-len("/reviewer-assignment")], body(),
                        if_match=headers.get("if-match"))
                    status = "202 Accepted" if out["state"] == \
                        "pending_reviewer" else "200 OK"
                    return respond(start_response, status, out)
                if rest.endswith("/reviews"):
                    out = service.decide(
                        principal, rest[:-len("/reviews")], body(),
                        if_match=headers.get("if-match"))
                    return respond(start_response, "201 Created", out)
                if rest.endswith("/escalations"):
                    out = service.escalate(
                        principal, rest[:-len("/escalations")], body(),
                        idempotency_key=headers.get(
                            "idempotency-key"))
                    return respond(start_response, "201 Created", out)
            if method == "GET" and path == "/api/v1/escalations":
                return respond(start_response, "200 OK",
                               {"items": service.list_escalations(
                                   principal)})
            prefix = "/api/v1/escalations/"
            if method == "POST" and path.startswith(prefix) \
                    and path.endswith("/assign"):
                out = service.assign_escalation(
                    principal, path[len(prefix):-len("/assign")],
                    body(), if_match=headers.get("if-match"))
                return respond(start_response, "200 OK", out)
            raise ReviewError(404, "not_found")
        except ReviewError as exc:
            return error(start_response, exc, language)

    return app
