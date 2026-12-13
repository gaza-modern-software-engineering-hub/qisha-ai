"""Local synthetic HTTP binding for scoped grant decisions and TEACH R12 reads."""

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

from .authority import authority_is_current
from .grant_ledger import GrantLedger
from .policy import (
    Action, CANONICAL_BUNDLE, Decision, FeatureFlags, Grant, GrantScope,
    GrantStatus, GrantType, Principal, ReasonCode, Resource, GRANT_CAPABILITIES,
    authorize, review_grant,
)
from .recovery_http import _json, _problem, _reason, _session_id, _uuid


_GRANTS = "/api/v1/grants"
_GRANT_ROUTE = _GRANTS + r"/([^/]+)(?:/(approve|reject|revoke))?"
_RESULTS_ROUTE = r"/api/v1/calculation-runs/([^/]+)/individual-results"
_SCOPE_KEYS = ("program_id", "cohort_id", "group_id")
_REQUESTABLE_GRANTS = {grant_type.name: grant_type for grant_type in GRANT_CAPABILITIES
                       if grant_type is not GrantType.SENSITIVE_ROLE}
_TEACH = GrantType.TEACH
_PURPOSE = GRANT_CAPABILITIES[_TEACH].purpose_code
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
    if not isinstance(value, str) or not value.endswith("Z"):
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
        "purpose_code": GRANT_CAPABILITIES[grant_type].purpose_code, "state": state.name,
        "requested_by": row["requester_id"],
        "approved_by": row["approved_by"], "audit_ref": row["approval_ref"],
        "valid_from": row["starts_at"].replace("+00:00", "Z"),
        "valid_to": row["ends_at"].replace("+00:00", "Z"), "version": row["version"],
        "meta": _meta(),
    }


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
        """Release the ledger owned by this binding."""
        with self._lock:
            self._ledger.close()

    def assignments(self, *, tenant_id, user_id, as_of):
        """Current server-side staff facts for the M02 policy port."""
        return tuple(row for row in self._assignments
                     if (row.tenant_id, row.user_id) == (tenant_id, user_id))

    def __call__(self, method, path, headers, body=None):
        headers = {name.lower(): value for name, value in headers.items()}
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
            identity = self._sessions.current(sid)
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
                check = self._sessions.check_unsafe(sid, proof)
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
        return authorize(
            principal=actor, resource=resource, action=action, purpose=purpose, as_of=now,
            features=_FLAGS, assignments=self, assignment_duty="trainer" if resource.resource_type == "R12" else None,
            grant=grant, resolve_audit_reference=resolve, fresh_step_up=False,
            authority_current=None, artifact_parties=frozenset(), eligible_reviewers=frozenset(),
            record_event=self._ledger.record, individual=(resource.resource_type == "R12"),
        )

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

    def _scope_exists(self, tenant, scope):
        return (
            any(row.tenant_id == tenant and _covers(scope, (row.program_id, row.cohort_id, row.group_id))
                for row in self._assignments)
            or any(owner == tenant and run.get("data_level") == "L2"
                   and (run_scope := _scope(run.get("scope"))) is not None and _covers(scope, run_scope)
                   for (owner, _), run in self._runs.items())
        )

    def _authorized_reviewer(self, actor, scope, now, *, parties=frozenset(), revoke=False):
        if (actor.role is not Role.EXPERT_APPROVER or actor.user_id in parties
                or CANONICAL_BUNDLE.cell(actor.role, "R02", Action.APPROVE) is None):
            return False
        # Staff assignments bind the exact scope. Missing cohort or group
        # facts cannot widen a reviewer's delegation.
        if not any(row.duty == "reviewer"
                   and (row.program_id, row.cohort_id, row.group_id) == tuple(scope)
                   and row.valid_from <= now
                   and (row.valid_until is None or now < row.valid_until)
                   and (row.revoked_at is None or now < row.revoked_at)
                   for row in self.assignments(tenant_id=actor.tenant_id, user_id=actor.user_id, as_of=now)):
            return False
        lookup = self._revocation_authority if revoke else self._authority
        try:
            authority = lookup(actor.tenant_id, actor.user_id)
        except Exception:
            return False
        return authority_is_current(
            authority=authority, tenant_id=actor.tenant_id, user_id=actor.user_id,
            role=actor.role, scope_ref=next(value for value in reversed(scope) if value is not None),
            auth_epoch=actor.auth_epoch, as_of=now, forbidden_persons=parties,
        )

    def _pending_state(self, tenant, scope, parties, now):
        eligible = any(
            owner == tenant and identity.role is Role.EXPERT_APPROVER
            and self._authorized_reviewer(identity, scope, now, parties=parties)
            for (owner, _), identity in self._identities.items()
        )
        return GrantStatus.AWAITING_DECISION if eligible else GrantStatus.PENDING_APPROVER

    def _state(self, row, now):
        state = GrantStatus(row["state"])
        if state in (GrantStatus.REJECTED, GrantStatus.REVOKED):
            return state
        if now >= datetime.fromisoformat(row["ends_at"]):
            return GrantStatus.EXPIRED
        if state in _PENDING:
            return self._pending_state(row["tenant_id"], loads(row["scope"]), self._parties(row), now)
        return state

    def _write(self, event, mutate, headers, actor, now, *, guard):
        result = self._ledger.write(
            event, authorize=guard, mutate=mutate,
            denied_event=lambda reason: self._event(
                actor, now, "access.denied", AuditOutcome.DENIED, event.resource_id, reason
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
        if not decision.obligations.request_only:
            return self._deny("forbidden", headers, actor, now)

        fields = {"grant_type", "grantee_user_id", "scope", "valid_from", "valid_to", "reason"}
        if not isinstance(body, dict) or set(body) != fields or not isinstance(body["grant_type"], str):
            return self._deny("validation_failed", headers, actor, now)
        if body["grant_type"] == GrantType.SENSITIVE_ROLE.name:
            # A sensitive role is granted through a scoped role assignment.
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
        if identity is None or not self._scope_exists(actor.tenant_id, scope):
            return self._deny("not_found", headers, actor, now)
        if subject == actor.user_id or identity.role not in GRANT_CAPABILITIES[grant_type].grantee_roles:
            return self._deny("forbidden", headers, actor, now)
        if not self._grantee_role_current(actor.tenant_id, subject, identity.role):
            return self._deny("forbidden", headers, actor, now)

        code, note = reason
        facts = (subject, grant_type.value, identity.role.value, scope, start.isoformat(),
                 end.isoformat(), code, note)
        request_digest = sha256(dumps(facts).encode("utf-8")).hexdigest()
        replay_key = sha256(key.encode("ascii")).hexdigest()
        replay = self._ledger.replay(actor.tenant_id, actor.user_id, replay_key)
        if replay is not None:
            if replay["request_digest"] != request_digest:
                return self._deny("idempotency_key_reused", headers, actor, now)
            if now >= end:
                return self._deny("state_conflict", headers, actor, now)
            return _json(201, _grant_payload(replay, self._state(replay, now)),
                         **{"Idempotent-Replayed": "true"})
        if now >= end:
            return self._deny("validation_failed", headers, actor, now)

        grant_id = str(uuid4())
        state = self._pending_state(actor.tenant_id, scope, frozenset({actor.user_id, subject}), now)
        event = self._event(actor, now, "grant.requested", AuditOutcome.SUCCEEDED, grant_id,
                            code, after=state.value)

        def insert(sql):
            sql.execute(
                """
                INSERT INTO grant_requests (
                    tenant_id, id, grantee_id, grant_type, grantee_role, requester_id,
                    replay_key, request_digest, scope, starts_at, ends_at, state, request_ref, request_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (actor.tenant_id, grant_id, subject, grant_type.value, identity.role.value,
                 actor.user_id, replay_key, request_digest, dumps(scope), start.isoformat(),
                 end.isoformat(), state.value, event.event_id, note),
            )

        error = self._write(event, insert, headers, actor, now,
                            guard=lambda: decision.decision is Decision.PERMIT)
        if error:
            return error
        return _json(201, _grant_payload(self._ledger.get(actor.tenant_id, grant_id), state))

    def _list(self, headers, actor, query, now):
        filters = parse_qs(query, keep_blank_values=True)
        if set(filters) - {"grantee_user_id", "state", "grant_type"} or any(
            len(values) != 1 for values in filters.values()
        ):
            return self._deny("unknown_parameter", headers, actor, now)
        subject = filters.get("grantee_user_id", [None])[0]
        if subject is not None and _uuid(subject) is None:
            return self._deny("validation_failed", headers, actor, now)
        if actor.role not in (Role.ORG_ADMIN, Role.EXPERT_APPROVER):
            if subject not in (None, actor.user_id):
                return _response_list([])
            subject = actor.user_id
        grant_type = filters.get("grant_type", [None])[0]
        data = []
        for row in self._ledger.list(actor.tenant_id, _uuid(subject)):
            if not self._can_see(actor, row, now):
                continue
            state = self._state(row, now)
            if (filters.get("state", [state.name])[0].upper() == state.name
                    and (grant_type is None or grant_type == GrantType(row["grant_type"]).name)):
                data.append(_grant_payload(row, state))
        return _response_list(data)

    def _can_see(self, actor, row, now, *, revoke=False):
        if actor.user_id == row["grantee_id"]:
            return True
        scope = loads(row["scope"])
        if actor.role is Role.EXPERT_APPROVER:
            return actor.user_id in self._parties(row) or self._authorized_reviewer(
                actor, scope, now, revoke=revoke
            )
        probe = Resource(actor.tenant_id, "R02", row["id"], scope[0], scope[1],
                         row["grantee_id"], row["state"], "L2", group_id=scope[2])
        return self._pdp(actor, probe, Action.READ, "grant_read", now).decision is Decision.PERMIT

    def _existing(self, grant_id, action, headers, actor, body, now):
        row = self._ledger.get(actor.tenant_id, grant_id)
        if row is None or not self._can_see(actor, row, now, revoke=action == "revoke"):
            return self._deny("not_found", headers, actor, now)
        state = self._state(row, now)
        if action is None:
            return _json(200, _grant_payload(row, state), ETag=_tag(row, state))
        if actor.role is not Role.EXPERT_APPROVER:
            return self._deny("forbidden", headers, actor, now, resource_id=grant_id)
        parties = self._parties(row)
        if actor.user_id in parties:
            return self._deny("separation_of_duties", headers, actor, now, resource_id=grant_id)
        scope = loads(row["scope"])
        guard = partial(self._authorized_reviewer, actor, scope, now,
                        parties=parties, revoke=action == "revoke")
        if not guard():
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

        if action == "approve":
            return self._approve(row, state, guard, headers, actor, now, reason)
        if action == "reject":
            return self._reject(row, state, headers, actor, now, reason)
        return self._revoke(row, state, guard, headers, actor, now, reason)

    def _grantee_role_current(self, tenant, subject, role):
        identity = self._identities.get((tenant, subject))
        return identity is not None and self._sessions.has_current_identity(
            tenant, subject, role, identity.auth_epoch
        )

    def _approve(self, row, state, guard, headers, actor, now, reason):
        grant_id = row["id"]
        if state is not GrantStatus.AWAITING_DECISION or now < datetime.fromisoformat(row["starts_at"]):
            return self._deny("state_conflict", headers, actor, now, resource_id=grant_id)

        # The pending candidate carries its verified request event. Only the
        # committed approval event can satisfy the separate R12 use check.
        candidate = replace(_policy_grant(row, state), approved_by=actor.user_id, audit_ref=row["request_ref"])

        def can_commit():
            return (guard() and self._sessions.has_fresh_step_up(actor.session_id)
                    and self._grantee_role_current(actor.tenant_id, candidate.grantee_user_id,
                                                   candidate.grantee_role))

        decision = review_grant(
            grant=candidate, actor=actor, as_of=now, authority_current=lambda *_: can_commit(),
            resolve_audit_reference=partial(self._ledger.has_event, event_type="grant.requested",
                                            actor=row["requester_id"]),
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

    def _reject(self, row, state, headers, actor, now, reason):
        grant_id = row["id"]
        if state is not GrantStatus.AWAITING_DECISION:
            return self._deny("state_conflict", headers, actor, now, resource_id=grant_id)
        if not self._ledger.has_event(
            actor.tenant_id, row["request_ref"], grant_id, "grant.requested", row["requester_id"]
        ):
            return self._deny("forbidden", headers, actor, now, resource_id=grant_id)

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

        def can_commit():
            at = self._clock()
            return (self._sessions.has_fresh_step_up(actor.session_id)
                    and self._authorized_reviewer(actor, loads(row["scope"]), at,
                                                  parties=self._parties(row))
                    and at < datetime.fromisoformat(row["ends_at"]))

        error = self._write(event, reject, headers, actor, now, guard=can_commit)
        if error:
            return error
        committed = self._ledger.get(actor.tenant_id, grant_id)
        return _json(200, _grant_payload(committed, rejected), ETag=_tag(committed, rejected))

    def _revoke(self, row, state, guard, headers, actor, now, reason):
        grant_id = row["id"]
        if state is not GrantStatus.ACTIVE:
            return self._deny("state_conflict", headers, actor, now, resource_id=grant_id)
        code, note = reason
        state = GrantStatus.REVOKED
        event = self._event(actor, now, "grant.revoked", AuditOutcome.SUCCEEDED, grant_id,
                            code, reference=row["approval_ref"], after=state.value)

        def revoke(sql):
            sql.execute(
                """
                UPDATE grant_requests
                SET state = ?, revoked_by = ?, revoked_at = ?, revoke_reason = ?,
                    revoke_note = ?, version = version + 1
                WHERE tenant_id = ? AND id = ?
                """,
                (state.value, actor.user_id, now.isoformat(), code, note, actor.tenant_id, grant_id),
            )

        error = self._write(event, revoke, headers, actor, now, guard=guard)
        if error:
            return error
        committed = self._ledger.get(actor.tenant_id, grant_id)
        return _json(200, _grant_payload(committed, state), ETag=_tag(committed, state))

    def _active_grant(self, actor, scope, now):
        for row in self._ledger.list(actor.tenant_id, actor.user_id):
            if (row["grant_type"] == _TEACH.value and row["grantee_role"] == actor.role.value
                    and row["state"] == GrantStatus.ACTIVE.value and _covers(loads(row["scope"]), scope)
                    and datetime.fromisoformat(row["starts_at"]) <= now < datetime.fromisoformat(row["ends_at"])
                    and self._ledger.has_event(actor.tenant_id, row["approval_ref"], row["id"],
                                               "grant.approved", row["approved_by"])):
                return _policy_grant(row, GrantStatus.ACTIVE)
        return None

    def _read_results(self, run_id, headers, actor, now):
        run = self._runs.get((actor.tenant_id, run_id))
        scope = _scope(run.get("scope")) if run is not None else None
        if run is None or run.get("data_level") != "L2" or scope is None:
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
        for row in run["results"]:
            membership = _uuid(row.get("membership_id"))
            if membership is None:
                return self._deny("unavailable", headers, actor, now, resource_type="R12")
            projected = {"membership_id": membership, "projection": result.obligations.projection_profile}
            for field in ("in_E", "in_K", "in_V", "attained"):
                if type(row.get(field)) is bool:
                    projected[field] = row[field]
            rows.append(projected)
        event = self._event(actor, now, "result.individual_viewed", AuditOutcome.SUCCEEDED,
                            run_id, resource_type="R12", reference=grant.grant_id)
        try:
            self._ledger.record(event)
        except Exception:
            return self._deny("unavailable", headers, actor, now, resource_type="R12")
        return _response_list(rows)


def create_grants_handler(*, sessions, clock, identities, tenant_data_levels, staff_assignments,
                          current_authority, current_revocation_authority, calculation_runs,
                          reason_codes, run_audited, record_audit=None):
    """Bind scoped grants and the TEACH M-05 projection to trusted local L2 facts.

    Supply M12's audited transaction runner from the local composition caller.
    The handler owns the connections and serializes decisions, writes and reads.
    """
    return _GrantHandler(
        sessions=sessions, clock=clock, identities=identities, tenant_data_levels=tenant_data_levels,
        staff_assignments=staff_assignments, current_authority=current_authority,
        current_revocation_authority=current_revocation_authority, calculation_runs=calculation_runs,
        reason_codes=reason_codes, run_audited=run_audited, record_audit=record_audit,
    )
