"""HTTP transport of the decision loop. A refusal never describes a resource."""

import re
from urllib.parse import parse_qsl

from .decisions_postgres import DecisionLoopApplication, generation_job
from .followup_http import Refused, problem_status, read_body, request_credentials, respond

_ID = r"([^/]+)"
# Path: method, operation, audited resource and action, success status.
_ROUTES = tuple((re.compile("/api/v1/" + path), *route) for path, *route in (
    ("recommendation-generations", "POST", "API-C-01", "R16", "C", "202 Accepted"),
    ("recommendations", "GET", "API-C-02", "R16", "R", "200 OK"),
    (f"recommendations/{_ID}", "GET", "API-C-03", "R16", "R", "200 OK"),
    (f"recommendations/{_ID}/feedback-evidence", "POST", "API-C-04", "R16", "C", "200 OK"),
    (f"recommendations/{_ID}/reviewer-assignment", "POST", "API-C-05", "R16", "U", "200 OK"),
    (f"recommendations/{_ID}/reviews", "POST", "API-C-06", "R17", "A", "201 Created"),
    (f"recommendations/{_ID}/escalations", "POST", "API-C-07", "R16", "C", "201 Created"),
    (f"recommendations/{_ID}/loop-events", "POST", "API-C-10", "R17", "A", "201 Created"),
    (f"reviews/{_ID}/corrective-actions", "POST", "API-C-11", "R18", "C", "201 Created"),
    ("corrective-actions", "GET", "API-C-12", "R18", "R", "200 OK"),
    (f"corrective-actions/{_ID}", "GET", "API-C-13", "R18", "R", "200 OK"),
))


# The closed query of each list, besides cursor, limit and state.
_LISTS = {"API-C-02": {"assigned_to", "cohort_id"}, "API-C-12": {"overdue", "owner"}}


def _filters(operation, query):
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=bool(query), max_num_fields=8)
    except ValueError:
        raise Refused("malformed_request") from None
    values = dict(pairs)
    if values.keys() - {"cursor", "limit", "state"} - _LISTS[operation]:
        raise Refused("unknown_parameter")
    limit = values.get("limit", "50")
    if (len(values) != len(pairs) or re.fullmatch(r"[1-9][0-9]{0,2}", limit) is None or int(limit) > 200
            or values.get("overdue", "true") not in ("true", "false") or values.get("owner", "me") != "me"
            or values.get("assigned_to", "me") != "me"):
        raise Refused("malformed_request")
    page = dict(cursor=values.get("cursor"), limit=int(limit), state=values.get("state"))
    if operation == "API-C-02":
        return page | dict(assigned="assigned_to" in values, cohort=values.get("cohort_id"))
    return page | dict(own="owner" in values, overdue={"true": True, "false": False}.get(values.get("overdue")))


def create_decisions_app(*, open_application, session_policy, authorize, generate, link_feedback):
    store = DecisionLoopApplication(
        open_application, authorize=authorize, generate=generate, link_feedback=link_feedback)

    def dispatch(environ):
        for pattern, method, operation, resource, action, success in _ROUTES:
            match = pattern.fullmatch(environ.get("PATH_INFO", ""))
            if match:
                break
        else:
            raise Refused("not_found")
        wrong_method = environ.get("REQUEST_METHOD") != method
        headers, credentials = request_credentials(environ, session_policy, wrong_method)
        try:
            if wrong_method:
                raise Refused("method_not_allowed")
            if operation in _LISTS:
                filters = _filters(operation, environ.get("QUERY_STRING", ""))
            elif environ.get("QUERY_STRING"):
                raise Refused("unknown_parameter")
            body = read_body(environ) if method == "POST" else None
        except Refused as refusal:
            store.refuse(credentials, resource, action, problem_status(refusal.code), refusal.code)
        if operation in _LISTS:
            read = store.list_actions if operation == "API-C-12" else store.list_recommendations
            return success, read(credentials, **filters), []
        identifier = match.group(1) if match.groups() else None
        if operation == "API-C-03":
            view, tag = store.read_recommendation(credentials, identifier)
            return success, view, [("ETag", tag)]
        if operation == "API-C-13":
            view = store.read_action(credentials, identifier)
            return success, view, [("ETag", f'"{view["version"]}"')] if "version" in view else []
        answer = store.write(credentials, operation, resource, action, identifier, body, headers)
        extra = [("ETag", answer["etag"])] if "etag" in answer else []
        return success, answer["body"], extra + ([("Idempotent-Replayed", "true")] if answer.get("replayed") else [])

    return lambda environ, start_response: respond(environ, start_response, dispatch)


def create_generation_jobs_app(*, open_application, session_policy, authorize):
    """API-M-10 for the caller's own generation jobs, with the loop's audit and problems.

    The application returns None, and has answered nothing, for any other job, unless final
    says that no other application can know it.
    """
    if not callable(open_application) or not callable(authorize):
        raise ValueError("Generation jobs require transaction and authority bindings")

    def serve(environ, start_response, *, final):
        found, sent = [], []

        def dispatch(environ):
            _, credentials = request_credentials(environ, session_policy, False)
            found.append(generation_job(
                open_application, credentials, environ["PATH_INFO"].removeprefix("/api/v1/jobs/"),
                authorize=authorize, parameters=bool(environ.get("QUERY_STRING")), final=final))
            return "200 OK", found[0], []

        body = respond(environ, lambda *head: sent.append(head), dispatch)
        if found == [None]:
            return None
        start_response(*sent[0])
        return body

    return serve
