"""WSGI transport for the R24 audit chronology, detail and chain-status APIs."""
import json
import re
from datetime import datetime, timezone
from http import HTTPStatus
from urllib.parse import parse_qsl
from uuid import uuid4

from .audit_read import ReviewError


_MESSAGES = {
    "malformed_request": ("Invalid request", "طلب غير صالح"),
    "unknown_parameter": ("Unknown parameter", "معامل غير معروف"),
    "unauthenticated": ("Authentication required", "المصادقة مطلوبة"),
    "forbidden": ("Access denied", "الوصول مرفوض"),
    "not_found": ("Not found", "غير موجود"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
    "rate_limited": ("Too many requests", "طلبات كثيرة جدًا"),
}
_COLLECTION = "/api/v1/audit-events"
_CHAIN = "/api/v1/audit/chain-status"
_FILTERS = frozenset(("resource_type", "resource_ref", "action", "from", "to", "limit", "cursor"))


def _query(raw):
    if not isinstance(raw, str) or len(raw) > 4096 or re.search(r"%(?![0-9a-fA-F]{2})", raw):
        raise ReviewError(400, "malformed_request")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=10)
    except (ValueError, UnicodeError):
        raise ReviewError(400, "malformed_request") from None
    values = {}
    for key, value in pairs:
        if key not in _FILTERS:
            raise ReviewError(400, "unknown_parameter")
        if key in values:
            raise ReviewError(400, "malformed_request")
        if not value:
            raise ReviewError(422, "validation_failed")
        values[key] = value
    if "limit" in values:
        if not re.fullmatch(r"[0-9]{1,3}", values["limit"]):
            raise ReviewError(422, "validation_failed")
        values["limit"] = int(values["limit"])
        if not 1 <= values["limit"] <= 200:
            raise ReviewError(422, "validation_failed")
    if len(values.get("cursor", "")) > 512:
        raise ReviewError(400, "malformed_request")
    for key in ("resource_type", "action"):
        if len(values.get(key, "")) > 64:
            raise ReviewError(422, "validation_failed")
    for bound in ("from", "to"):
        if bound in values:
            text = values[bound]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", text):
                raise ReviewError(422, "validation_failed")
            try:
                values[bound] = datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)
            except (ValueError, OverflowError):
                raise ReviewError(422, "validation_failed") from None
    if "from" in values and "to" in values and values["from"] > values["to"]:
        raise ReviewError(422, "validation_failed")
    values.setdefault("limit", 50)
    if "from" in values:
        values["from_time"] = values.pop("from")
    if "to" in values:
        values["to_time"] = values.pop("to")
    return values


def create_audit_app(service, *, resolve_principal, retry_after=None):
    """Bind the service to a canonical M01 session-proof resolver."""
    def app(environ, start_response):
        request_id = uuid4().hex
        language = environ.get("HTTP_ACCEPT_LANGUAGE", "en").lower()
        proof = None
        dispatched = False
        retry_seconds = None

        def respond(status, body, *, problem=False):
            encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers = [
                ("Content-Type", "application/problem+json" if problem else "application/json"),
                ("Content-Length", str(len(encoded))),
                ("Cache-Control", "no-store"),
                ("X-Request-Id", request_id),
            ]
            if status == 429 and retry_seconds is not None:
                headers.append(("Retry-After", str(retry_seconds)))
            if status == 405:
                headers.append(("Allow", "GET"))
            start_response(f"{status} {HTTPStatus(status).phrase}", headers)
            return [encoded]

        def problem(error):
            code = error.code if error.code in _MESSAGES else "unavailable"
            status = error.status if code != "unavailable" else 503
            title = _MESSAGES[code][language.startswith("ar")]
            return respond(status, {
                "type": f"urn:qisha:problem:{code}", "title": title,
                "status": status, "code": code, "request_id": request_id,
            }, problem=True)

        try:
            proof = resolve_principal(environ)
            if not isinstance(proof, str) or not proof:
                raise ReviewError(401, "unauthenticated")
            path = environ.get("PATH_INFO", "")
            detail = re.fullmatch(r"/api/v1/audit-events/([^/]+)", path)
            if path not in (_COLLECTION, _CHAIN) and detail is None:
                raise ReviewError(404, "not_found")
            if environ.get("REQUEST_METHOD") != "GET":
                raise ReviewError(405, "method_not_allowed")
            if retry_after is not None and path != _CHAIN:
                rate_route = "/api/v1/audit-events/{id}" if detail is not None else path
                retry_seconds = retry_after(environ, ("GET", rate_route), None)
                if retry_seconds is not None:
                    if type(retry_seconds) is not int or retry_seconds < 1:
                        raise ReviewError(503, "unavailable")
                    raise ReviewError(429, "rate_limited")
            raw_query = environ.get("QUERY_STRING", "")
            if path == _COLLECTION:
                filters = _query(raw_query)
                dispatched = True
                return respond(200, service.list_events(proof, request_id=request_id, **filters))
            if raw_query:
                raise ReviewError(400, "unknown_parameter")
            if path == _CHAIN:
                dispatched = True
                return respond(200, service.chain_status(proof))
            dispatched = True
            return respond(200, service.get_event(proof, detail.group(1)))
        except ReviewError as error:
            # Transport rejections also pass through canonical access auditing.
            if proof and not dispatched and error.code in ("malformed_request", "unknown_parameter",
                                       "validation_failed", "method_not_allowed", "rate_limited"):
                try:
                    service.deny(proof, error.code)
                except ReviewError as denied:
                    return problem(denied)
                except Exception:
                    return problem(ReviewError(503, "unavailable"))
            return problem(error)
        except Exception:
            return problem(ReviewError(503, "unavailable"))
    return app
