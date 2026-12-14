"""Local L2 HTTP binding for W04-03 P-02 and P-07."""

from datetime import date, timedelta
from hmac import compare_digest, digest
from json import dumps
from re import fullmatch
from sqlite3 import Error
from logging import getLogger
from unicodedata import category
from uuid import UUID, uuid4

from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from .program_read_http import (
    _COHORT_FIELDS as _COHORT_RESPONSE,
    _PROGRAM_FIELDS as _PROGRAM_RESPONSE,
    _project,
)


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


_LOGGER = getLogger(__name__)


class _Rejected(Exception):
    def __init__(self, code, errors=(), *, expired=None):
        self.code = code
        self.errors = errors
        self.expired = expired


def _uuid(value):
    if type(value) is str and fullmatch(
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


def _created(row, policy_version, *, replayed=False):
    body = row.copy()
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
    if type(value) is not str:
        return "invalid_type"
    if required and not value.strip():
        return "required"
    if len(value) > limit:
        return "too_long"
    if any(category(char) in {"Cc", "Cs", "Cf"} for char in value):
        return "invalid_format"
    return None


def _date(value):
    if type(value) is str and fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _validate_body(body, *, cohort):
    if type(body) is not dict or any(type(field) is not str or _valid_text(field, len(field), True)
                                     for field in body):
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
        if type(versions) is list:
            canonical = [_uuid(version) for version in versions]
            if None in canonical:
                errors.append(_field_error("declared_versions", "invalid_format"))
            elif len(set(canonical)) != len(canonical):
                errors.append(_field_error("declared_versions", "duplicate"))
            validated["declared_versions"] = canonical
        else:
            errors.append(_field_error("declared_versions", "invalid_type"))
    if errors:
        return None, "validation_failed", sorted(errors, key=lambda error: error["pointer"])
    return validated, None, ()


def _public_row(row, tenant, resource_id, *, parent_id=None):
    if type(row) is not dict:
        return None
    cohort = parent_id is not None
    input_fields = _COHORT_FIELDS if cohort else _PROGRAM_LIMITS.keys()
    fields = _COHORT_RESPONSE if cohort else _PROGRAM_RESPONSE
    required = (_COHORT_REQUIRED | {"id", "program_id"} if cohort else
                _PROGRAM_REQUIRED | {"id", "status"})
    projected = _project(row, tenant, resource_id, fields, required)
    if projected is None or ("version" in projected and projected["version"] < 1):
        return None
    if cohort and projected["program_id"] != parent_id:
        return None
    _, problem, _ = _validate_body({key: value for key, value in projected.items() if key in input_fields},
                                  cohort=cohort)
    return projected if problem is None else None


class _ProgramCreateHandler:
    def __init__(self, *, access, clock, store, replay_ttl):
        self.access = access
        self.clock = clock
        self.store = store
        self.replay_ttl = replay_ttl

    def __call__(self, method, path, headers, body=None):
        headers = self.access.normalize_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        cohort = fullmatch(_COHORT_ROUTE, route)
        if method != "POST" or (route != _PROGRAMS and cohort is None):
            return _problem("not_found", headers)

        # The request object belongs to the caller. Snapshot supported decoded
        # fields before session, policy, or audit callbacks can change it.
        if type(body) is dict:
            body = body.copy()
            versions = body.get("declared_versions")
            if type(versions) is list:
                body["declared_versions"] = versions.copy()
        with self.access.session(headers) as (actor, problem):
            if problem:
                return _problem(problem, headers)
            return self._attempt(actor, cohort, query, headers, body)

    def _attempt(self, actor, cohort, query, headers, body):
        attempt_id = str(uuid4())
        operation = "P-07" if cohort else "P-02"
        now = self.clock()
        rejected = None
        prepared = None

        def event(event_type, outcome, *, resource_id=None, reason=None):
            return AuditEvent(
                event_id=attempt_id, occurred_at=now, event_type=event_type,
                tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value,
                resource_type="R03", resource_id=resource_id, action=operation,
                outcome=outcome, reason_code=reason, policy_version=self.access.policy_version,
                reference=None, before_reference=None, after_reference=None, coi_result=None,
            )

        def authorize(tx):
            nonlocal rejected, prepared
            try:
                prepared = self._create(tx, actor, cohort, query, headers, body, now, operation)
            except _Rejected as error:
                rejected = error
                return False
            return True

        def mutate(tx):
            _, _, publish, _ = prepared
            if publish is not None:
                publish(tx)

        def success_event():
            event_type, resource_id, _, _ = prepared
            return event(event_type, AuditOutcome.SUCCEEDED, resource_id=resource_id)

        def verify_publication(tx):
            nonlocal rejected, response
            try:
                _, _, _, validate = prepared
                response = validate(tx)
            except _Rejected as error:
                rejected = error
                raise

        def denial_event(reason):
            return event(
                "programs.create_denied", AuditOutcome.DENIED,
                reason=rejected.code if rejected else reason,
            )

        def gap(_):
            _LOGGER.warning("Program creation audit gap for attempt %s", attempt_id)

        response = None
        try:
            result = self.store.run(actor, operation, attempt_id, authorize=authorize, mutate=mutate,
                                    success_event=success_event, denial_event=denial_event,
                                    verify_publication=verify_publication, gap=gap)
            if result["outcome"] == AuditOutcome.SUCCEEDED.value:
                return response
            if rejected is not None:
                if rejected.expired is not None:
                    self.store.expire(actor, *rejected.expired)
                if result.get("code") != "audit_gap":
                    return _problem(rejected.code, headers, rejected.errors)
            if result.get("problem") is not None:
                return _problem(result["problem"], headers)
        except (OSError, ValueError, Error):
            gap(None)
        return _problem("unavailable", headers)

    def _parent(self, tx, tenant, program_id):
        return _public_row(tx.get_row(tenant, False, program_id), tenant, program_id)

    def _versions_available(self, tx, row, tenant, program_id):
        return tx.versions_exist(tenant, program_id, row.get("declared_versions", ()))

    def _check_publication(self, tx, actor, program_id):
        if not self.access.current(actor):
            raise _Rejected("unauthenticated")
        if program_id is not None:
            parent = self._parent(tx, actor.tenant_id, program_id)
            if parent is None:
                raise _Rejected("not_found")
            if parent["status"] != "active":
                raise _Rejected("state_conflict")

    def _create(self, tx, actor, cohort, query, headers, body, now, operation):
        if query:
            raise _Rejected("unknown_parameter")
        media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != "application/json":
            raise _Rejected("unsupported_media_type")

        program_id = _uuid(cohort[1]) if cohort else None
        tenant = actor.tenant_id
        parent = self._parent(tx, tenant, program_id) if program_id else None
        parent_id = program_id if parent is not None else None
        state = parent["status"] if parent is not None else "active"
        scope, problem = self.access.authorize(actor, parent_id, state, operation, now)
        if problem:
            raise _Rejected(problem)
        if cohort and (parent is None or program_id not in scope.program_ids):
            raise _Rejected("not_found")
        self._check_publication(tx, actor, program_id)

        is_cohort = cohort is not None
        validated, problem, errors = _validate_body(body, cohort=is_cohort)
        if problem:
            raise _Rejected(problem, errors)
        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            raise _Rejected("malformed_request")
        target = f"{_PROGRAMS}/{program_id}/cohorts" if cohort else _PROGRAMS
        canonical = dumps(["POST", target, validated], ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")
        request_digest = digest(self.store.digest_key, canonical, "sha256")
        key_digest = digest(self.store.digest_key, key.encode("ascii"), "sha256")
        replay_key = tenant, actor.user_id, operation, program_id, key_digest
        replay = tx.get_replay(replay_key)

        def current_row(tx, resource_id):
            return _public_row(tx.get_row(tenant, is_cohort, resource_id), tenant, resource_id,
                               parent_id=program_id)

        def checked_row(tx, resource_id):
            row = current_row(tx, resource_id)
            if row is None:
                raise _Rejected("not_found")
            if is_cohort and not self._versions_available(tx, row, tenant, program_id):
                raise _Rejected("state_conflict")
            return row

        if replay is not None:
            prior_digest, resource_id, expiry = replay
            if prior_digest is None:
                raise _Rejected("state_conflict")
            if now >= expiry:
                raise _Rejected("state_conflict", expired=(replay_key, expiry))
            if not compare_digest(prior_digest, request_digest):
                raise _Rejected("idempotency_key_reused")
            checked_row(tx, resource_id)

            def verify_replay(tx):
                if self.clock() >= expiry:
                    raise _Rejected("state_conflict", expired=(replay_key, expiry))
                if tx.get_replay(replay_key) != replay:
                    raise _Rejected("state_conflict")
                self._check_publication(tx, actor, program_id)
                return _created(checked_row(tx, resource_id), self.access.policy_version, replayed=True)

            return "programs.create_replayed", resource_id, None, verify_replay

        if is_cohort and not self._versions_available(tx, validated, tenant, program_id):
            raise _Rejected("validation_failed", [_field_error("declared_versions", "not_found")])
        natural_key = ({"program_id": program_id, "cohort_code": validated["cohort_code"]} if cohort
                       else {field: validated[field] for field in ("program_code", "program_version")})
        if tx.conflicts(tenant, is_cohort, natural_key):
            raise _Rejected("state_conflict")
        resource_id = str(uuid4())
        extra = {"program_id": program_id} if cohort else {"status": "active"}
        row = {**validated, **extra, "id": resource_id, "version": 1}
        projection = _public_row(row, tenant, resource_id, parent_id=program_id)
        if projection is None:
            raise _Rejected("unavailable")
        expires_at = now + self.replay_ttl

        def publish(write_tx):
            write_tx.publish(tenant, is_cohort, row, replay_key, request_digest, expires_at)

        def verify_creation(tx):
            self._check_publication(tx, actor, program_id)
            if (checked_row(tx, resource_id) != projection
                    or tx.conflicts(tenant, is_cohort, natural_key, excluding=resource_id)
                    or tx.get_replay(replay_key) != (request_digest, resource_id, expires_at)):
                raise _Rejected("state_conflict")
            return _created(projection, self.access.policy_version)

        return ("cohort.created" if cohort else "program.created"), resource_id, publish, verify_creation


def create_program_create_handler(*, access, clock, store, replay_ttl=timedelta(minutes=15)):
    """Bind P-02/P-07 to the local SQLite fixture store and M02 session adapter."""
    if not isinstance(replay_ttl, timedelta) or replay_ttl <= timedelta(0):
        raise ValueError("Local replay TTL must be positive")
    return _ProgramCreateHandler(access=access, clock=clock, store=store, replay_ttl=replay_ttl)
