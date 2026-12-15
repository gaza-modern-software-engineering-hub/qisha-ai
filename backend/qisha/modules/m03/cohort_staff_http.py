"""Local synthetic L2 handler for W04-03 P-10 through P-14."""

from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from hmac import compare_digest, digest
from json import dumps
from logging import getLogger
from re import fullmatch
from uuid import uuid4

from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .cohort_staff_sqlite import (
    GROUP_FIELDS, STAFF_FIELDS, CohortStaffRows, assignment_values, timestamp, utc_text,
)
from .program_create_http import _Rejected, _problem as _program_problem, _uuid, _valid_text
from .program_read_http import _page, _parse_query, _read_cursor


_COLLECTION = r"/api/v1/cohorts/([^/]+)/(groups|staff-assignments)"
_REVOKE = r"/api/v1/staff-assignments/([^/]+)/revoke"
_OPERATIONS = {
    ("GET", "groups"): "P-10",
    ("POST", "groups"): "P-11",
    ("GET", "staff-assignments"): "P-12",
    ("POST", "staff-assignments"): "P-13",
}
_JSON = {"Content-Type": "application/json", "Cache-Control": "no-store"}
_EXTRA_PROBLEMS = {
    "separation_of_duties": (403, "An alternate reviewer is required", "يتطلب مراجعًا بديلًا"),
    "method_not_allowed": (405, "Method not allowed", "الطريقة غير مسموحة"),
    "precondition_failed": (412, "Precondition failed", "لم يتحقق الشرط المسبق"),
    "precondition_required": (428, "Precondition required", "الشرط المسبق مطلوب"),
}
_LOGGER = getLogger(__name__)


def _problem(code, headers, errors=(), *, attempt_id=None):
    if code in _EXTRA_PROBLEMS:
        status, english, arabic = _EXTRA_PROBLEMS[code]
        _, response_headers, body = _program_problem("forbidden", headers, errors)
        language = headers.get("accept-language", "ar").strip().lower()
        body.update(type=f"urn:qisha:problem:{code}", status=status, code=code,
                    title=english if language == "en" else arabic)
    else:
        status, response_headers, body = _program_problem(code, headers, errors)
    if attempt_id is not None:
        body["request_id"] = attempt_id
    return status, response_headers, body


def _schema(body, required, optional=(), *, pointer=""):
    if type(body) is not dict:
        raise _Rejected("validation_failed")
    if body.keys() - set(required) - set(optional):
        # An unknown key is caller-supplied and may itself carry sensitive content.
        raise _Rejected("field_not_permitted", [{"pointer": pointer, "code": "field_not_permitted"}])
    if missing := set(required) - body.keys():
        raise _Rejected("validation_failed", [
            {"pointer": f"{pointer}/{field}", "code": "required"} for field in sorted(missing)
        ])


def _group_input(body):
    _schema(body, ("group_code",))
    if error := _valid_text(body["group_code"], 40, True):
        raise _Rejected("validation_failed", [{"pointer": "/group_code", "code": error}])
    return {"group_code": body["group_code"]}


def _assignment_input(body, duties):
    _schema(body, ("user_id", "duty", "valid_from"), ("valid_to",))
    values = assignment_values(body, duties)
    if values is None or ("valid_to" in body and body["valid_to"] is None):
        raise _Rejected("validation_failed")
    return values


def _reason(body, reason_codes):
    _schema(body, ("reason",))
    reason = body["reason"]
    _schema(reason, ("code",), ("note",), pointer="/reason")
    code = reason["code"]
    if (type(code) is not str or code not in reason_codes
            or ("note" in reason and _valid_text(reason["note"], 1000, False))):
        raise _Rejected("validation_failed")
    return dict(reason)


def _etag(row):
    return f'"{row["id"]}:{row["version"]}"'


def _project(row, kind):
    fields = GROUP_FIELDS if kind == "group" else STAFF_FIELDS
    return {name: row[name] for name in fields}


def _overlaps(row, values):
    if (row["revoked_at"] is not None or row["user_id"] != values["user_id"]
            or row["duty"] != values["duty"]):
        return False
    start, end = timestamp(values["valid_from"]), timestamp(values["valid_to"])
    existing_start, existing_end = timestamp(row["valid_from"]), timestamp(row["valid_to"])
    return ((existing_end is None or start < existing_end)
            and (end is None or existing_start < end))


@dataclass
class _Attempt:
    actor: object
    operation: str
    identifier: str | None
    attempt_id: str
    now: datetime
    policy_version: str
    decision: AuditEvent | None = None
    rejection: _Rejected | None = None

    def record(self, event):
        self.decision = event

    def refresh_time(self, clock):
        self.now = clock()
        utc_text(self.now)
        return self.now

    def event(self, event_type, outcome, *, resource_id=None, reason=None, before=None, after=None):
        return AuditEvent(
            event_id=self.attempt_id, occurred_at=self.now, event_type=event_type,
            tenant_id=self.actor.tenant_id, actor_id=self.actor.user_id, actor_role=self.actor.role.value,
            resource_type="R03" if self.operation in {"P-10", "P-11"} else "R04",
            resource_id=resource_id, action=self.operation, outcome=outcome, reason_code=reason,
            policy_version=self.policy_version, reference=None, before_reference=before,
            after_reference=after, coi_result=None,
        )

    def denial(self, reason):
        if self.decision is not None and self.rejection is not None:
            return replace(self.decision, event_id=self.attempt_id, action=self.operation)
        return self.event("cohort.access_denied", AuditOutcome.DENIED,
                          reason=self.rejection.code if self.rejection is not None else reason)

    def gap(self, _):
        _LOGGER.warning("Cohort staff audit gap for attempt %s", self.attempt_id)


@dataclass(frozen=True)
class _Effect:
    kind: str
    resource: dict
    event_type: str
    receipt_key: tuple | None = None
    receipt: tuple | None = None
    previous: dict | None = None
    replay: bool = False


class _CohortStaffHandler:
    def __init__(self, access, clock, store, replay_ttl, reason_codes):
        self.access = access
        self.clock = clock
        self.store = store
        self.replay_ttl = replay_ttl
        self.reason_codes = reason_codes

    def __call__(self, method, path, headers, body=None):
        headers = self.access.normalize_headers(headers)
        if headers is None or type(path) is not str or type(method) is not str:
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        match = fullmatch(_COLLECTION, route)
        if match:
            operation = _OPERATIONS.get((method, match[2]))
            allowed = "GET, POST"
        else:
            match = fullmatch(_REVOKE, route)
            operation = "P-14" if match and method == "POST" else None
            allowed = "POST"
        if match is None:
            return _problem("not_found", headers)
        if operation is None:
            status, problem_headers, problem = _problem("method_not_allowed", headers)
            return status, {**problem_headers, "Allow": allowed}, problem
        if method == "GET" and body is not None:
            return _problem("malformed_request", headers)
        if type(body) is dict:
            body = {key: (value.copy() if type(value) is dict else value)
                    for key, value in body.items()}

        try:
            with self.access.session(headers, unsafe=method == "POST") as (actor, problem):
                if actor is None:
                    return _problem(problem, headers)
                attempt = _Attempt(actor, operation, _uuid(match[1]), str(uuid4()), self.clock(),
                                   self.access.policy_version)
                if problem:
                    return self._deny(attempt, headers, _Rejected(problem))
                if method == "GET":
                    return self._list(attempt, headers, query)
                return self._mutate(attempt, headers, query, body)
        except CancelledError:
            raise
        except Exception:
            return _problem("unavailable", headers)

    def _authorize(self, attempt, rows):
        attempt.decision = None
        tenant = attempt.actor.tenant_id
        assignment = None
        cohort_id = attempt.identifier
        if attempt.operation == "P-14":
            assignment = rows.get(tenant, "assignment", attempt.identifier)
            cohort_id = assignment["cohort_id"] if assignment is not None else None
        cohort = rows.cohort(tenant, cohort_id)
        if cohort is None:
            raise _Rejected("not_found")
        owns = attempt.operation == "P-12" and next(rows.collection(
            tenant, "assignment", cohort_id, owner=attempt.actor.user_id, limit=1,
        ), None) is not None
        scope, problem = self.access.authorize(
            attempt.actor, attempt.operation, cohort, rows, lambda: attempt.refresh_time(self.clock),
            attempt.record,
            owns_assignment=owns,
        )
        if problem:
            raise _Rejected(problem)
        return cohort, scope, assignment

    def _meta(self, attempt):
        return {"privacy_level": "L2", "synthetic": True, "request_id": attempt.attempt_id,
                "policy_version": self.access.policy_version}

    def _deny(self, attempt, headers, failure):
        attempt.rejection = failure
        result = self.store.program_store.run(
            attempt.actor, attempt.operation, attempt.attempt_id,
            authorize=lambda tx: False, mutate=None, success_event=None, verify_publication=None,
            denial_event=attempt.denial, gap=attempt.gap,
        )
        if result.get("code") == "audit_gap":
            return _problem("unavailable", headers, attempt_id=attempt.attempt_id)
        return _problem(failure.code, headers, failure.errors, attempt_id=attempt.attempt_id)

    def _list(self, attempt, headers, query):
        try:
            with self.store.read() as rows:
                cohort, scope, _ = self._authorize(attempt, rows)
                try:
                    limit, _, cursor = _parse_query(query, {"cursor", "limit"})
                    binding = (attempt.actor.tenant_id, attempt.actor.user_id, attempt.actor.session_id,
                               attempt.actor.auth_epoch, attempt.actor.role.value, attempt.operation,
                               cohort["program_id"], cohort["id"], scope)
                    after = _read_cursor(self.store.digest_key, binding, cursor) if cursor is not None else ""
                except KeyError:
                    raise _Rejected("unknown_parameter") from None
                except ValueError:
                    raise _Rejected("malformed_request") from None

                kind = "group" if attempt.operation == "P-10" else "assignment"
                owner = attempt.actor.user_id if scope == "own" else None
                selected = [_project(row, kind) for row in rows.collection(
                    attempt.actor.tenant_id, kind, cohort["id"], owner=owner, after=after, limit=limit + 1,
                )]
                if self._authorize(attempt, rows)[:2] != (cohort, scope):
                    raise _Rejected("not_found")
                return _page(selected, limit=limit, key=self.store.digest_key,
                             binding=binding, meta=self._meta(attempt))
        except _Rejected as failure:
            return self._deny(attempt, headers, failure)
        except CancelledError:
            raise
        except Exception:
            return self._deny(attempt, headers, _Rejected("unavailable"))

    def _digest(self, value):
        encoded = dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
        return digest(self.store.digest_key, encoded, "sha256")

    def _conflict(self, rows, tenant, kind, row, *, excluding=None):
        for existing in rows.collection(tenant, kind, row["cohort_id"]):
            if existing["id"] == excluding:
                continue
            if (existing["group_code"] == row["group_code"] if kind == "group"
                    else _overlaps(existing, row)):
                return True
        return False

    def _eligible(self, attempt, cohort, row):
        if not self.access.staff_eligible(attempt.actor.tenant_id, row["user_id"], row["duty"], cohort):
            raise _Rejected("not_found")

    def _creation(self, tx, rows, attempt, cohort, headers, body):
        tenant, cohort_id = attempt.actor.tenant_id, cohort["id"]
        kind = "group" if attempt.operation == "P-11" else "assignment"
        values = _group_input(body) if kind == "group" else _assignment_input(body, self.store.duties)
        if kind == "assignment":
            if values["duty"] == "reviewer" and values["user_id"] == attempt.actor.user_id:
                raise _Rejected("separation_of_duties")
        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            raise _Rejected("malformed_request")
        target = f"/api/v1/cohorts/{cohort_id}/" + ("groups" if kind == "group" else "staff-assignments")
        payload_digest = self._digest(["POST", target, values])
        receipt_key = (tenant, attempt.actor.user_id, attempt.operation, cohort_id, self._digest(key))
        receipt = tx.get_replay(receipt_key)
        if receipt is not None:
            prior_digest, identifier, expiry = receipt
            if prior_digest is None:
                raise _Rejected("state_conflict")
            if (type(prior_digest) is not bytes or len(prior_digest) != 32 or identifier is None
                    or _uuid(identifier) != identifier or expiry.utcoffset() is None):
                raise _Rejected("unavailable")
            if attempt.now >= expiry:
                raise _Rejected("state_conflict", expired=(receipt_key, expiry))
            if not compare_digest(prior_digest, payload_digest):
                raise _Rejected("idempotency_key_reused")
            row = rows.get(tenant, kind, identifier)
            if (row is None or row["cohort_id"] != cohort_id
                    or any(row[field] != value for field, value in values.items())):
                raise _Rejected("not_found")
            event = "group.create_replayed" if kind == "group" else "assignment.grant_replayed"
            return _Effect(kind, row, event, receipt_key, receipt, replay=True)

        if kind == "assignment":
            self._eligible(attempt, cohort, values)
        row = {**values, "id": str(uuid4()), "cohort_id": cohort_id}
        if kind == "assignment":
            row.update(revoked_at=None, version=1)
        if self._conflict(rows, tenant, kind, row):
            raise _Rejected("state_conflict")
        receipt = payload_digest, row["id"], attempt.now + self.replay_ttl
        event = "group.created" if kind == "group" else "assignment.granted"
        return _Effect(kind, row, event, receipt_key, receipt)

    def _revocation(self, assignment, attempt, headers, body):
        reason = _reason(body, self.reason_codes)
        if not headers.get("if-match"):
            raise _Rejected("precondition_required")
        if headers["if-match"].strip() != _etag(assignment):
            raise _Rejected("precondition_failed")
        if assignment["revoked_at"] is not None:
            raise _Rejected("state_conflict")
        row = {**assignment, "revoked_at": utc_text(attempt.now),
               "version": assignment["version"] + 1, "revocation_reason": reason}
        return _Effect("assignment", row, "assignment.revoked", previous=assignment)

    def _mutate(self, attempt, headers, query, body):
        effect = response = cohort = None
        tenant = attempt.actor.tenant_id

        def authorize(tx):
            nonlocal effect, cohort
            try:
                rows = CohortStaffRows(tx.sql, self.store.duties)
                cohort, _, assignment = self._authorize(attempt, rows)
                if query:
                    raise _Rejected("unknown_parameter")
                if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                    raise _Rejected("unsupported_media_type")
                if attempt.operation == "P-14":
                    effect = self._revocation(assignment, attempt, headers, body)
                else:
                    effect = self._creation(tx, rows, attempt, cohort, headers, body)
            except _Rejected as failure:
                attempt.rejection = failure
                return False
            return True

        def mutate(tx):
            rows = CohortStaffRows(tx.sql, self.store.duties)
            if effect.previous is not None:
                rows.replace_assignment(tenant, effect.previous, effect.resource)
            elif not effect.replay:
                rows.insert(tenant, effect.kind, effect.resource)
                rows.insert_receipt(effect.receipt_key, *effect.receipt)

        def success_event():
            resource = effect.resource
            reason = before = after = None
            if effect.previous is not None:
                reason = resource["revocation_reason"]["code"]
                before = f'{resource["id"]}:{effect.previous["version"]}'
            if effect.kind == "assignment":
                after = f'{resource["id"]}:{resource["version"]}'
            return attempt.event(effect.event_type, AuditOutcome.SUCCEEDED,
                                 resource_id=resource["id"], reason=reason, before=before, after=after)

        # M12 computes the detail digest before inserting the event and asks for
        # the same detail to append it. Keep the event timestamp immutable.
        event = None

        def stable_event():
            nonlocal event
            if event is None:
                event = success_event()
            return event

        def verify(tx):
            nonlocal response
            pending = (effect.resource["id"] if effect.kind == "assignment"
                       and effect.previous is None and not effect.replay else None)
            rows = CohortStaffRows(tx.sql, self.store.duties, prior_assignment=effect.previous,
                                   pending_assignment=pending)
            try:
                row = effect.resource
                if rows.get(tenant, effect.kind, row["id"]) != row:
                    raise _Rejected("unavailable")
                current_cohort, _, _ = self._authorize(attempt, rows)
                if current_cohort != cohort:
                    raise _Rejected("not_found")
                if effect.kind == "assignment" and effect.previous is None and not effect.replay:
                    self._eligible(attempt, cohort, row)
                    # An external account/role provider may have changed the
                    # acting session while resolving the target's eligibility.
                    if self._authorize(attempt, rows)[0] != cohort:
                        raise _Rejected("not_found")
                if effect.receipt_key is not None and tx.get_replay(effect.receipt_key) != effect.receipt:
                    raise _Rejected("state_conflict")
                if effect.replay and attempt.now >= effect.receipt[2]:
                    raise _Rejected("state_conflict", expired=(effect.receipt_key, effect.receipt[2]))
                if not effect.replay and effect.previous is None and self._conflict(
                    rows, tenant, effect.kind, row, excluding=row["id"],
                ):
                    raise _Rejected("state_conflict")
                response_headers = dict(_JSON)
                payload = _project(row, effect.kind)
                if effect.kind == "assignment":
                    response_headers["ETag"] = _etag(row)
                else:
                    payload["meta"] = self._meta(attempt)
                if effect.replay:
                    response_headers["Idempotent-Replayed"] = "true"
                response = (200 if effect.previous is not None else 201), response_headers, payload
            except _Rejected as failure:
                attempt.rejection = failure
                raise

        result = self.store.program_store.run(
            attempt.actor, attempt.operation, attempt.attempt_id,
            authorize=authorize, mutate=mutate, success_event=stable_event,
            verify_publication=verify, denial_event=attempt.denial, gap=attempt.gap,
        )
        if result["outcome"] == AuditOutcome.SUCCEEDED.value and response is not None:
            return response
        failure = attempt.rejection
        if result.get("code") != "audit_gap" and failure is not None:
            if failure.expired is not None:
                self.store.program_store.expire(attempt.actor, *failure.expired)
            return _problem(failure.code, headers, failure.errors, attempt_id=attempt.attempt_id)
        return _problem("unavailable", headers, attempt_id=attempt.attempt_id)


def create_cohort_staff_handler(*, access, clock, store, replay_ttl, reason_codes=("admin_revoke",)):
    """Bind P-10 through P-14 to one authoritative synthetic SQLite store."""
    if not isinstance(replay_ttl, timedelta) or replay_ttl <= timedelta(0):
        raise ValueError("Local replay TTL must be positive")
    reason_codes = frozenset(reason_codes)
    if not reason_codes or any(type(code) is not str or not fullmatch(
        r"[A-Za-z0-9_.-]{1,80}", code,
    ) for code in reason_codes):
        raise ValueError("Expected printable synthetic reason codes")
    return _CohortStaffHandler(access, clock, store, replay_ttl, reason_codes)
