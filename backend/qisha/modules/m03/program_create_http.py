"""Local L2 HTTP binding for W04-03 P-02 and P-07.

One handler owns the in-memory dictionaries and its replay ledger. Fixtures
may inspect or change them between requests. The audit callback must append
once or fail before appending, and must not reenter the handler. The lock
serializes local publication only. Router, durable audit, PostgreSQL and RLS
are integration work, as are the production replay retention rules.
"""

from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hmac import compare_digest, digest
from json import dumps
from re import fullmatch
from secrets import token_bytes
from threading import Lock
from uuid import UUID, uuid4

from qisha.modules.m12.contracts import AuditEvent, AuditOutcome


_PROGRAMS = "/api/v1/programs"
_COHORT_ROUTE = _PROGRAMS + r"/([^/]+)/cohorts"
_PROGRAM_LIMITS = {
    "program_code": 40, "program_version": 20, "title_ar": 200, "title_en": 200,
    "purpose": 2000, "type": 60,
}
_PROGRAM_REQUIRED = frozenset({"program_code", "program_version", "title_ar", "title_en"})
_COHORT_REQUIRED = frozenset({"cohort_code", "period_start", "period_end"})
_COHORT_FIELDS = _COHORT_REQUIRED | {"declared_versions"}

_PROBLEMS = {
    "malformed_request": (400, "Invalid request", "طلب غير صالح"),
    "unknown_parameter": (400, "Unknown parameter", "معامل غير معروف"),
    "unauthenticated": (401, "Authentication required", "المصادقة مطلوبة"),
    "csrf_rejected": (403, "Request verification failed", "تعذّر التحقق من الطلب"),
    "forbidden": (403, "Forbidden", "غير مسموح"),
    "reauth_required": (403, "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "not_found": (404, "Not found", "غير موجود"),
    "state_conflict": (409, "State conflict", "تعارض في الحالة"),
    "idempotency_key_reused": (409, "Idempotency key reused", "أُعيد استخدام مفتاح التكرار"),
    "unsupported_media_type": (415, "Unsupported media type", "نوع محتوى غير مدعوم"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "field_not_permitted": (422, "Field not permitted", "حقل غير مسموح"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}


@dataclass(frozen=True)
class _Replay:
    request_digest: bytes
    resource_id: str
    expires_at: datetime


def _uuid(value):
    if isinstance(value, str) and fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value
    ):
        return str(UUID(value))
    return None


def _problem(code, headers, errors=()):
    status, english, arabic = _PROBLEMS[code]
    language = headers.get("accept-language", "ar").strip().lower()
    body = {
        "type": f"urn:qisha:problem:{code}",
        "title": english if language == "en" else arabic,
        "status": status,
        "code": code,
        "request_id": str(uuid4()),
    }
    if errors:
        body["errors"] = errors
    return status, {"Content-Type": "application/problem+json", "Cache-Control": "no-store"}, body


def _created(row, fields, policy_version, *, replayed=False):
    body = {field: deepcopy(row[field]) for field in sorted(fields) if field in row}
    body["meta"] = {
        "privacy_level": "L2", "synthetic": True,
        "request_id": str(uuid4()), "policy_version": policy_version,
    }
    headers = {"Content-Type": "application/json", "Cache-Control": "no-store"}
    if replayed:
        headers["Idempotent-Replayed"] = "true"
    return 201, headers, body


def _field_error(field, code):
    pointer = "/" + field.replace("~", "~0").replace("/", "~1")
    return {"pointer": pointer, "code": code}


def _valid_text(value, limit, required):
    if not isinstance(value, str):
        return "invalid_type"
    if required and not value.strip():
        return "required"
    if len(value) > limit:
        return "too_long"
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return "invalid_format"
    return None


def _date(value):
    if isinstance(value, str) and fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _validate_body(body, *, cohort):
    if not isinstance(body, dict):
        return None, "validation_failed", [{"pointer": "", "code": "invalid_type"}]

    required = _COHORT_REQUIRED if cohort else _PROGRAM_REQUIRED
    allowed = _COHORT_FIELDS if cohort else _PROGRAM_LIMITS.keys()
    limits = {"cohort_code": 40} if cohort else _PROGRAM_LIMITS
    unknown = body.keys() - allowed
    if unknown:
        return None, "field_not_permitted", [
            _field_error(field, "not_permitted") for field in sorted(unknown)
        ]

    errors = [_field_error(field, "required") for field in sorted(required - body.keys())]
    for field in limits.keys() & body.keys():
        error = _valid_text(body[field], limits[field], field in required)
        if error:
            errors.append(_field_error(field, error))

    validated = dict(body)
    if cohort:
        start, end = _date(body.get("period_start")), _date(body.get("period_end"))
        for field, parsed in (("period_start", start), ("period_end", end)):
            if field in body and parsed is None:
                errors.append(_field_error(field, "invalid_format"))
        if start is not None and end is not None and start >= end:
            errors.append(_field_error("period_end", "out_of_range"))

        versions = body.get("declared_versions", [])
        if isinstance(versions, list):
            canonical = [_uuid(version) for version in versions]
            if None in canonical:
                errors.append(_field_error("declared_versions", "invalid_format"))
            validated["declared_versions"] = canonical
        else:
            errors.append(_field_error("declared_versions", "invalid_type"))
    if errors:
        return None, "validation_failed", sorted(errors, key=lambda error: error["pointer"])
    return validated, None, ()


class _ProgramCreateHandler:
    def __init__(self, *, access, clock, programs, cohorts, declared_versions,
                 record_audit, replay_ttl):
        self.access = access
        self.clock = clock
        self.programs = programs
        self.cohorts = cohorts
        self.declared_versions = declared_versions
        self.record_audit = record_audit
        self.replay_ttl = replay_ttl
        self.replays = {}
        self.digest_key = token_bytes(32)
        self.lock = Lock()

    def __call__(self, method, path, headers, body=None):
        headers = self.access.normalize_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        cohort = fullmatch(_COHORT_ROUTE, route)
        if method != "POST" or (route != _PROGRAMS and cohort is None):
            return _problem("not_found", headers)

        with self.lock, self.access.session(headers) as (actor, problem):
            if problem:
                return _problem(problem, headers)
            return self._create(actor, cohort, query, headers, body, self.clock())

    def _record(self, actor, now, operation, event_type, outcome, *,
                resource_id=None, reason=None):
        try:
            return self.record_audit(AuditEvent(
                event_id=str(uuid4()), occurred_at=now, event_type=event_type,
                tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value,
                resource_type="R03", resource_id=resource_id, action=operation,
                outcome=outcome, reason_code=reason, policy_version=self.access.policy_version,
                reference=None, before_reference=None, after_reference=None, coi_result=None,
            )) is not False
        except Exception:
            return False

    def _reject(self, code, headers, actor, now, operation, errors=()):
        if not self._record(actor, now, operation, "programs.create_denied",
                            AuditOutcome.DENIED, reason=code):
            return _problem("unavailable", headers)
        return _problem(code, headers, errors)

    def _create(self, actor, cohort, query, headers, body, now):
        operation = "P-07" if cohort else "P-02"
        if query:
            return self._reject("unknown_parameter", headers, actor, now, operation)
        media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != "application/json":
            return self._reject("unsupported_media_type", headers, actor, now, operation)

        program_id = _uuid(cohort[1]) if cohort else None
        # Restrict the parent lookup before PDP and give it only a local resource reference.
        parent = self.programs.get((actor.tenant_id, program_id)) if program_id else None
        parent_id = program_id if parent is not None else None
        state = parent.get("status", "active") if parent is not None else "active"
        scope, problem = self.access.authorize(actor, parent_id, state, operation, now)
        if problem:
            return _problem(problem, headers)
        if cohort and (parent is None or program_id not in scope.program_ids):
            return self._reject("not_found", headers, actor, now, operation)

        validated, problem, errors = _validate_body(body, cohort=cohort is not None)
        if problem:
            return self._reject(problem, headers, actor, now, operation, errors)

        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            return self._reject("malformed_request", headers, actor, now, operation)
        target = f"{_PROGRAMS}/{program_id}/cohorts" if cohort else _PROGRAMS
        canonical = dumps(["POST", target, validated], ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")
        request_digest = digest(self.digest_key, canonical, "sha256")
        key_digest = digest(self.digest_key, key.encode("ascii"), "sha256")
        tenant = scope.tenant_id
        replay_key = (tenant, actor.user_id, operation, program_id, key_digest)
        rows = self.cohorts if cohort else self.programs
        fields = (_COHORT_FIELDS | {"id", "program_id", "version"} if cohort else
                  _PROGRAM_LIMITS.keys() | {"id", "version", "status"})

        if replay_key in self.replays:
            replay = self.replays[replay_key]
            if replay is None or now >= replay.expires_at:
                # Keep only a scoped key tombstone for the life of this fixture handler.
                self.replays[replay_key] = None
                return self._reject("state_conflict", headers, actor, now, operation)
            if not compare_digest(replay.request_digest, request_digest):
                return self._reject("idempotency_key_reused", headers, actor, now, operation)
            row = rows.get((tenant, replay.resource_id))
            if row is None or (cohort and row.get("program_id") != program_id):
                return self._reject("not_found", headers, actor, now, operation)
            return _created(row, fields, self.access.policy_version, replayed=True)

        if cohort and any((tenant, program_id, version) not in self.declared_versions
                          for version in validated["declared_versions"]):
            return self._reject("validation_failed", headers, actor, now, operation, [
                _field_error("declared_versions", "not_found"),
            ])
        natural_key = ({"program_id": program_id, "cohort_code": validated["cohort_code"]} if cohort
                       else {field: validated[field] for field in ("program_code", "program_version")})
        if any(all(row.get(field) == value for field, value in natural_key.items())
               for (row_tenant, _), row in rows.items() if row_tenant == tenant):
            return self._reject("state_conflict", headers, actor, now, operation)

        resource_id = str(uuid4())
        extra = {"program_id": program_id} if cohort else {"status": "active"}
        row = {**validated, **extra, "id": resource_id, "version": 1}
        event_type = "cohort.created" if cohort else "program.created"
        replay = _Replay(request_digest, resource_id, now + self.replay_ttl)
        if not self._record(actor, now, operation, event_type, AuditOutcome.SUCCEEDED,
                            resource_id=resource_id):
            return _problem("unavailable", headers)
        rows[tenant, resource_id] = row
        self.replays[replay_key] = replay
        return _created(row, fields, self.access.policy_version)


def create_program_create_handler(*, access, clock, programs, cohorts, declared_versions,
                                  record_audit, replay_ttl=timedelta(minutes=15)):
    """Bind L2 fixture rows and version keys (tenant, program, version) to P-02/P-07.

    The host injects the M02 access adapter backed by its M01 session service.
    The short replay window is a local test setting. Fixture writes must go
    through this handler while requests are running.
    """
    if not isinstance(replay_ttl, timedelta) or replay_ttl <= timedelta(0):
        raise ValueError("Local replay TTL must be positive")
    return _ProgramCreateHandler(
        access=access, clock=clock, programs=programs, cohorts=cohorts,
        declared_versions=declared_versions, record_audit=record_audit, replay_ttl=replay_ttl,
    )
