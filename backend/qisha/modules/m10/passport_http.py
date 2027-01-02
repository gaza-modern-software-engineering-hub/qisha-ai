"""API-PP-01: a trainee reads their own program Passport.

The database authorizes the session, resolves the bound trainee and derives the
seven dimensions from committed runs. The request carries no identifier. There
is no staff view, competency decision, download or share operation here.
"""
import json
import logging
import secrets

from psycopg.rows import tuple_row

from qisha.modules.m02.ports import postgres_request_context

_log = logging.getLogger(__name__)
_PATH = "/api/v1/me/passport"
_DIMENSIONS = ["attendance", "completion", "learning_improvement", "threshold_attainment",
               "evidence_sufficiency", "reviewed_practical_competency", "institutional_certification"]
_NOTICE = {
    "ar": "هذا السجل ليس شهادة؛ الشهادات تصدرها المؤسسة.",
    "en": "This record is not a certificate; certificates are issued by your institution.",
}
_PROBLEMS = {
    "unknown_parameter": ("400 Bad Request", "Unknown parameter", "معامل غير معروف"),
    "unauthenticated": ("401 Unauthorized", "Authentication required", "المصادقة مطلوبة"),
    "forbidden": ("403 Forbidden", "Access denied", "الوصول مرفوض"),
    "not_found": ("404 Not Found", "Not found", "غير موجود"),
    "method_not_allowed": ("405 Method Not Allowed", "Method not allowed", "الطريقة غير مسموحة"),
    "unavailable": ("503 Service Unavailable", "Service unavailable", "الخدمة غير متاحة"),
}


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def create_passport_app(*, open_application, session_policy):
    if not callable(open_application):
        raise ValueError("application_transaction_required")

    def dispatch(environ, request_id):
        if environ.get("PATH_INFO") != _PATH:
            raise _Refused("not_found")
        if environ.get("REQUEST_METHOD") != "GET":
            raise _Refused("method_not_allowed")
        headers, proof, _, policy_version = postgres_request_context(
            {key[5:].replace("_", "-").lower(): value
             for key, value in environ.items() if key.startswith("HTTP_")}, session_policy)
        if headers is None or not proof:
            raise _Refused("unauthenticated")
        if environ.get("QUERY_STRING"):
            raise _Refused("unknown_parameter")
        # The transaction commits before a refusal is raised, so its audit event persists.
        with open_application(proof) as sql, sql.cursor(row_factory=tuple_row) as cursor:
            record, synthetic = cursor.execute(
                "SELECT app.m10_own_passport(%s), app.m10_synthetic_label()", (proof,)).fetchone()
        if "code" in record:
            raise _Refused(record["code"])
        if any([item["dimension"] for item in skill["dimensions"]] != _DIMENSIONS
               for skill in record["skills"]):
            raise ValueError("incomplete_passport")
        return {
            "trainee_pseudo_id": record["trainee_pseudo_id"], "program": record["program"],
            "not_a_certificate_notice": _NOTICE, "skills": record["skills"],
            "projection": "P-OWN", "download_available": False,
            "meta": {"privacy_level": "L2", "synthetic": synthetic, "request_id": request_id,
                     "policy_version": policy_version}}

    def app(environ, start_response):
        request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
        language = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
        arabic = language.strip().lower().split("-", 1)[0] == "ar"
        extra = []
        try:
            payload = dispatch(environ, request_id)
            status, content_type = "200 OK", "application/json"
        except Exception as error:
            if isinstance(error, _Refused):
                code = error.code
            else:
                _log.error("passport_request_failed type=%s", type(error).__name__)
                code = "unavailable"
            status, *titles = _PROBLEMS[code]
            content_type = "application/problem+json"
            payload = {"type": "urn:qisha:problem:" + code, "title": titles[arabic],
                       "status": int(status[:3]), "code": code, "request_id": request_id}
            if code == "method_not_allowed":
                extra = [("Allow", "GET")]
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        start_response(status, [
            ("Content-Type", content_type + "; charset=utf-8"), ("Cache-Control", "no-store"),
            ("Content-Language", "ar" if arabic else "en"), ("Vary", "Accept-Language"),
            ("Content-Length", str(len(data))), ("X-Request-Id", request_id), *extra])
        return [data]

    return app
