"""Local synthetic HTTP binding for scoped grant decisions and TEACH reads."""

from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from json import dumps, loads
from re import fullmatch
from threading import Lock
from urllib.parse import parse_qs
from uuid import uuid4

from qisha.modules.m01.contracts import RequestProof, Role, SessionCheck
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .authority import AuthorityScope, IndependentAuthority, authority_is_current
from .grant_ledger import GrantLedger
from .policy import (
    Action, CANONICAL_BUNDLE, Decision, FeatureFlags, Grant, GrantScope,
    GrantStatus, GrantType, Principal, ReasonCode, Resource, GRANT_CAPABILITIES,
    authorize, review_grant,
)
from .ports import StaffAssignmentView
from .recovery_http import _json, _normalized_headers, _problem, _reason, _session_id, _uuid


_GRANTS = "/api/v1/grants"
_GRANT_ROUTE = _GRANTS + r"/([^/]+)(?:/(approve|reject|revoke))?"
_RESULTS_ROUTE = r"/api/v1/calculation-runs/([^/]+)/individual-results"
_SCOPE_KEYS = ("program_id", "cohort_id", "group_id")
_TEACH = GrantType.TEACH
_PURPOSE = GRANT_CAPABILITIES[_TEACH].purpose_code
_REQUESTABLE_GRANTS = {
    grant_type.name: grant_type for grant_type in GRANT_CAPABILITIES
    if grant_type is not GrantType.SENSITIVE_ROLE
}
_FLAGS = FeatureFlags(nlp_enabled=False, l3_enabled=False, export_enabled=False)
_PENDING = {GrantStatus.AWAITING_DECISION, GrantStatus.PENDING_APPROVER}


def _scope(data):
    if not isinstance(data, dict) or set(data) - set(_SCOPE_KEYS):
        return None
    if "program_id" not in data or ("group_id" in data and "cohort_id" not in data):
        return None
    result = {key: _uuid(value) for key, value in data.items()}
    return (result["program_id"], result.get("cohort_id"), result.get("group_id")) if all(
        result.values()
    ) else None


def _scope_fields(scope):
    return {key: value for key, value in zip(_SCOPE_KEYS, scope) if value is not None}


def _covers(parent, child):
    return all(bound is None or bound == value for bound, value in zip(parent, child))


def _utc(value):
    if not isinstance(value, str) or fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z", value
    ) is None:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except ValueError:
        return None


def _meta():
    return {"synthetic": True, "privacy_level": "L2", "request_id": str(uuid4()),
            "policy_version": CANONICAL_BUNDLE.version}


def _response_list(rows):
    return _json(200, {"data": rows, "page": {"has_more": False}, "meta": _meta()})


def _tag(row, state):
    return f'"{row["id"]}:{row["version"]}:{state.value}"'


def _grant_payload(row, state):
    grant_type = GrantType(row["grant_type"])
    return {
        "id": row["id"], "grant_type": grant_type.name, "grantee_user_id": row["grantee_id"],
        "grantee_role": row["grantee_role"], "scope": _scope_fields(loads(row["scope"])),
        "purpose_code": GRANT_CAPABILITIES[grant_type].purpose_code,
        "state": state.name, "requested_by": row["requester_id"],
        "approved_by": row["approved_by"], "audit_ref": row["approval_ref"],
        "valid_from": row["starts_at"].replace("+00:00", "Z"),
        "valid_to": row["ends_at"].replace("+00:00", "Z"), "version": row["version"],
        "meta": _meta(),
    }


def _request_response(row, state, *, replayed=False):
    status = 202 if state is GrantStatus.PENDING_APPROVER else 201
    headers = {"Idempotent-Replayed": "true"} if replayed else {}
    return _json(status, _grant_payload(row, state), **headers)


def _policy_grant(row, status):
    program, cohort, group = loads(row["scope"])
    grant_type = GrantType(row["grant_type"])
    return Grant(
        grant_id=row["id"], tenant_id=row["tenant_id"], grant_type=grant_type,
        grantee_user_id=row["grantee_id"], grantee_role=Role(row["grantee_role"]),
        requested_by=row["requester_id"], requester_role=Role.ORG_ADMIN,
        approved_by=row["approved_by"], purpose_code=GRANT_CAPABILITIES[grant_type].purpose_code,
        evidence_ref=row["request_ref"],
        valid_from=datetime.fromisoformat(row["starts_at"]),
        valid_to=datetime.fromisoformat(row["ends_at"]), status=status,
        audit_ref=row["approval_ref"], scope=GrantScope(
            frozenset({program}), frozenset({cohort} if cohort else ()),
            frozenset({group} if group else ()),
        ),
    )


def _staff_assignments(source, *, tenant_id, user_id, as_of):
    """Read and validate the current assignment facts for one subject."""
    reader = getattr(source, "assignments", None)
    rows = reader(tenant_id=tenant_id, user_id=user_id, as_of=as_of) if callable(reader) else source
    scoped = []
    for row in rows:
        if not isinstance(row, StaffAssignmentView):
            raise ValueError("Invalid staff assignment evidence")
        if (row.tenant_id, row.user_id) != (tenant_id, user_id):
            continue
        times = (row.valid_from, row.valid_until, row.revoked_at)
        if row.valid_from is None or any(
            value is not None and (not isinstance(value, datetime) or value.utcoffset() is None)
            for value in times
        ):
            raise ValueError("Invalid staff assignment time")
        scoped.append(row)
    return tuple(scoped)


class _GrantHandler:
    def __init__(self, *, sessions, clock, identities, tenant_data_levels, staff_assignments,
                 current_authority, current_revocation_authority, calculation_runs,
                 reason_codes, run_audited, record_audit):
        self._sessions = sessions
        self._clock = clock
        self._identities = identities
        self._levels = tenant_data_levels
        self._assignments = staff_assignments
        self._authority = current_authority
        self._revocation_authority = current_revocation_authority
        self._runs = calculation_runs
        self._reason_codes = frozenset(reason_codes)
        self._ledger = GrantLedger(run_audited, record_audit)
        self._lock = Lock()

    def close(self):
        with self._lock:
            self._ledger.close()

    def assignments(self, *, tenant_id, user_id, as_of):
        """Current server-side staff facts for the M02 policy port."""
        return _staff_assignments(self._assignments, tenant_id=tenant_id, user_id=user_id, as_of=as_of)

    def __call__(self, method, path, headers, body=None):
        headers = _normalized_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        grant_route = fullmatch(_GRANT_ROUTE, route)
        results = fullmatch(_RESULTS_ROUTE, route)
        is_collection = route == _GRANTS and method in ("GET", "POST")
        is_grant = grant_route and (
            (method == "GET" and grant_route[2] is None)
            or (method == "POST" and grant_route[2] is not None)
        )
        is_results = results and method == "GET"
        if not (is_collection or is_grant or is_results):
            return _problem("not_found", headers)
        if query and not (is_collection and method == "GET"):
            return _problem("unknown_parameter", headers)

        sid = _session_id(headers.get("cookie", ""))
        with self._lock, self._sessions.credential_change():
            identity = self._sessions.current(sid, allow_scoped=True)
            if identity is None:
                return _problem("unauthenticated", headers)
            actor = Principal(identity.tenant_id, identity.user_id, identity.role, sid,
                              identity.auth_epoch)
            now = self._clock()
            if self._levels.get(actor.tenant_id) != "L2":
                return self._deny("not_found", headers, actor, now)
            if method == "POST":
                proof = RequestProof(headers.get("x-csrf-token"), headers.get("origin"),
                                     headers.get("referer"), headers.get("sec-fetch-site"))
                check = self._sessions.check_unsafe(sid, proof, allow_scoped=True)
                if check is not SessionCheck.ALLOWED:
                    code = "csrf_rejected" if check is SessionCheck.CSRF_REJECTED else "unauthenticated"
                    return self._deny(code, headers, actor, now)
            if is_results:
                return self._read_results(_uuid(results[1]), headers, actor, now)
            if is_collection:
                if method == "POST":
                    return self._create(headers, actor, body, now)
                return self._list(headers, actor, query, now)
            return self._existing(_uuid(grant_route[1]), grant_route[2], headers, actor, body, now)

    def _event(self, actor, now, event_type, outcome, resource_id, reason=None, *,
               resource_type="R02", reference=None, after=None):
        return AuditEvent(
            event_id=str(uuid4()), occurred_at=now, event_type=event_type,
            tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value,
            resource_type=resource_type, resource_id=resource_id, action=event_type,
            outcome=outcome, reason_code=reason, policy_version=CANONICAL_BUNDLE.version,
            reference=reference, before_reference=None, after_reference=after, coi_result=None,
        )

    def _deny(self, code, headers, actor, now, *, resource_type="R02", resource_id=None):
        event = self._event(actor, now, "access.denied", AuditOutcome.DENIED, resource_id,
                            reason=code, resource_type=resource_type)
        try:
            self._ledger.record(event)
        except Exception:
            # Uniform hidden-resource responses must not depend on audit details.
            if code != "not_found":
                code = "unavailable"
        return _problem(code, headers)

    def _pdp(self, actor, resource, action, purpose, now, *, grant=None, approval_ref=None):
        if approval_ref is None:
            resolve = None
        else:
            resolve = partial(self._ledger.has_event, event_type="grant.approved", actor=approval_ref)
        events = []
        result = authorize(
            principal=actor, resource=resource, action=action, purpose=purpose, as_of=now,
            features=_FLAGS, assignments=self, assignment_duty="trainer" if resource.resource_type == "R12" else None,
            grant=grant, resolve_audit_reference=resolve, fresh_step_up=False,
            authority_current=None, artifact_parties=frozenset(), eligible_reviewers=frozenset(),
            record_event=events.append, individual=(resource.resource_type == "R12"),
        )
        try:
            for event in events:
                self._ledger.record(event)
        except Exception:
            # A missing denial audit must not distinguish a hidden object.
            if result.decision is not Decision.NOT_FOUND:
                return replace(result, decision=Decision.DENY, reason_code=ReasonCode.AUDIT_UNAVAILABLE,
                               obligations=None)
        return result

    @staticmethod
    def _policy_problem(result, headers):
        if result.decision is Decision.NOT_FOUND:
            return _problem("not_found", headers)
        if result.decision is Decision.REAUTH_REQUIRED:
            return _problem("reauth_required", headers)
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            return _problem("unavailable", headers)
        if result.reason_code is ReasonCode.COI:
            return _problem("separation_of_duties", headers)
        return _problem("forbidden", headers)

    @staticmethod
    def _parties(row):
        return frozenset({row["requester_id"], row["grantee_id"]})

    def _scope_exists(self, tenant, scope, now):
        try:
            return any(owner == tenant and isinstance(run, dict) and run.get("data_level") == "L2"
                       and (run_scope := _scope(run.get("scope"))) is not None and _covers(scope, run_scope)
                       for (owner, _), run in self._runs.items()) or any(
                _covers(scope, (row.program_id, row.cohort_id, row.group_id))
                for owner, user_id in self._identities if owner == tenant
                for row in self.assignments(tenant_id=tenant, user_id=user_id, as_of=now)
            )
        except Exception:
            return False

    def _identity_current(self, identity):
        return self._sessions.has_current_identity(
            identity.tenant_id, identity.user_id, identity.role, identity.auth_epoch, allow_scoped=True,
        )

    def _current_grantee(self, tenant, subject, roles, scope):
        identity = self._identities.get((tenant, subject))
        try:
            if identity is None or (identity.tenant_id, identity.user_id) != (tenant, subject):
                return None
            if (identity.role in roles and self._identity_current(identity)
                    and self._sessions.role_covers(identity, scope)):
                return identity.role
            eligible = []
            for role in roles:
                if role is not identity.role:
                    candidate = replace(identity, role=role)
                    if self._identity_current(candidate) and self._sessions.role_covers(candidate, scope):
                        eligible.append(role)
            return eligible[0] if len(eligible) == 1 else None
        except Exception:
            return None

    def _authorized_reviewer(self, actor, scope, now, *, parties=frozenset(), revoke=False):
        if (scope[1] is None or actor.role is not Role.EXPERT_APPROVER or actor.user_id in parties
                or CANONICAL_BUNDLE.cell(actor.role, "R02", Action.APPROVE) is None):
            return False
        lookup = self._revocation_authority if revoke else self._authority
        try:
            rows = self.assignments(tenant_id=actor.tenant_id, user_id=actor.user_id, as_of=now)
            authority = lookup(actor.tenant_id, actor.user_id)
            if (not isinstance(authority, IndependentAuthority)
                    or not isinstance(authority.scope, AuthorityScope)
                    or type(authority.auth_epoch) is not int):
                return False
            at = self._clock()
            if (rows != self.assignments(tenant_id=actor.tenant_id, user_id=actor.user_id, as_of=at)
                    or authority != lookup(actor.tenant_id, actor.user_id)):
                return False
            if not self._identity_current(actor) or not self._sessions.role_covers(actor, scope):
                return False
            now = self._clock()
            # Missing assignment levels cannot widen a reviewer's delegation.
            assigned = any(row.duty == "reviewer"
                           and (row.program_id, row.cohort_id, row.group_id) == tuple(scope)
                           and row.valid_from <= now
                           and (row.valid_until is None or now < row.valid_until)
                           and (row.revoked_at is None or now < row.revoked_at)
                           for row in rows)
            return assigned and authority_is_current(
                authority=authority, tenant_id=actor.tenant_id, user_id=actor.user_id,
                role=actor.role, scope_ref=next(value for value in reversed(scope) if value is not None),
                auth_epoch=actor.auth_epoch, as_of=now, forbidden_persons=parties,
            )
        except Exception:
            return False

    def _pending_state(self, tenant, scope, parties, now):
        try:
            eligible = any(
                owner == tenant and (identity.tenant_id, identity.user_id) == (tenant, user_id)
                and self._authorized_reviewer(replace(identity, role=Role.EXPERT_APPROVER),
                                              scope, now, parties=parties)
                for (owner, user_id), identity in self._identities.items()
            )
        except Exception:
            eligible = False
        return GrantStatus.AWAITING_DECISION if eligible else GrantStatus.PENDING_APPROVER

    def _state(self, row, now):
        state = GrantStatus(row["state"])
        if state in (GrantStatus.REJECTED, GrantStatus.REVOKED):
            return state
        if now >= datetime.fromisoformat(row["ends_at"]):
            return GrantStatus.EXPIRED
        if state in _PENDING:
            return self._pending_state(row["tenant_id"], tuple(loads(row["scope"])), self._parties(row), now)
        return state

    def _escalation(self, actor, now, grant_id, request_ref):
        return self._event(actor, now, "escalation.raised", AuditOutcome.SUCCEEDED, grant_id,
                           "pending_approver", reference=request_ref,
                           after=GrantStatus.PENDING_APPROVER.value)

    def _record_projection(self, row, state, headers, actor, now, *, replay_guard=None):
        # Keep the last observed review state with its audit. The handler lock
        # serializes observations, and the ETag already includes the live state.
        changed = state in _PENDING and row["state"] != state.value
        if not changed and replay_guard is None:
            return None

        events = []
        if changed and state is GrantStatus.PENDING_APPROVER:
            events.append(self._escalation(actor, now, row["id"], row["request_ref"]))
        elif changed:
            events.append(self._event(actor, now, "grant.review_available", AuditOutcome.SUCCEEDED,
                                      row["id"], reference=row["request_ref"], after=state.value))
        if replay_guard is not None:
            events.append(self._event(actor, now, "grant.replayed", AuditOutcome.SUCCEEDED,
                                      row["id"], reference=row["request_ref"], after=state.value))

        def sync_state(sql):
            if changed:
                sql.execute("UPDATE grant_requests SET state = ? WHERE tenant_id = ? AND id = ?",
                            (state.value, row["tenant_id"], row["id"]))

        def current_projection():
            at = self._clock()
            return (self._levels.get(actor.tenant_id) == "L2"
                    and self._state(row, at) is state
                    and self._viewer_current(actor, row, self._clock())
                    and at < datetime.fromisoformat(row["ends_at"]))

        return self._write(events[0], sync_state, headers, actor, now,
                           guard=replay_guard or current_projection, related_events=events[1:])

    def _write(self, event, mutate, headers, actor, now, *, guard, related_events=()):
        result = self._ledger.write(
            event, authorize=guard, mutate=mutate, related_events=related_events,
            verify_after_audit=guard,
            denied_event=lambda reason: self._event(
                actor, now, "access.denied", AuditOutcome.DENIED, event.resource_id, reason,
                resource_type=event.resource_type,
            ),
        )
        if result["outcome"] == AuditOutcome.SUCCEEDED.value:
            return None
        code = "forbidden" if result.get("reason_code") == "authorization_denied" else "unavailable"
        return _problem(code, headers)

    def _create(self, headers, actor, body, now):
        probe = Resource(actor.tenant_id, "R02", None, None, None, None, "pending", "L2")
        decision = self._pdp(actor, probe, Action.CREATE, "grant_request", now)
        if decision.decision is not Decision.PERMIT:
            return self._policy_problem(decision, headers)
        if not decision.obligations.request_only or not self._sessions.role_covers(actor):
            return self._deny("forbidden", headers, actor, now)

        fields = {"grant_type", "grantee_user_id", "scope", "valid_from", "valid_to", "reason"}
        if not isinstance(body, dict) or set(body) != fields or not isinstance(body["grant_type"], str):
            return self._deny("validation_failed", headers, actor, now)
        if body["grant_type"] == GrantType.SENSITIVE_ROLE.name:
            return self._deny("forbidden", headers, actor, now)
        grant_type = _REQUESTABLE_GRANTS.get(body["grant_type"])
        if grant_type is None:
            return self._deny("validation_failed", headers, actor, now)
        subject = _uuid(body["grantee_user_id"])
        scope = _scope(body["scope"])
        reason = _reason(body["reason"], self._reason_codes)
        start, end = _utc(body["valid_from"]), _utc(body["valid_to"])
        key = _uuid(headers.get("idempotency-key"))
        if None in (subject, scope, reason, start, end, key) or not (start < end):
            return self._deny("validation_failed", headers, actor, now)
        identity = self._identities.get((actor.tenant_id, subject))
        if identity is None or not self._scope_exists(actor.tenant_id, scope, now):
            return self._deny("not_found", headers, actor, now)
        grantee_role = self._current_grantee(
            actor.tenant_id, subject, GRANT_CAPABILITIES[grant_type].grantee_roles, scope,
        )
        if subject == actor.user_id or grantee_role is None:
            return self._deny("forbidden", headers, actor, now)

        parties = frozenset({actor.user_id, subject})

        def can_publish(state):
            return (self._levels.get(actor.tenant_id) == "L2"
                    and self._current_grantee(actor.tenant_id, subject, (grantee_role,), scope)
                    is grantee_role
                    and self._scope_exists(actor.tenant_id, scope, self._clock())
                    and (state not in _PENDING or state is self._pending_state(
                        actor.tenant_id, scope, parties, self._clock()))
                    and self._identity_current(actor) and self._sessions.role_covers(actor)
                    and self._clock() < end)

        code, note = reason
        facts = ("POST", _GRANTS, subject, grant_type.name, grantee_role.value, scope,
                 start.isoformat(), end.isoformat(), code, note)
        request_digest = sha256(dumps(facts).encode("utf-8")).hexdigest()
        replay_key = sha256(key.encode("ascii")).hexdigest()
        replay = self._ledger.replay(actor.tenant_id, actor.user_id, replay_key)
        if replay is not None:
            if replay["request_digest"] != request_digest:
                return self._deny("idempotency_key_reused", headers, actor, now)
            if now >= end:
                return self._deny("state_conflict", headers, actor, now)
            state = self._state(replay, now)
            error = self._record_projection(replay, state, headers, actor, now,
                                            replay_guard=partial(can_publish, state))
            return error or _request_response(replay, state, replayed=True)
        if now >= end:
            return self._deny("validation_failed", headers, actor, now)

        grant_id = str(uuid4())
        state = self._pending_state(actor.tenant_id, scope, parties, now)
        event = self._event(actor, now, "grant.requested", AuditOutcome.SUCCEEDED, grant_id,
                            code, after=state.value)
        escalation = ()
        if state is GrantStatus.PENDING_APPROVER:
            escalation = (self._escalation(actor, now, grant_id, event.event_id),)

        def insert(sql):
            sql.execute(
                """
                INSERT INTO grant_requests (
                    tenant_id, id, grantee_id, grant_type, grantee_role, requester_id, replay_key, request_digest,
                    scope, starts_at, ends_at, state, request_ref, request_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (actor.tenant_id, grant_id, subject, grant_type.value, grantee_role.value,
                 actor.user_id, replay_key, request_digest,
                 dumps(scope), start.isoformat(), end.isoformat(), state.value, event.event_id, note),
            )

        error = self._write(event, insert, headers, actor, now, guard=partial(can_publish, state),
                            related_events=escalation)
        if error:
            return error
        return _request_response(self._ledger.get(actor.tenant_id, grant_id), state)

    def _list(self, headers, actor, query, now):
        filters = parse_qs(query, keep_blank_values=True)
        if set(filters) - {"grantee_user_id", "state", "grant_type"} or any(
            len(values) != 1 for values in filters.values()
        ):
            return self._deny("unknown_parameter", headers, actor, now)
        subject = filters.get("grantee_user_id", [None])[0]
        requested_type = filters.get("grant_type", [None])[0]
        requested_state = filters.get("state", [None])[0]
        if ((subject is not None and _uuid(subject) is None)
                or (requested_type is not None
                    and requested_type not in GrantType.__members__)
                or (requested_state is not None and requested_state.upper() not in GrantStatus.__members__)):
            return self._deny("validation_failed", headers, actor, now)
        if actor.role is Role.ORG_ADMIN and not self._sessions.role_covers(actor):
            return self._deny("forbidden", headers, actor, now)
        if actor.role not in (Role.ORG_ADMIN, Role.EXPERT_APPROVER):
            if subject not in (None, actor.user_id):
                return _response_list([])
            subject = actor.user_id
        data = []
        for row in self._ledger.list(actor.tenant_id, _uuid(subject)):
            if not self._can_see(actor, row, now):
                continue
            state = self._state(row, now)
            error = self._record_projection(row, state, headers, actor, now)
            if error:
                return error
            if ((requested_state is None or requested_state.upper() == state.name)
                    and (requested_type is None or requested_type == GrantType(row["grant_type"]).name)
                    and self._viewer_current(actor, row, self._clock())):
                data.append(_grant_payload(row, state))
        return _response_list(data)

    def _viewer_current(self, actor, row, now, *, deciding=False, revoke=False):
        scope = tuple(loads(row["scope"]))
        role_scope = None if actor.role is Role.ORG_ADMIN else scope
        if not self._identity_current(actor) or not self._sessions.role_covers(actor, role_scope):
            return False
        own = actor.user_id == row["grantee_id"] and actor.role.value == row["grantee_role"]
        if actor.role is Role.EXPERT_APPROVER:
            return (own or (deciding and actor.user_id in self._parties(row))
                    or self._authorized_reviewer(actor, scope, now, revoke=revoke))
        return actor.role is Role.ORG_ADMIN or own

    def _can_see(self, actor, row, now, *, deciding=False, revoke=False):
        if not self._viewer_current(actor, row, now, deciding=deciding, revoke=revoke):
            return False
        if actor.role in (Role.EXPERT_APPROVER, Role.TRAINING_MANAGER):
            return True
        scope = tuple(loads(row["scope"]))
        probe = Resource(actor.tenant_id, "R02", row["id"], scope[0], scope[1],
                         row["grantee_id"], row["state"], "L2", group_id=scope[2])
        return self._pdp(actor, probe, Action.READ, "grant_read", now).decision is Decision.PERMIT

    def _existing(self, grant_id, action, headers, actor, body, now):
        row = self._ledger.get(actor.tenant_id, grant_id)
        if row is None or not self._can_see(actor, row, now, deciding=action is not None,
                                           revoke=action == "revoke"):
            return self._deny("not_found", headers, actor, now)
        state = self._state(row, now)
        if action is None:
            error = self._record_projection(row, state, headers, actor, now)
            if not self._viewer_current(actor, row, self._clock()):
                return self._deny("not_found", headers, actor, now)
            return error or _json(200, _grant_payload(row, state), ETag=_tag(row, state))
        if actor.role is not Role.EXPERT_APPROVER:
            return self._deny("forbidden", headers, actor, now, resource_id=grant_id)
        parties = self._parties(row)
        if actor.user_id in parties:
            return self._deny("separation_of_duties", headers, actor, now, resource_id=grant_id)
        scope = tuple(loads(row["scope"]))
        revoke = action == "revoke"
        if not self._authorized_reviewer(actor, scope, now, parties=parties, revoke=revoke):
            return self._deny("forbidden", headers, actor, now, resource_id=grant_id)
        if action in ("approve", "reject") and not self._sessions.has_fresh_step_up(actor.session_id):
            return self._deny("reauth_required", headers, actor, now, resource_id=grant_id)
        if "if-match" not in headers:
            return self._deny("precondition_required", headers, actor, now, resource_id=grant_id)
        if headers["if-match"] != _tag(row, state):
            return self._deny("precondition_failed", headers, actor, now, resource_id=grant_id)
        reason = _reason(body["reason"], self._reason_codes) if isinstance(body, dict) and set(
            body
        ) == {"reason"} else None
        if reason is None:
            return self._deny("validation_failed", headers, actor, now, resource_id=grant_id)

        def guard():
            at = self._clock()
            return (self._authorized_reviewer(actor, scope, at, parties=parties, revoke=revoke)
                    and self._levels.get(actor.tenant_id) == "L2"
                    and self._clock() < datetime.fromisoformat(row["ends_at"])
                    and (revoke or self._sessions.has_fresh_step_up(actor.session_id)))

        if action == "approve":
            return self._approve(row, state, guard, headers, actor, now, reason)
        if action == "reject":
            return self._reject(row, state, guard, headers, actor, now, reason)
        return self._revoke(row, state, guard, headers, actor, now, reason)

    def _approve(self, row, state, guard, headers, actor, now, reason):
        grant_id = row["id"]
        if state is not GrantStatus.AWAITING_DECISION or now < datetime.fromisoformat(row["starts_at"]):
            return self._deny("state_conflict", headers, actor, now, resource_id=grant_id)

        # The pending candidate carries its verified request event. Only the
        # committed approval event can satisfy the separate R12 use check.
        candidate = replace(_policy_grant(row, state), approved_by=actor.user_id, audit_ref=row["request_ref"])

        def resolve_request(tenant, reference, resource):
            return self._ledger.has_event(tenant, reference, resource, "grant.requested", row["requester_id"])

        def can_commit():
            return (guard() and candidate.valid_from <= self._clock() < candidate.valid_to
                    and self._current_grantee(actor.tenant_id, candidate.grantee_user_id,
                                              (candidate.grantee_role,), tuple(loads(row["scope"])))
                    is candidate.grantee_role
                    and resolve_request(actor.tenant_id, candidate.audit_ref, grant_id))

        decision = review_grant(
            grant=candidate, actor=actor, as_of=now, authority_current=lambda *_: can_commit(),
            resolve_audit_reference=resolve_request,
            fresh_step_up=self._sessions.has_fresh_step_up(actor.session_id), record_event=self._ledger.record,
        )
        if decision.decision is not Decision.PERMIT:
            return self._policy_problem(decision, headers)

        code, note = reason
        state = GrantStatus.ACTIVE
        event = self._event(actor, now, "grant.approved", AuditOutcome.SUCCEEDED, grant_id,
                            code, reference=row["request_ref"], after=state.value)

        def activate(sql):
            sql.execute(
                """
                UPDATE grant_requests
                SET state = ?, approved_by = ?, approval_ref = ?, approval_note = ?, version = version + 1
                WHERE tenant_id = ? AND id = ?
                """,
                (state.value, actor.user_id, event.event_id, note, actor.tenant_id, grant_id),
            )

        error = self._write(event, activate, headers, actor, now, guard=can_commit)
        if error:
            return error
        committed = self._ledger.get(actor.tenant_id, grant_id)
        return _json(200, _grant_payload(committed, state), ETag=_tag(committed, state))

    def _reject(self, row, state, guard, headers, actor, now, reason):
        grant_id = row["id"]
        if state is not GrantStatus.AWAITING_DECISION:
            return self._deny("state_conflict", headers, actor, now, resource_id=grant_id)

        def can_commit():
            return guard() and self._ledger.has_event(
                actor.tenant_id, row["request_ref"], grant_id, "grant.requested", row["requester_id"],
            )

        code, note = reason
        rejected = GrantStatus.REJECTED
        event = self._event(actor, now, "grant.rejected", AuditOutcome.SUCCEEDED, grant_id,
                            code, reference=row["request_ref"], after=rejected.value)

        def reject(sql):
            sql.execute(
                """
                UPDATE grant_requests
                SET state = ?, rejection_ref = ?, rejection_note = ?, version = version + 1
                WHERE tenant_id = ? AND id = ?
                """,
                (rejected.value, event.event_id, note, actor.tenant_id, grant_id),
            )

        error = self._write(event, reject, headers, actor, now, guard=can_commit)
        if error:
            return error
        committed = self._ledger.get(actor.tenant_id, grant_id)
        return _json(200, _grant_payload(committed, rejected), ETag=_tag(committed, rejected))

    def _revoke(self, row, state, guard, headers, actor, now, reason):
        grant_id = row["id"]
        if state is not GrantStatus.ACTIVE:
            return self._deny("state_conflict", headers, actor, now, resource_id=grant_id)
        if not self._approval_recorded(row):
            return self._deny("forbidden", headers, actor, now, resource_id=grant_id)
        code, note = reason
        state = GrantStatus.REVOKED
        event = self._event(actor, now, "grant.revoked", AuditOutcome.SUCCEEDED, grant_id,
                            code, reference=row["approval_ref"], after=state.value)

        def revoke(sql):
            sql.execute(
                """
                UPDATE grant_requests
                SET state = ?, revoked_by = ?, revocation_ref = ?, revoked_at = ?, revoke_reason = ?,
                    revoke_note = ?, version = version + 1
                WHERE tenant_id = ? AND id = ?
                """,
                (state.value, actor.user_id, event.event_id, now.isoformat(), code, note, actor.tenant_id, grant_id),
            )

        error = self._write(event, revoke, headers, actor, now,
                            guard=lambda: guard() and self._approval_recorded(row))
        if error:
            return error
        committed = self._ledger.get(actor.tenant_id, grant_id)
        return _json(200, _grant_payload(committed, state), ETag=_tag(committed, state))

    def _approval_recorded(self, row):
        try:
            return self._ledger.has_event(row["tenant_id"], row["approval_ref"], row["id"],
                                          "grant.approved", row["approved_by"])
        except Exception:
            return False

    def _active_grant(self, actor, scope, now):
        for row in self._ledger.list(actor.tenant_id, actor.user_id):
            if (row["grant_type"] == _TEACH.value and row["grantee_role"] == actor.role.value
                    and row["state"] == GrantStatus.ACTIVE.value and _covers(loads(row["scope"]), scope)
                    and datetime.fromisoformat(row["starts_at"]) <= now < datetime.fromisoformat(row["ends_at"])
                    and self._approval_recorded(row)):
                return _policy_grant(row, GrantStatus.ACTIVE)
        return None

    def authorize_export(self, *, tenant_id, user_id, session_id,
                         grant_id, scope):
        """Verify an active independent EXPORT grant for one export.

        ``scope`` is the report scope mapping with program_id /
        cohort_id / group_id.  Returns the grant facts for the M11
        export binder, or ``None`` for every refusal (expired,
        revoked, out-of-scope, another grantee, missing step-up,
        unknown grant) so callers cannot distinguish them.  The PDP
        R23 EXPORT cell is evaluated with the export feature enabled
        only inside this verified-grant path; the ME must also hold
        a current ``me_officer`` staff assignment covering the scope.
        """
        try:
            tenant = _uuid(tenant_id)
            user = _uuid(user_id)
            grant_key = _uuid(grant_id)
            program = _uuid(scope.get("program_id"))
            cohort = _uuid(scope.get("cohort_id"))
            group = _uuid(scope.get("group_id")) \
                if scope.get("group_id") is not None else None
        except AttributeError:
            return None
        if None in (tenant, user, grant_key, program, cohort) \
                or (scope.get("group_id") is not None and group is None):
            return None
        with self._lock, self._sessions.credential_change():
            identity = self._sessions.current(session_id,
                                              allow_scoped=True)
            if identity is None \
                    or (identity.tenant_id, identity.user_id,
                        identity.role) != (tenant, user,
                                           Role.ME_OFFICER) \
                    or self._levels.get(tenant) != "L2" \
                    or not self._sessions.has_fresh_step_up(session_id):
                return None
            actor = Principal(tenant, user, identity.role, session_id,
                              identity.auth_epoch)
            if not self._identity_current(actor) \
                    or not self._sessions.role_covers(
                        actor, (program, cohort, group)):
                return None
            row = self._ledger.get(tenant, grant_key)
            now = self._clock()
            if row is None \
                    or row["grant_type"] != GrantType.EXPORT.value \
                    or row["grantee_id"] != user \
                    or row["grantee_role"] != Role.ME_OFFICER.value \
                    or row["state"] != GrantStatus.ACTIVE.value \
                    or not (datetime.fromisoformat(row["starts_at"])
                            <= now
                            < datetime.fromisoformat(row["ends_at"])) \
                    or not _covers(loads(row["scope"]),
                                   (program, cohort, group)) \
                    or not self._approval_recorded(row):
                return None
            grant = _policy_grant(row, GrantStatus.ACTIVE)
            resource = Resource(tenant, "R23", grant_key, program,
                                cohort, None, "approved", "L2",
                                group_id=group)
            events = []
            result = authorize(
                principal=actor, resource=resource,
                action=Action.EXPORT,
                purpose=GRANT_CAPABILITIES[GrantType.EXPORT].purpose_code,
                as_of=now,
                features=FeatureFlags(nlp_enabled=False,
                                      l3_enabled=False,
                                      export_enabled=True),
                assignments=self, assignment_duty="me_officer",
                grant=grant,
                resolve_audit_reference=partial(
                    self._ledger.has_event, event_type="grant.approved",
                    actor=row["approved_by"]),
                fresh_step_up=True, authority_current=None,
                artifact_parties=frozenset(),
                eligible_reviewers=frozenset(),
                record_event=events.append, individual=False)
            try:
                for event in events:
                    self._ledger.record(event)
            except Exception:
                return None
            if result.decision is not Decision.PERMIT:
                return None
            return {
                "grant_id": row["id"], "grant_type": "EXPORT",
                "state": "active", "tenant_id": tenant,
                "grantee_user_id": user,
                "scope": _scope_fields(loads(row["scope"])),
                "valid_from": row["starts_at"].replace("+00:00", "Z"),
                "valid_to": row["ends_at"].replace("+00:00", "Z"),
            }

    def _read_results(self, run_id, headers, actor, now):
        run = self._runs.get((actor.tenant_id, run_id))
        scope = _scope(run.get("scope")) if isinstance(run, dict) else None
        if scope is None or run.get("data_level") != "L2":
            return self._deny("not_found", headers, actor, now, resource_type="R12")
        if not self._sessions.role_covers(actor, scope):
            return self._deny("not_found", headers, actor, now, resource_type="R12")
        resource = Resource(actor.tenant_id, "R12", run_id, scope[0], scope[1], None,
                            "approved", "L2", group_id=scope[2])
        grant = self._active_grant(actor, scope, now)
        result = self._pdp(actor, resource, Action.READ, _PURPOSE, now, grant=grant,
                           approval_ref=grant.approved_by if grant is not None else None)
        if result.decision is not Decision.PERMIT:
            return self._policy_problem(result, headers)
        if result.obligations.projection_profile != "P-TEACH-MIN" or grant is None:
            return self._deny("forbidden", headers, actor, now, resource_type="R12")
        rows = []
        results = run.get("results")
        if not isinstance(results, (list, tuple)):
            return self._deny("unavailable", headers, actor, now, resource_type="R12")
        for row in results:
            membership = _uuid(row.get("membership_id")) if isinstance(row, dict) else None
            if membership is None:
                return self._deny("unavailable", headers, actor, now, resource_type="R12")
            projected = {"membership_id": membership, "projection": result.obligations.projection_profile}
            for field in ("in_E", "in_K", "in_V", "attained"):
                if type(row.get(field)) is bool:
                    projected[field] = row[field]
            rows.append(projected)
        event = self._event(actor, now, "result.individual_viewed", AuditOutcome.SUCCEEDED,
                            run_id, resource_type="R12", reference=grant.grant_id)

        def current_result_access():
            try:
                assignments = self.assignments(tenant_id=actor.tenant_id, user_id=actor.user_id,
                                               as_of=self._clock())
                if (not self._identity_current(actor) or not self._sessions.role_covers(actor, scope)
                        or self._levels.get(actor.tenant_id) != "L2"):
                    return False
                at = self._clock()
                current_grant = self._active_grant(actor, scope, at)
                return (current_grant is not None and current_grant.grant_id == grant.grant_id
                        and any(row.duty == "trainer" and (row.program_id, row.cohort_id, row.group_id) == scope
                                and row.valid_from <= at and (row.valid_until is None or at < row.valid_until)
                                and (row.revoked_at is None or at < row.revoked_at) for row in assignments))
            except Exception:
                return False

        error = self._write(event, lambda sql: None, headers, actor, now, guard=current_result_access)
        if error is not None and not current_result_access():
            return _problem("not_found", headers)
        return error or _response_list(rows)


def create_grants_handler(*, sessions, clock, identities, tenant_data_levels, staff_assignments,
                          current_authority, current_revocation_authority, calculation_runs,
                          reason_codes, run_audited, record_audit=None):
    """Bind A-11 through A-16 and the TEACH projection of M-05 to local L2 facts.

    Supply M12's audited transaction runner from the local composition caller.
    The handler owns the connections and serializes decisions, writes and reads.
    For changing staff assignments, pass the current StaffAssignmentReader port.
    """
    return _GrantHandler(
        sessions=sessions, clock=clock, identities=identities, tenant_data_levels=tenant_data_levels,
        staff_assignments=staff_assignments, current_authority=current_authority,
        current_revocation_authority=current_revocation_authority, calculation_runs=calculation_runs,
        reason_codes=reason_codes, run_audited=run_audited, record_audit=record_audit,
    )
