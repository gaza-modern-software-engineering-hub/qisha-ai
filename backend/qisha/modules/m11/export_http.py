"""API-RP-04/05 on the current session: a CSV of one stored report, and the export history."""
import re

from qisha.modules.m02.ports import postgres_request_context
from .export_postgres import ExportService, report_identifier
from .report_http import _body, _invalid, _page, _uuid
from .results_http import _Refused, problem_app

_EXPORT = re.compile(r"/api/v1/reports/([^/]+)/exports\Z")
_HISTORY = "/api/v1/export-requests"
# The file name is fixed: it says nothing about the report.
_FILE = (("Content-Disposition", 'attachment; filename="qisha_aggregate_SYNTHETIC.csv"'),
         ("X-Content-Type-Options", "nosniff"))
# Audited reason: the sanitized answer of W04-03 section 4.3.
_REFUSALS = {"unauthenticated": (401, "unauthenticated"), "csrf_rejected": (403, "csrf_rejected"),
             "forbidden": (403, "forbidden"), "export_grant_required": (403, "forbidden"),
             "step_up_required": (403, "reauth_required"), "not_found": (404, "not_found"),
             "report_withheld": (409, "state_conflict"), "unavailable": (503, "unavailable")}


def _deny(refusal):
    # The transaction has committed, including the denial audit.
    if refusal:
        raise _Refused(*_REFUSALS[refusal])


def create_exports_app(*, open_application, session_policy, retry_after=None):
    """A trusted optional limiter returns a positive Retry-After delay or None.

    No limit applies without one: W04-03 section 4.9 has no approved values.
    """
    service = ExportService(open_application=open_application)

    def limit_rate(environ, proof, route, action, policy_version, report_id=None):
        seconds = None if retry_after is None else retry_after(environ, route, None)
        if seconds is None:
            return
        if type(seconds) is not int or seconds < 1:
            raise ValueError("invalid delay from rate limiter")
        refusal = service.limited(proof, action, policy_version, report_id)
        if refusal != "rate_limited":
            _deny(refusal)
        raise _Refused(429, "rate_limited", (("Retry-After", str(seconds)),))

    def dispatch(environ):
        path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD")
        match = _EXPORT.match(path)
        if not match and path != _HISTORY:
            raise _Refused(404, "not_found")
        if method != ("POST" if match else "GET"):
            raise _Refused(405, "method_not_allowed")
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, csrf, policy_version = postgres_request_context(headers, session_policy)
        if normalized is None or not proof:
            raise _Refused(401, "unauthenticated")
        limit_rate(environ, proof, (method, "/api/v1/reports/{id}/exports" if match else _HISTORY),
                   "X" if match else "R", policy_version, report_identifier(match.group(1)) if match else None)
        if not match:
            limit, cursor = _page(environ)
            refusal, listed = service.list(proof, limit=limit, after=cursor)
            _deny(refusal)
            return 200, {**listed, "meta": {"privacy_level": "L2", "synthetic": True,
                                            "request_id": environ["qisha.request_id"]}}, ()
        report_id = report_identifier(match.group(1))
        _deny(service.authorize(proof, csrf, report_id))
        if environ.get("QUERY_STRING"):
            raise _invalid()
        body = _body(environ)
        if type(body) is not dict or set(body) != {"format", "grant_id"} or body["format"] != "csv":
            raise _invalid()
        outcome = service.export(proof, csrf, report_id, _uuid(body["grant_id"]))
        _deny(outcome.refusal)
        return 200, outcome.content, _FILE

    return problem_app(dispatch, "exports_request_failed")
