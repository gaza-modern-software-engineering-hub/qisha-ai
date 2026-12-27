"""API-RP-01/02/03 on the current session. Exports (API-RP-04/05) are in export_http."""
import json
import re
from urllib.parse import parse_qs
from uuid import UUID

from qisha.modules.m02.ports import postgres_request_context
from .report_postgres import ReportService
from .results_http import _Refused, problem_app

_ROOT = "/api/v1/reports"
_PATH = re.compile(re.escape(_ROOT) + r"(?:/([^/]+))?\Z")
_SCOPE = {"program_id", "cohort_id", "group_id"}
_MAX_BODY = 16 * 1024
_REFUSALS = {"unauthenticated": 401, "forbidden": 403, "csrf_rejected": 403,
             "not_found": 404, "idempotency_key_reused": 409}


def _invalid():
    return _Refused(422, "validation_failed")


def _uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise _invalid() from None


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate_field")
    return value


def _body(environ):
    if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
        raise _Refused(415, "unsupported_media_type")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        if length > _MAX_BODY:
            raise _Refused(413, "payload_too_large")
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        if not raw or len(raw) != length:
            raise ValueError
        return json.loads(raw, object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise _Refused(400, "malformed_request") from None


def _requested_scope(body):
    """The exact scope a refused body names, if it names one."""
    try:
        scope = body["scope"]
        return {key: str(UUID(scope[key])) for key in _SCOPE}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _create_request(body):
    """The caller chooses a report and a scope, never a number, a proof or a run.

    Refused until their evidence can be proved: scopes or breakdowns that join several groups.
    """
    loop = type(body) is dict and body.get("report_type") == "decision_loop"
    if (type(body) is not dict or set(body) - ({"recommendation_id"} if loop else set()) != {"report_type", "scope"}
            or not loop and body["report_type"] != "cohort_summary"
            or type(body["scope"]) is not dict or set(body["scope"]) != _SCOPE):
        raise _invalid()
    return {**body, "scope": {key: _uuid(value) for key, value in body["scope"].items()},
            **({"recommendation_id": _uuid(body["recommendation_id"])} if "recommendation_id" in body else {})}


def _page(environ):
    query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    if not set(query) <= {"limit", "cursor"} or any(len(value) != 1 for value in query.values()):
        raise _invalid()
    try:
        limit = int(query.get("limit", ["50"])[0])
    except ValueError:
        raise _invalid() from None
    if not 1 <= limit <= 200:
        raise _invalid()
    return limit, _uuid(query["cursor"][0]) if "cursor" in query else None


def create_reports_app(*, open_application, session_policy, authorize_traces=None):
    service = ReportService(open_application=open_application, authorize_traces=authorize_traces)

    def authorize(proof, csrf, scope=None):
        refusal = service.authorize(proof, csrf, scope)
        if refusal:
            raise _Refused(_REFUSALS[refusal], refusal)

    def dispatch(environ):
        match = _PATH.match(environ.get("PATH_INFO", ""))
        if not match:
            raise _Refused(404, "not_found")
        report_id, method = match.group(1), environ.get("REQUEST_METHOD")
        if method not in (("GET",) if report_id else ("GET", "POST")):
            raise _Refused(405, "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, csrf, _ = postgres_request_context(headers, session_policy)
        if normalized is None or not proof:
            raise _Refused(401, "unauthenticated")
        if method == "POST":
            # Session, CSRF and role come before the body; the scope comes before its schema.
            authorize(proof, csrf)
            body = _body(environ)
            try:
                request = _create_request(body)
                key = _uuid(normalized.get("idempotency-key"))
            except _Refused:
                scope = _requested_scope(body)
                if scope is not None:
                    authorize(proof, csrf, scope)
                raise
            outcome = service.generate(proof, csrf, key, request)
        elif report_id is None:
            limit, cursor = _page(environ)
            outcome = service.list(proof, limit=limit, after=cursor)
        elif environ.get("QUERY_STRING"):
            raise _invalid()
        else:
            outcome = service.read(proof, report_id)
        # The transaction has committed, including any denial audit.
        if outcome.refusal:
            raise _Refused(_REFUSALS[outcome.refusal], outcome.refusal)
        return (201 if method == "POST" else 200, outcome.payload,
                (("Idempotent-Replayed", "true"),) if outcome.replayed else ())

    return problem_app(dispatch, "reports_request_failed")
