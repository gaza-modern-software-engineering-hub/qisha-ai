"""Synthetic L2 WSGI fixture for API-F-01..04."""

import hashlib
import hmac
import json
import secrets
import uuid
from http import HTTPStatus
from urllib.parse import parse_qs

from .triage import TriageError

MAX_BODY = 64 * 1024
_COLLECTION = "/api/v1/feedback-responses"
_AGGREGATES = "/api/v1/feedback-theme-aggregates"
_TITLES = {
    400: ("Bad request", "طلب غير صالح"),
    401: ("Unauthenticated", "غير مصادق"),
    403: ("Forbidden", "ممنوع"),
    404: ("Not found", "غير موجود"),
    409: ("Conflict", "تعارض"),
    412: ("Precondition failed", "فشل الشرط المسبق"),
    413: ("Request too large", "الطلب أكبر من الحد المسموح"),
    422: ("Invalid request", "طلب غير صالح"),
    428: ("Precondition required", "الشرط المسبق مطلوب"),
    503: ("Unavailable", "الخدمة غير متاحة"),
}


def _closed_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON object member")
    return result


def create_feedback_app(service, *, resolve_principal, check_unsafe):
    cursor_key = secrets.token_bytes(32)

    def cursor_for(binding, response_id):
        value = json.dumps([binding, response_id], separators=(",", ":")).encode()
        tag = hmac.new(cursor_key, value, hashlib.sha256).hexdigest()
        return f"{response_id}.{tag}"

    def read_cursor(binding, cursor):
        if cursor is None:
            return None
        response_id, separator, _ = cursor.rpartition(".")
        if (len(cursor) > 512 or not separator or not response_id or not cursor.isascii()
                or not hmac.compare_digest(cursor, cursor_for(binding, response_id))):
            raise TriageError(400, "invalid_cursor")
        return response_id

    def respond(start_response, status, payload, extra=(), content_type="application/json"):
        body = json.dumps(payload).encode()
        start_response(f"{status} {HTTPStatus(status).phrase}",
                       [("Content-Type", content_type), ("Cache-Control", "no-store"), *extra])
        return [body]

    def app(environ, start_response):
        request_id = str(uuid.uuid4())
        language = environ.get("HTTP_ACCEPT_LANGUAGE", "en")
        try:
            method = environ.get("REQUEST_METHOD", "GET")
            path = environ.get("PATH_INFO", "")
            query_string = environ.get("QUERY_STRING", "")
            try:
                query = parse_qs(query_string, keep_blank_values=True, max_num_fields=8)
                if any(len(values) != 1 for values in query.values()):
                    raise ValueError("Duplicate query parameter")
                query = {name: values[0] for name, values in query.items()}
            except ValueError:
                raise TriageError(400, "validation_failed") from None
            headers = {name[5:].lower().replace("_", "-"): value
                       for name, value in environ.items() if name.startswith("HTTP_")}
            principal = resolve_principal(headers)
            if principal is None:
                raise TriageError(401, "unauthenticated")
            if method == "GET" and path == _COLLECTION:
                if query.keys() - {"cohort_id", "triage_state", "limit", "cursor"}:
                    raise TriageError(400, "unknown_parameter")
                cohort_id = query.get("cohort_id")
                if not cohort_id:
                    raise TriageError(422, "validation_failed")
                try:
                    limit = int(query.get("limit", 50))
                except ValueError:
                    raise TriageError(422, "validation_failed") from None
                if not 1 <= limit <= 200:
                    raise TriageError(422, "validation_failed")
                if not isinstance(principal, dict):
                    raise TriageError(403, "forbidden")
                triage_state = query.get("triage_state")
                binding = [principal.get("tenant_id"), principal.get("user_id"),
                           principal.get("role"), cohort_id, triage_state]
                after = read_cursor(binding, query.get("cursor"))
                items, has_more = service.list_responses(
                    principal, cohort_id=cohort_id, triage_state=triage_state,
                    after=after, limit=limit)
                page = {"has_more": has_more}
                if has_more:
                    page["next_cursor"] = cursor_for(binding, items[-1]["id"])
                meta = {"privacy_level": "L2", "synthetic": True, "request_id": request_id}
                return respond(start_response, 200, {"data": items, "page": page, "meta": meta})
            if method == "GET" and path == _AGGREGATES:
                if query.keys() - {"cohort_id", "taxonomy_version_id"}:
                    raise TriageError(400, "unknown_parameter")
                cohort_id = query.get("cohort_id")
                taxonomy = query.get("taxonomy_version_id")
                if not cohort_id or not taxonomy:
                    raise TriageError(422, "validation_failed")
                return respond(start_response, 200, service.aggregates(
                    principal, cohort_id=cohort_id, taxonomy_version=taxonomy))
            if path.startswith(_COLLECTION + "/"):
                parts = path[len(_COLLECTION) + 1:].split("/")
                if method == "GET" and len(parts) == 1 and parts[0]:
                    if query:
                        raise TriageError(400, "unknown_parameter")
                    item = service.get_response(principal, parts[0])
                    return respond(start_response, 200, item, [("ETag", f'"{item["version"]}"')])
                if method == "POST" and len(parts) == 2 and parts[0] and parts[1] == "triage-labels":
                    if check_unsafe(headers) is not True:
                        raise TriageError(403, "csrf_rejected")
                    if query:
                        raise TriageError(400, "unknown_parameter")
                    try:
                        length = int(environ.get("CONTENT_LENGTH") or 0)
                        if length > MAX_BODY:
                            raise TriageError(413, "payload_too_large")
                        if length <= 0:
                            raise ValueError("Invalid content length")
                        raw = environ["wsgi.input"].read(length)
                        if len(raw) != length:
                            raise ValueError("Incomplete request body")
                        body = json.loads(raw, object_pairs_hook=_closed_object)
                    except (ValueError, RecursionError):
                        raise TriageError(400, "validation_failed") from None
                    label, version, replayed = service.label(
                        principal, parts[0], body, idempotency_key=headers.get("idempotency-key"),
                        if_match=headers.get("if-match"))
                    extra = [("ETag", f'"{version}"')]
                    if replayed:
                        extra.append(("Idempotent-Replayed", "true"))
                    return respond(start_response, 201, label, extra)
            raise TriageError(404, "not_found")
        except TriageError as exc:
            status, code = exc.status, exc.code
        except Exception:
            status, code = 503, "unavailable"
        title = _TITLES[status][language == "ar"]
        return respond(start_response, status, {
            "type": f"urn:qisha:problem:{code}", "title": title, "status": status,
            "code": code, "request_id": request_id,
        }, content_type="application/problem+json")

    return app
