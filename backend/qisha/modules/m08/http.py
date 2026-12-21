"""Standalone reference HTTP surface for recommendation rules and drafts."""
import json
from urllib.parse import parse_qs

from .recommendations import RecommendationError

MAX_BODY = 64 * 1024
_MESSAGES = {
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "invalid_request": ("Invalid request", "طلب غير صالح"),
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "audit_unavailable": ("Audit unavailable", "التدقيق غير متاح"),
    "wording_not_permitted": ("Wording not permitted",
                              "الصياغة غير مسموحة"),
    "sod_violation": ("Approver must differ from drafter",
                      "يجب أن يختلف المعتمد عن الصائغ"),
    "version_conflict": ("Version conflict", "تعارض الإصدار"),
    "state_conflict": ("State conflict", "تعارض الحالة"),
    "evidence_not_proved": ("Evidence not proved",
                            "الدليل غير مثبت الأمان"),
    "evidence_incomplete": ("Evidence incomplete", "الدليل غير مكتمل"),
    "run_changed": ("Run changed", "تغير التشغيل"),
    "run_not_current": ("Run is not current", "التشغيل غير حالي"),
    "run_unavailable": ("Run unavailable", "التشغيل غير متاح"),
    "idempotency_conflict": ("Idempotency conflict",
                             "تعارض مفتاح عدم التكرار"),
    "idempotency_key_required": ("Idempotency-Key required",
                                 "مفتاح عدم التكرار مطلوب"),
    "if_match_required": ("If-Match required", "If-Match مطلوب"),
}


def create_recommendation_app(service, *, resolve_principal,
                              check_unsafe):
    def respond(start_response, status, payload, extra=()):
        body = json.dumps(payload).encode()
        start_response(status, [("content-type", "application/json"),
                                ("cache-control", "no-store"), *extra])
        return [body]

    def error(start_response, exc, language):
        en, ar = _MESSAGES.get(exc.code, (exc.code, exc.code))
        return respond(start_response, f"{exc.status} Error", {
            "error": {"code": exc.code,
                      "message": ar if language == "ar" else en}})

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        try:
            query = parse_qs(environ.get("QUERY_STRING", ""),
                             keep_blank_values=True, max_num_fields=8)
        except ValueError:
            return error(start_response,
                         RecommendationError(422, "invalid_request"),
                         "en")
        language = query.get("language", ["en"])[0]
        headers = {k[5:].lower().replace("_", "-"): v
                   for k, v in environ.items() if k.startswith("HTTP_")}
        try:
            principal = resolve_principal(headers)
        except Exception:
            return error(start_response,
                         RecommendationError(503, "run_unavailable"),
                         language)
        if not principal:
            return error(start_response,
                         RecommendationError(401, "unauthenticated"),
                         language)

        def body():
            if check_unsafe(headers) is not True:
                raise RecommendationError(403, "forbidden")
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                raise RecommendationError(422, "invalid_request")
            if length < 0 or length > MAX_BODY:
                raise RecommendationError(422, "invalid_request")
            raw = environ["wsgi.input"].read(length)
            if len(raw) != length:
                raise RecommendationError(422, "invalid_request")
            try:
                parsed = json.loads(raw or b"{}")
            except ValueError:
                raise RecommendationError(422, "invalid_request")
            if not isinstance(parsed, dict):
                raise RecommendationError(422, "invalid_request")
            return parsed

        try:
            allowed_query = {"language"}
            if method == "GET" and path == "/api/v1/recommendations":
                allowed_query.update(("cohort_id", "state", "assigned_to"))
            if query.keys() - allowed_query or any(
                    len(values) != 1 or not values[0]
                    for values in query.values()):
                raise RecommendationError(422, "invalid_request")
            query = {key: values[0] for key, values in query.items()}
            if method == "POST" and path == \
                    "/api/v1/definitions/recommendation-rules":
                rule = service.create_rule(
                    principal, body(),
                    idempotency_key=headers.get("idempotency-key"))
                return respond(start_response, "201 Created", rule)
            prefix = "/api/v1/definitions/recommendation-rules/"
            if method == "POST" and path.startswith(prefix) \
                    and path.endswith("/approve"):
                decision = body()
                if set(decision) != {"reason"}:
                    raise RecommendationError(422, "invalid_request")
                rule = service.approve_rule(
                    principal, path[len(prefix):-len("/approve")],
                    reason=decision["reason"],
                    if_match=headers.get("if-match"))
                return respond(start_response, "200 OK", rule)
            if method == "POST" and \
                    path == "/api/v1/recommendation-generations":
                out = service.generate(
                    principal, body(),
                    idempotency_key=headers.get("idempotency-key"))
                return respond(start_response, "202 Accepted", out)
            if method == "GET" and path == "/api/v1/recommendations":
                items = service.list_recommendations(
                    principal, cohort_id=query.get("cohort_id"),
                    state=query.get("state"), assigned_to=query.get("assigned_to"))
                return respond(start_response, "200 OK",
                               {"items": items})
            prefix = "/api/v1/recommendations/"
            if path.startswith(prefix):
                rest = path[len(prefix):]
                if method == "GET" and "/" not in rest and rest:
                    item = service.get(principal, rest)
                    return respond(
                        start_response, "200 OK", item,
                        extra=[("etag",
                                f'"{item["draft_sha256"]}"')])
                recommendation_id, separator, operation = rest.partition("/")
                if method == "POST" and recommendation_id and separator \
                        and operation == "feedback-evidence":
                    item = service.link_feedback(
                        principal, recommendation_id, body(),
                        if_match=headers.get("if-match"),
                        idempotency_key=headers.get("idempotency-key"))
                    return respond(start_response, "200 OK", item,
                                   extra=[("etag", f'"{item["version"]}"')])
            raise RecommendationError(404, "not_found")
        except RecommendationError as exc:
            return error(start_response, exc, language)

    return app
