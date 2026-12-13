"""Local L2 HTTP binding for W04-03 P-01, P-03, P-06 and P-08."""

from collections.abc import Mapping
from hashlib import sha256
from hmac import compare_digest, digest
from json import dumps
from re import compile as compile_pattern
from secrets import token_bytes
from urllib.parse import parse_qsl
from uuid import UUID, uuid4


_PROGRAMS = "/api/v1/programs"
_PROGRAM_ROUTE = compile_pattern(r"/api/v1/programs/([^/]+)(/cohorts)?")
_COHORT_ROUTE = compile_pattern(r"/api/v1/cohorts/([^/]+)")
_SESSION_COOKIE = "__Host-qisha_session"
_SESSION_TOKEN = compile_pattern(r"[A-Za-z0-9_-]{1,512}")
_HEADER_NAME = compile_pattern(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_LIMIT = compile_pattern(r"[0-9]{1,3}")
_CURSOR = compile_pattern(r"([0-9a-f]{32})\.([0-9a-f]{64})")
_INVALID_ESCAPE = compile_pattern(r"%(?![0-9a-fA-F]{2})")
_PROGRAM_FIELDS = (
    "id", "program_code", "program_version", "title_ar", "title_en",
    "purpose", "type", "status", "version",
)
_COHORT_FIELDS = (
    "id", "program_id", "cohort_code", "period_start", "period_end",
    "declared_versions", "version",
)
_PROBLEMS = {
    "malformed_request": (400, "Invalid request", "طلب غير صالح"),
    "unknown_parameter": (400, "Unknown parameter", "معامل غير معروف"),
    "unauthenticated": (401, "Authentication required", "المصادقة مطلوبة"),
    "not_found": (404, "Not found", "غير موجود"),
    "method_not_allowed": (405, "Method not allowed", "الطريقة غير مسموحة"),
}


def _headers(values):
    if not isinstance(values, Mapping):
        return None
    headers = {}
    for name, value in values.items():
        if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name):
            return None
        name = name.lower()
        if (name in headers or not isinstance(value, str)
                or any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in value)):
            return None
        headers[name] = value
    return headers


def _session_token(cookie):
    candidates = []
    for part in cookie.split(";"):
        name, separator, value = part.strip().partition("=")
        if name.strip() == _SESSION_COOKIE:
            candidates.append(value if separator else "")
    if len(candidates) != 1:
        return None
    value = candidates[0]
    return value if _SESSION_TOKEN.fullmatch(value) else None


def _problem(code, headers, request_id):
    status, english, arabic = _PROBLEMS[code]
    language = headers.get("accept-language", "ar").lower()
    response = {"Content-Type": "application/problem+json", "Cache-Control": "no-store"}
    if status == 405:
        response["Allow"] = "GET"
    return status, response, {
        "type": f"urn:qisha:problem:{code}",
        "title": english if language.startswith("en") else arabic,
        "status": status, "code": code, "request_id": request_id,
    }


def _uuid(value):
    try:
        return str(UUID(value))
    except ValueError:
        return None


def _parse_query(raw_query, allowed):
    if _INVALID_ESCAPE.search(raw_query):
        raise ValueError
    pairs = parse_qsl(raw_query, keep_blank_values=True, strict_parsing=True,
                      errors="strict", max_num_fields=32)
    params = dict(pairs)
    if params.keys() - allowed:
        raise KeyError
    if len(params) != len(pairs):
        raise ValueError
    limit = params.get("limit", "50")
    if not _LIMIT.fullmatch(limit) or not 1 <= int(limit) <= 200:
        raise ValueError
    status = params.get("status")
    if status is not None and len(status) > 64:
        raise ValueError
    return int(limit), status, params.get("cursor")


def _json(body, *, etag=None):
    headers = {"Content-Type": "application/json", "Cache-Control": "no-store"}
    if etag is not None:
        headers["ETag"] = etag
    return 200, headers, body


def _project(row, fields):
    # Project the closed OpenAPI schema from server-owned synthetic rows.
    result = {field: row[field] for field in fields if field in row}
    if "declared_versions" in result:
        result["declared_versions"] = list(result["declared_versions"])
    return result


def _cursor_signature(key, binding, last_id):
    message = dumps((*binding, last_id), separators=(",", ":")).encode("utf-8")
    return digest(key, message, "sha256").hex()


def _read_cursor(key, binding, cursor):
    match = _CURSOR.fullmatch(cursor)
    if match is None or not compare_digest(match[2], _cursor_signature(key, binding, match[1])):
        raise ValueError
    return str(UUID(hex=match[1]))


def _page(rows, *, limit, after, key, binding, fields, meta):
    ordered = sorted((row for row in rows if row["id"] > after), key=lambda row: row["id"])
    window = ordered[:limit + 1]
    has_more = len(window) > limit
    next_cursor = None
    if has_more:
        last_id = UUID(window[limit - 1]["id"]).hex
        next_cursor = f"{last_id}.{_cursor_signature(key, binding, last_id)}"
    return _json({
        "data": [_project(row, fields) for row in window[:limit]],
        "page": {"has_more": has_more, "next_cursor": next_cursor},
        "meta": meta,
    })


def create_program_read_handler(*, resolve_session, programs, cohorts):
    """Bind the local GET routes to a trusted resolver and L2 synthetic tables.

    resolve_session receives only the opaque session cookie. It returns None
    for an invalid session or a server-owned context carrying tenant_id,
    program_ids and cohort_ids. The scoped ID collections must reflect current
    read authority. Both table mappings use (tenant_id, resource_id) keys.
    """
    cursor_key = token_bytes(32)

    def handle(method, path, headers, body=None):
        request_id = str(uuid4())
        headers = _headers(headers)
        if headers is None or not isinstance(path, str) or body is not None:
            return _problem("malformed_request", headers or {}, request_id)

        route, _, raw_query = path.partition("?")
        program_route = _PROGRAM_ROUTE.fullmatch(route)
        cohort_route = _COHORT_ROUTE.fullmatch(route)
        if route != _PROGRAMS and program_route is None and cohort_route is None:
            return _problem("not_found", headers, request_id)
        if method != "GET":
            return _problem("method_not_allowed", headers, request_id)

        list_programs = route == _PROGRAMS
        list_cohorts = bool(program_route and program_route[2])
        allowed = set()
        if list_programs or list_cohorts:
            allowed.update(("limit", "cursor"))
        if list_programs:
            allowed.add("status")
        try:
            limit, status, cursor = _parse_query(raw_query, allowed)
        except ValueError:
            return _problem("malformed_request", headers, request_id)
        except KeyError:
            return _problem("unknown_parameter", headers, request_id)

        token = _session_token(headers.get("cookie", ""))
        session = resolve_session(token) if token else None
        if session is None:
            return _problem("unauthenticated", headers, request_id)

        tenant_id = session.tenant_id
        meta = {"privacy_level": "L2", "synthetic": True, "request_id": request_id}
        route_match = program_route or cohort_route
        resource_id = _uuid(route_match[1]) if route_match else None
        # A continuation is valid only for the same session, route and filter.
        binding = (tenant_id, token, route, status)
        try:
            after = _read_cursor(cursor_key, binding, cursor) if cursor is not None else ""
        except ValueError:
            return _problem("malformed_request", headers, request_id)

        if list_programs:
            rows = (programs.get((tenant_id, item)) for item in session.program_ids)
            visible = (row for row in rows if row is not None
                       and (status is None or row.get("status") == status))
            return _page(visible, limit=limit, after=after, key=cursor_key,
                         binding=binding, fields=_PROGRAM_FIELDS, meta=meta)

        if program_route:
            row = programs.get((tenant_id, resource_id)) if resource_id in session.program_ids else None
            fields = _PROGRAM_FIELDS
        else:
            row = cohorts.get((tenant_id, resource_id)) if resource_id in session.cohort_ids else None
            if row is not None and row["program_id"] not in session.program_ids:
                row = None
            fields = _COHORT_FIELDS

        if row is None:
            return _problem("not_found", headers, request_id)

        if list_cohorts:
            rows = (cohorts.get((tenant_id, item)) for item in session.cohort_ids)
            visible = (cohort for cohort in rows if cohort is not None and cohort["program_id"] == resource_id)
            return _page(visible, limit=limit, after=after, key=cursor_key,
                         binding=binding, fields=_COHORT_FIELDS, meta=meta)

        projection = _project(row, fields)
        # Include the public version and representation, without request metadata.
        identity = dumps((tenant_id, projection), sort_keys=True, separators=(",", ":"))
        etag = sha256(identity.encode("utf-8")).hexdigest()
        return _json({**projection, "meta": meta}, etag=f'"{etag}"')

    return handle
