"""Local synthetic L2 HTTP adapter for W04-03 P-10 through P-14."""

from datetime import datetime, timedelta, timezone
from hmac import compare_digest, digest
from json import dumps
from re import fullmatch
from secrets import token_bytes
from threading import Lock
from urllib.parse import parse_qsl
from uuid import uuid4

from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .program_create_http import _Replay, _problem, _record_event, _uuid, _valid_text


_COLLECTION = r"/api/v1/cohorts/([^/]+)/(groups|staff-assignments)"
_REVOKE = r"/api/v1/staff-assignments/([^/]+)/revoke"
_OPERATIONS = {
    ("GET", "groups"): "P-10",
    ("POST", "groups"): "P-11",
    ("GET", "staff-assignments"): "P-12",
    ("POST", "staff-assignments"): "P-13",
}
_GROUP_FIELDS = ("id", "cohort_id", "group_code")
_STAFF_FIELDS = ("id", "user_id", "cohort_id", "duty", "valid_from", "valid_to",
                 "revoked_at", "version")
_DUTIES = frozenset({"trainer", "me", "reviewer", "assessor", "manager"})
_JSON = {"Content-Type": "application/json", "Cache-Control": "no-store"}


def _timestamp(value):
    if isinstance(value, str) and fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value
    ):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return None


def _utc_text(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _group_input(body):
    if isinstance(body, dict) and body.keys() == {"group_code"}:
        code = body["group_code"]
        if _valid_text(code, 40, True) is None:
            return {"group_code": code}
    return None


def _assignment_input(body):
    required = {"user_id", "duty", "valid_from"}
    if not isinstance(body, dict) or not required <= body.keys() <= required | {"valid_to"}:
        return None
    user = _uuid(body["user_id"])
    duty = body["duty"]
    start = _timestamp(body["valid_from"])
    end = _timestamp(body.get("valid_to"))
    if (user is None or not isinstance(duty, str) or duty not in _DUTIES or start is None
            or ("valid_to" in body and (end is None or end <= start))):
        return None
    return {"user_id": user, "duty": duty, "valid_from": _utc_text(start),
            "valid_to": _utc_text(end) if end is not None else None}


def _reason(body, reason_codes):
    if not isinstance(body, dict) or body.keys() != {"reason"}:
        return None
    reason = body["reason"]
    if (not isinstance(reason, dict) or not {"code"} <= reason.keys() <= {"code", "note"}
            or not isinstance(reason["code"], str) or reason["code"] not in reason_codes):
        return None
    if "note" in reason and _valid_text(reason["note"], 1000, False):
        return None
    return dict(reason)


def _etag(row):
    return f'"{row["id"]}:{row["version"]}"'


def _project(row, fields):
    return {name: row[name] for name in fields if name in row}


def _overlaps(row, values):
    if (row["revoked_at"] is not None or row["user_id"] != values["user_id"]
            or row["duty"] != values["duty"]):
        return False
    start, end = _timestamp(values["valid_from"]), _timestamp(values["valid_to"])
    existing_start, existing_end = _timestamp(row["valid_from"]), _timestamp(row["valid_to"])
    return ((existing_end is None or start < existing_end)
            and (end is None or existing_start < end))


class _CohortStaffHandler:
    def __init__(self, access, clock, cohorts, groups, assignments, resolve_staff, record_audit,
                 replay_ttl, reason_codes):
        self.access = access
        self.clock = clock
        self.cohorts = cohorts
        self.groups = groups
        self.staff = assignments
        self.resolve_staff = resolve_staff
        self.record_audit = record_audit
        self.replay_ttl = replay_ttl
        self.reason_codes = reason_codes
        self.lock = Lock()
        self.key = token_bytes(32)
        self.replays = {}

    def __call__(self, method, path, headers, body=None):
        headers = self.access.normalize_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        match = fullmatch(_COLLECTION, route)
        if match:
            operation = _OPERATIONS.get((method, match[2]))
        else:
            match = fullmatch(_REVOKE, route)
            operation = "P-14" if match and method == "POST" else None
        if operation is None:
            return _problem("not_found", headers)

        with self.access.session(headers, unsafe=method == "POST") as (actor, problem):
            if problem:
                return _problem(problem, headers)
            with self.lock:
                return self._dispatch(actor, operation, _uuid(match[1]), headers, body, query)

    def assignments(self, *, tenant_id, user_id, as_of):
        """Implement the M02 read port while the request owns the fixture lock."""
        for (tenant, _), row in self.staff.items():
            if tenant != tenant_id or row["user_id"] != user_id:
                continue
            cohort = self.cohorts.get((tenant, row["cohort_id"]))
            if cohort is not None:
                yield StaffAssignmentView(
                    tenant, user_id, cohort["program_id"], row["cohort_id"], row["duty"],
                    _timestamp(row["valid_from"]), _timestamp(row.get("valid_to")),
                    _timestamp(row.get("revoked_at")),
                )

    def _dispatch(self, actor, operation, identifier, headers, body, query):
        now = self.clock()
        tenant = actor.tenant_id
        assignment = self.staff.get((tenant, identifier)) if operation == "P-14" else None
        cohort_id = assignment["cohort_id"] if assignment is not None else identifier
        cohort = self.cohorts.get((tenant, cohort_id))
        if cohort is None or (operation == "P-14" and assignment is None):
            return self._reject(actor, operation, now, headers, "not_found")

        owns_assignment = operation == "P-12" and any(
            row["user_id"] == actor.user_id
            for row in self._cohort_rows(self.staff, tenant, cohort_id)
        )
        own_only, problem = self.access.authorize(
            actor, operation, cohort, self, now, owns_assignment=owns_assignment
        )
        if problem:
            return _problem(problem, headers)
        if operation in {"P-10", "P-12"}:
            return self._list(actor, operation, cohort_id, own_only, headers, query, now)
        if query:
            return self._reject(actor, operation, now, headers, "unknown_parameter")
        if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            return self._reject(actor, operation, now, headers, "unsupported_media_type")
        if operation == "P-14":
            return self._revoke(actor, now, headers, body, assignment)
        return self._create(actor, operation, cohort_id, now, headers, body)

    def _meta(self):
        return {"privacy_level": "L2", "synthetic": True, "request_id": str(uuid4()),
                "policy_version": self.access.policy_version}

    def _digest(self, value):
        encoded = dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
        return digest(self.key, encoded, "sha256")

    def _cohort_rows(self, store, tenant, cohort_id):
        return (row for (owner_tenant, _), row in store.items()
                if owner_tenant == tenant and row["cohort_id"] == cohort_id)

    def _list(self, actor, operation, cohort_id, own_only, headers, query, now):
        binding = (actor.tenant_id, actor.session_id, actor.auth_epoch, operation, cohort_id)
        try:
            pairs = parse_qsl(query, strict_parsing=True, keep_blank_values=True, max_num_fields=2)
            params = dict(pairs)
            if len(params) != len(pairs) or params.keys() - {"cursor", "limit"}:
                raise ValueError
            limit = int(params.get("limit", "50"))
            if not 1 <= limit <= 200:
                raise ValueError
            after = ""
            if "cursor" in params:
                after, _, signature = params["cursor"].partition(".")
                expected = self._digest([binding, after]).hex()
                if _uuid(after) != after or not signature.isascii() or not compare_digest(
                        expected, signature):
                    raise ValueError
        except ValueError:
            return self._reject(actor, operation, now, headers, "malformed_request")

        groups = operation == "P-10"
        store, fields = (self.groups, _GROUP_FIELDS) if groups else (self.staff, _STAFF_FIELDS)
        rows = self._cohort_rows(store, actor.tenant_id, cohort_id)
        selected = sorted(
            (row for row in rows if row["id"] > after
             and (not own_only or row["user_id"] == actor.user_id)),
            key=lambda row: row["id"],
        )[:limit + 1]
        cursor = None
        if len(selected) > limit:
            last_id = selected[limit - 1]["id"]
            cursor = f"{last_id}.{self._digest([binding, last_id]).hex()}"
        return 200, dict(_JSON), {
            "data": [_project(row, fields) for row in selected[:limit]],
            "page": {"next_cursor": cursor, "has_more": cursor is not None},
            "meta": self._meta(),
        }

    def _event(self, actor, operation, now, event_type, outcome, *, resource_id=None, reason=None):
        return AuditEvent(
            event_id=str(uuid4()), occurred_at=now, event_type=event_type,
            tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value,
            resource_type="R03" if operation in {"P-10", "P-11"} else "R04",
            resource_id=resource_id, action=operation, outcome=outcome, reason_code=reason,
            policy_version=self.access.policy_version, reference=None, before_reference=None,
            after_reference=None, coi_result=None,
        )

    def _reject(self, actor, operation, now, headers, code):
        event = self._event(actor, operation, now, "cohort.access_denied", AuditOutcome.DENIED,
                            reason=code)
        if not _record_event(self.record_audit, event):
            code = "unavailable"
        return _problem(code, headers)

    def _create(self, actor, operation, cohort_id, now, headers, body):
        groups = operation == "P-11"
        values = _group_input(body) if groups else _assignment_input(body)
        if values is None:
            return self._reject(actor, operation, now, headers, "validation_failed")
        if not groups:
            if values["duty"] == "reviewer" and values["user_id"] == actor.user_id:
                return self._reject(actor, operation, now, headers, "separation_of_duties")
            try:
                identity = self.resolve_staff(actor.tenant_id, values["user_id"])
                eligible = self.access.is_staff(identity, actor.tenant_id, values["user_id"])
            except Exception:
                return self._reject(actor, operation, now, headers, "unavailable")
            if not eligible:
                return self._reject(actor, operation, now, headers, "not_found")

        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            return self._reject(actor, operation, now, headers, "malformed_request")
        replay_key = (actor.tenant_id, actor.user_id, operation, cohort_id, self._digest(key))
        payload_digest = self._digest(values)
        store = self.groups if groups else self.staff
        replay = self.replays.get(replay_key)
        if replay is not None:
            if not replay.request_digest or now >= replay.expires_at:
                self.replays[replay_key] = _Replay(b"", "", replay.expires_at)
                return self._reject(actor, operation, now, headers, "state_conflict")
            if not compare_digest(replay.request_digest, payload_digest):
                return self._reject(actor, operation, now, headers, "idempotency_key_reused")
            row = store.get((actor.tenant_id, replay.resource_id))
            if row is None or row["cohort_id"] != cohort_id:
                return self._reject(actor, operation, now, headers, "not_found")
            return self._created(row, groups, replayed=True)

        rows = self._cohort_rows(store, actor.tenant_id, cohort_id)
        conflict = (any(row["group_code"] == values["group_code"] for row in rows) if groups
                    else any(_overlaps(row, values) for row in rows))
        if conflict:
            return self._reject(actor, operation, now, headers, "state_conflict")

        row = {**values, "id": str(uuid4()), "cohort_id": cohort_id}
        if not groups:
            row.update(revoked_at=None, version=1)
        receipt = _Replay(payload_digest, row["id"], now + self.replay_ttl)
        event = self._event(actor, operation, now,
                            "group.created" if groups else "assignment.granted",
                            AuditOutcome.SUCCEEDED, resource_id=row["id"])
        if not _record_event(self.record_audit, event):
            return _problem("unavailable", headers)
        store[actor.tenant_id, row["id"]] = row
        self.replays[replay_key] = receipt
        return self._created(row, groups)

    def _created(self, row, groups, *, replayed=False):
        headers = dict(_JSON)
        body = _project(row, _GROUP_FIELDS if groups else _STAFF_FIELDS)
        if groups:
            body["meta"] = self._meta()
        else:
            headers["ETag"] = _etag(row)
        if replayed:
            headers["Idempotent-Replayed"] = "true"
        return 201, headers, body

    def _revoke(self, actor, now, headers, body, assignment):
        reason = _reason(body, self.reason_codes)
        if reason is None:
            return self._reject(actor, "P-14", now, headers, "validation_failed")
        if not headers.get("if-match"):
            return self._reject(actor, "P-14", now, headers, "precondition_required")
        if headers["if-match"].strip() != _etag(assignment):
            return self._reject(actor, "P-14", now, headers, "precondition_failed")
        if assignment["revoked_at"] is not None:
            return self._reject(actor, "P-14", now, headers, "state_conflict")

        updated = {**assignment, "revoked_at": _utc_text(now),
                   "version": assignment["version"] + 1, "revocation_reason": reason}
        event = self._event(actor, "P-14", now, "assignment.revoked", AuditOutcome.SUCCEEDED,
                            resource_id=updated["id"], reason=reason["code"])
        if not _record_event(self.record_audit, event):
            return _problem("unavailable", headers)
        self.staff[actor.tenant_id, updated["id"]] = updated
        return 200, {**_JSON, "ETag": _etag(updated)}, _project(updated, _STAFF_FIELDS)


def create_cohort_staff_handler(*, access, clock, cohorts, groups, staff_assignments,
                                resolve_staff, record_audit, replay_ttl,
                                reason_codes=("admin_revoke",)):
    """Bind caller-owned L2 fixture dictionaries keyed by (tenant, resource ID).

    Use one handler per fixture store. Active fixture writes go through this
    adapter. The reason catalogue and replay lifetime are local fixture settings.
    """
    if not isinstance(replay_ttl, timedelta) or replay_ttl <= timedelta(0):
        raise ValueError("Local replay TTL must be positive")
    reason_codes = frozenset(reason_codes)
    if not reason_codes or any(not isinstance(code, str) or not fullmatch(
            r"[A-Za-z0-9_.-]{1,80}", code) for code in reason_codes):
        raise ValueError("Expected printable synthetic reason codes")
    return _CohortStaffHandler(
        access, clock, cohorts, groups, staff_assignments, resolve_staff, record_audit,
        replay_ttl, reason_codes,
    )
