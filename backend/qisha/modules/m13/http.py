"""API-AS-01..07 + API-SV-01..05 HTTP surface (M13)."""
import json
import re
from urllib.parse import unquote, urlparse

from .assessment import AssessmentError
from .survey import SurveyError

_MESSAGES = {
    "unauthenticated": ("Authentication required", "يلزم تسجيل الدخول"),
    "forbidden": ("Forbidden", "غير مسموح"),
    "not_found": ("Not found", "غير موجود"),
    "conflict": ("Conflict", "تعارض"),
    "assessment_locked": ("Assessment locked", "التقييم مقفل"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "precondition_required": ("Precondition required", "يلزم شرط مسبق"),
    "precondition_failed": ("Precondition failed", "فشل الشرط المسبق"),
    "unavailable": ("Unavailable", "غير متاح"),
    "method_not_allowed": ("Method not allowed", "طريقة غير مسموحة"),
}


def create_assessment_app(assessment, survey, *, resolve_principal,
                          check_unsafe):
    def app(environ, start_response):
        path = urlparse(environ.get("PATH_INFO", "")).path
        method = environ.get("REQUEST_METHOD", "GET")
        lang = "ar" if "ar" in environ.get(
            "HTTP_ACCEPT_LANGUAGE", "") else "en"

        def send(status, payload, etag=None):
            body = json.dumps(payload).encode()
            headers = [("Content-Type", "application/json"),
                       ("Content-Length", str(len(body))),
                       ("Cache-Control", "no-store"),
                       ("Content-Language", lang)]
            if etag is not None:
                headers.append(("ETag", f'"{etag}"'))
            start_response(f"{status} X", headers)
            return [body]

        def error(status, code):
            en, ar = _MESSAGES[code]
            return send(status, {"error": {
                "code": code, "message": ar if lang == "ar" else en}})

        def body():
            if check_unsafe(environ, principal) is not True:
                return None
            length = int(environ.get("CONTENT_LENGTH") or 0)
            if length < 0 or length > 65536:
                raise ValueError
            return json.loads(environ["wsgi.input"].read(length) or b"{}")

        def if_match():
            raw = environ.get("HTTP_IF_MATCH")
            if raw is None:
                return None
            return int(raw.strip().strip('"'))

        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict):
            return error(401, "unauthenticated")
        key = environ.get("HTTP_IDEMPOTENCY_KEY", "")
        try:
            m = re.fullmatch(r"/api/v1/assessment-sessions/([^/]+)", path)
            if path == "/api/v1/assessment-sessions" and method == "POST":
                payload = body()
                if payload is None:
                    return error(403, "forbidden")
                r = assessment.create_session(principal, payload, key)
                return send(201, r, r["version"])
            if m and method == "GET":
                r = assessment.get_session(principal, unquote(m.group(1)))
                return send(200, r, r["version"])
            m = re.fullmatch(
                r"/api/v1/assessment-sessions/([^/]+)/lock", path)
            if m and method == "POST":
                if body() is None:
                    return error(403, "forbidden")
                r = assessment.lock_session(
                    principal, unquote(m.group(1)), if_match())
                return send(200, r, r["version"])
            if path == "/api/v1/me/assessments" and method == "GET":
                return send(200, assessment.my_assessments(principal))
            m = re.fullmatch(
                r"/api/v1/me/assessments/([^/]+)/attempts", path)
            if m and method == "POST":
                payload = body()
                if payload is None:
                    return error(403, "forbidden")
                return send(201, assessment.start_attempt(
                    principal, unquote(m.group(1)), payload, key))
            m = re.fullmatch(
                r"/api/v1/me/assessments/([^/]+)/attempts/([^/]+)/submit",
                path)
            if m and method == "POST":
                payload = body()
                if payload is None:
                    return error(403, "forbidden")
                return send(200, assessment.submit_attempt(
                    principal, unquote(m.group(1)), unquote(m.group(2)),
                    payload, if_match(), key))
            if path == "/api/v1/assessor-scores" and method == "POST":
                payload = body()
                if payload is None:
                    return error(403, "forbidden")
                return send(201, assessment.create_assessor_score(
                    principal, payload, key))
            if survey is None and (path.startswith("/api/v1/surveys")
                    or path in {"/api/v1/me/surveys",
                                "/api/v1/me/feedback-responses"}
                    or path.startswith("/api/v1/me/surveys/")):
                return error(503, "unavailable")
            if path == "/api/v1/surveys" and method == "POST":
                payload = body()
                if payload is None:
                    return error(403, "forbidden")
                r = survey.create_survey(principal, payload, key)
                return send(201, r, r["version"])
            m = re.fullmatch(r"/api/v1/surveys/([^/]+)", path)
            if m and method == "GET":
                r = survey.get_survey(principal, unquote(m.group(1)))
                return send(200, r, r["version"])
            if path == "/api/v1/me/surveys" and method == "GET":
                return send(200, survey.my_surveys(principal))
            m = re.fullmatch(r"/api/v1/me/surveys/([^/]+)/responses", path)
            if m and method == "POST":
                payload = body()
                if payload is None:
                    return error(403, "forbidden")
                return send(201, survey.submit_response(
                    principal, unquote(m.group(1)), payload, key))
            if path == "/api/v1/me/feedback-responses" and method == "GET":
                return send(200, survey.my_responses(principal))
            if path.startswith(("/api/v1/assessment", "/api/v1/me/",
                                "/api/v1/surveys", "/api/v1/assessor")):
                return error(405, "method_not_allowed")
            return error(404, "not_found")
        except (AssessmentError, SurveyError) as exc:
            return error(exc.status, exc.code)
        except Exception:
            return error(422, "validation_failed")
    return app
