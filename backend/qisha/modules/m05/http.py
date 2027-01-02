"""Local WSGI adapter. Supply trusted session, scope and upload context ports."""
from http import HTTPStatus
from json import dumps, loads
from re import fullmatch
from uuid import UUID, uuid4

from urllib.parse import parse_qsl

from .lifecycle import Conflict
from .quarantine import QuarantineError
from .storage import Stale


_CASE_ESCALATION_PATH = r"/api/v1/quarantine-cases/([a-f0-9-]+)/escalate"
_CASE_PROBLEMS = {
    "malformed_request": ("Malformed request", "طلب غير صالح"),
    "unknown_parameter": ("Unknown parameter", "معامل غير معروف"),
    "unauthenticated": ("Authentication required", "المصادقة مطلوبة"),
    "csrf_rejected": ("Request verification failed", "تعذّر التحقق من الطلب"),
    "not_found": ("Not Found", "غير موجود"),
    "state_conflict": ("State conflict", "تعارض الحالة"),
    "idempotency_key_reused": ("Idempotency key already used", "استُخدم مفتاح منع التكرار مسبقاً"),
    "precondition_failed": ("Precondition failed", "فشل الشرط المسبق"),
    "payload_too_large": ("Request too large", "الطلب كبير جداً"),
    "unsupported_media_type": ("Unsupported media type", "نوع المحتوى غير مدعوم"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "precondition_required": ("Precondition required", "الشرط المسبق مطلوب"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
}


def page(data, view, query):
    if len(query) > 2048:
        raise ValueError
    params = unique(parse_qsl(query, strict_parsing=True, keep_blank_values=True, max_num_fields=8))
    limit = int(params.pop("limit", "50"))
    allowed = {"summary": {"state", "template_code", "cohort_id"},
               "diagnostics": {"reason_code", "fate", "severity"},
               "records": {"status", "pseudo_id_prefix"},
               "quarantine": set(), "trainees": set()}[view]
    cursor = params.pop("cursor", None)
    if (not 1 <= limit <= 200 or set(params) - allowed
            or any(not 1 <= len(v) <= 64 for v in params.values())):
        raise ValueError
    prefix = params.pop("pseudo_id_prefix", None)
    if prefix and len(prefix) < 3:
        raise ValueError
    if "cohort_id" in params:
        identifier(params["cohort_id"])
    def matches(row):
        if prefix:
            cells = row["permitted_cells"]
            if not cells.get("trainee_pseudo_id", cells.get("pseudo_id", "")).startswith(prefix):
                return False
        return all(row.get(k, row.get("scope", {}).get(k)) == v for k, v in params.items())
    data = [row for row in data if matches(row)]
    def position(row):
        if view == "trainees":
            return row["trainee_pseudo_id"]
        return str(row.get("id", row.get("row_locator")))
    if cursor is not None:
        data = data[[position(r) for r in data].index(cursor)+1:]
    more = len(data) > limit
    return {"data": data[:limit], "page": {"has_more": more,
            "next_cursor": position(data[limit-1]) if more else None},
            "meta": {"synthetic": True, "privacy_level": "L2", "request_id": str(uuid4())}}


def identifier(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError
    return value


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def application(authenticate, resolve_scope, upload_context, resolve_destination=None,
                *, escalate_case=None):
    """authenticate enforces current session, CSRF and operation-specific authorization."""
    def dispatch(env):
        method = env["REQUEST_METHOD"]
        match = fullmatch(r"/api/v1/import-batches(?:/([a-f0-9-]+)(?:/(file|records|diagnostics|validate|commit|cancel|quarantine-cases))?)?",
                          env["PATH_INFO"])
        case = fullmatch(r"/api/v1/quarantine-cases/([a-f0-9-]+)", env["PATH_INFO"])
        program = fullmatch(r"/api/v1/programs/([a-f0-9-]+)/trainees",
                            env["PATH_INFO"])
        escalate = fullmatch(_CASE_ESCALATION_PATH, env["PATH_INFO"])
        if escalate and method == "POST" and escalate_case is not None:
            return 200, escalate_case(env, identifier(escalate[1]))
        job = fullmatch(r"/api/v1/jobs/([a-f0-9-]+)", env["PATH_INFO"])
        if job and method == "GET":
            store = authenticate(env, "job", job[1])
            if store is None:
                return 401, {}
            if env.get("QUERY_STRING"):
                return 400, {}
            return 200, store.read_job(resolve_scope(env, job[1]), identifier(job[1]))
        if case or program:
            if method != "GET":
                return 404, {}
            action = "case" if case else "trainees"
            store = authenticate(env, action, (case or program)[1])
            if store is None:
                return 401, {}
            identifier((case or program)[1])
            scope = resolve_scope(env, (case or program)[1])
            if case:
                return 200, store.read_case(scope, case[1])
            if scope.get("program_id") != program[1]:
                return 404, {}
            query = env.get("QUERY_STRING", "")
            if len(query) > 2048:
                return 400, {}
            params = unique(parse_qsl(query, strict_parsing=True,
                                      keep_blank_values=True, max_num_fields=3))
            if set(params) - {"cursor", "limit", "pseudo_id_prefix"}:
                return 400, {}
            prefix = params.get("pseudo_id_prefix")
            after = params.get("cursor")
            limit = int(params.get("limit", "50"))
            if (not 1 <= limit <= 200 or (prefix is not None and not 3 <= len(prefix) <= 64)
                    or (after is not None and not 1 <= len(after) <= 512)):
                return 400, {}
            return 200, page(store.trainees(scope, prefix, limit=limit + 1, after=after),
                             "trainees", "limit=" + str(limit))
        if not match:
            return 404, {}
        batch, suffix = match.groups()
        if suffix == "quarantine-cases":
            if method != "GET":
                return 404, {}
            suffix = "quarantine"
        action = suffix or ("create" if method == "POST" else "summary")
        store = authenticate(env, action, batch)
        if store is None:
            return 401, {}
        if batch:
            identifier(batch)
        if env.get("QUERY_STRING") and (method != "GET" or (batch and not suffix)):
            return 400, {}
        length = int(env.get("CONTENT_LENGTH") or 0)
        if length < 0 or env.get("HTTP_TRANSFER_ENCODING"):
            return 400, {}
        if method == "POST" and length > 65536:
            return 400, {}
        if method == "GET" and action == "quarantine":
            query = env.get("QUERY_STRING", "")
            if len(query) > 2048:
                return 400, {}
            params = unique(parse_qsl(query, strict_parsing=True, max_num_fields=2,
                                      keep_blank_values=True))
            if set(params) - {"limit", "cursor"}:
                return 400, {}
            limit = int(params.get("limit", "50"))
            after = identifier(params["cursor"]) if "cursor" in params else None
            if not 1 <= limit <= 200:
                return 400, {}
            data = store.quarantine_cases(resolve_scope(env, batch), batch,
                                          limit=limit + 1, after=after)
            return 200, page(data, "quarantine", "limit=" + str(limit))
        if method == "GET" and action in ("summary", "records", "diagnostics"):
            data = store.read(resolve_scope(env, batch), batch, action)
            if isinstance(data, list):
                return 200, page(data, action, env.get("QUERY_STRING", ""))
            return 200, data
        if method == "PUT" and action == "file":
            if env.get("HTTP_REPR_DIGEST"):
                return 400, {}
            context = upload_context(env, batch)
            if context["resource"].resource_id != batch:
                raise PermissionError
            def reader(limit):
                data = env["wsgi.input"].read(min(length, limit))
                if len(data) != min(length, limit):
                    raise ValueError
                return data
            result = store.upload(resolve_scope(env, batch), media_type=env.get("CONTENT_TYPE"),
                                  reader=reader, **context)
            status = result["status"]
            if status in (200, 201):
                return status, store.read(resolve_scope(env, batch), result.get("id", batch))
            return status, {}
        if method != "POST" or action not in ("create", "validate", "commit", "cancel"):
            return 404, {}
        if action in ("commit", "cancel") and "HTTP_IF_MATCH" not in env:
            return 428, {}
        if length and env.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
            return 415, {}
        body = loads(env["wsgi.input"].read(length).decode(), object_pairs_hook=unique) if length else {}
        if not isinstance(body, dict):
            return 400, {}
        if action == "create":
            if batch or set(body) != {"scope", "template_version_id"}:
                return 400, {}
            scope = body["scope"]
            if type(scope) is not dict or set(scope) != {"program_id", "cohort_id"}:
                return 400, {}
            for value in scope.values():
                identifier(value)
            destination = (resolve_destination(env, scope)
                           if resolve_destination is not None else None)
            uid = store.create(scope, identifier(body["template_version_id"]),
                               identifier(env.get("HTTP_IDEMPOTENCY_KEY")),
                               destination=destination)
            return 201, store.read(scope, uid)
        scope = resolve_scope(env, batch)
        if action == "validate":
            if body:
                return 400, {}
            version = None
        else:
            tag = fullmatch(r'"([1-9][0-9]{0,17})"', env["HTTP_IF_MATCH"])
            if not tag:
                return 412, {}
            version = int(tag[1])
            if action == "commit":
                counts = body.get("expected_fate_counts")
                if (set(body) - {"expected_fate_counts", "reason"} or type(counts) is not dict
                        or set(counts) != {"accepted", "rejected", "quarantined_conflict",
                                           "missing_incomplete", "duplicate_collapsed"}
                        or any(type(n) is not int or not 0 <= n <= 2**31-1 for n in counts.values())):
                    return 400, {}
            elif set(body) != {"reason"}:
                return 400, {}
        reason_code = reason_note = None
        if "reason" in body:
            from .reasons import import_reason
            reason_code, reason_note = import_reason(action, body["reason"])
        key = (identifier(env["HTTP_IDEMPOTENCY_KEY"]) if env.get("HTTP_IDEMPOTENCY_KEY")
               else str(uuid4())) if action == "cancel" else identifier(env.get("HTTP_IDEMPOTENCY_KEY"))
        job = store.command(scope, batch, action, version, body.get("expected_fate_counts"), key,
                            reason_code=reason_code, reason_note=reason_note)
        if job:
            return 202, {"job_id": job, "state": "ready"}
        return 200, store.read(scope, batch)

    def handle(env, start_response):
        quarantine_error = None
        try:
            status, result = dispatch(env)
        except QuarantineError as error:
            status, result, quarantine_error = error.status, {}, error.code
        except PermissionError:
            status, result = 404, {}
        except Stale:
            status, result = 412, {}
        except Conflict:
            status, result = 409, {}
        except (ValueError, KeyError, RecursionError):
            status, result = 400, {}
        except Exception:
            status, result = 503, {}
        content_type = "application/json"
        if status >= 400:
            code = {
                400: "malformed_request", 401: "unauthenticated", 403: "forbidden",
                404: "not_found", 409: "conflict", 412: "precondition_failed",
                413: "payload_too_large", 415: "unsupported_media_type",
                422: "import_rejected", 428: "precondition_required", 503: "unavailable",
            }.get(status, "unexpected")
            code = quarantine_error or code
            title = HTTPStatus(status).phrase
            if code in _CASE_PROBLEMS and fullmatch(_CASE_ESCALATION_PATH, env["PATH_INFO"]):
                preferred = env.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0]
                arabic = preferred.split(";", 1)[0].strip().lower().split("-", 1)[0] == "ar"
                title = _CASE_PROBLEMS[code][arabic]
            result = {"type": "urn:qisha:problem:" + code, "title": title,
                      "status": status, "code": code, "request_id": str(uuid4())}
            content_type = "application/problem+json"
        replayed = False
        if status == 200 and fullmatch(_CASE_ESCALATION_PATH, env["PATH_INFO"]):
            replayed = result.get("replayed") is True
            result = {key: result[key] for key in ("id", "state", "version")}
        payload = dumps(result, ensure_ascii=False).encode()
        headers = [("Content-Type", content_type), ("Cache-Control", "no-store"),
                   ("Content-Length", str(len(payload)))]
        if "version" in result:
            headers.append(("ETag", '"%d"' % result["version"]))
        if replayed:
            headers.append(("Idempotent-Replayed", "true"))
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [payload]
    return handle
