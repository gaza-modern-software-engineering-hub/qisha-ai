"""Local synthetic L2 role-assignment binding for W04-03 A-06 through A-10."""

from dataclasses import replace
from datetime import datetime
from functools import partial
from hashlib import sha256
from hmac import compare_digest, digest
from http.cookies import SimpleCookie
from json import dumps, loads
from re import fullmatch
from secrets import token_bytes
from urllib.parse import parse_qs
from uuid import uuid4

from qisha.modules.m01.contracts import RequestProof, Role, SENSITIVE_ROLES, SessionCheck
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .authority import AuthorityScope, IndependentAuthority, authority_is_current
from .grants_http import _covers, _meta, _scope, _scope_fields, _staff_assignments, _tag, _utc
from .policy import (
    Action, CANONICAL_BUNDLE, Decision, Grant, GrantScope, GrantStatus, GrantType,
    Principal, ReasonCode, Scope, review_grant, role_switch_decision,
)
from .recovery_http import _json, _normalized_headers, _problem, _reason, _session_id, _uuid


_COLLECTION = "/api/v1/role-assignments"
_ROLE_SWITCH = "/api/v1/session/role-switch"
_MY_ACTIONS = "/api/v1/policy/my-actions"
_SCOPE_CODES = {Scope.OWN: "O", Scope.ASSIGNED: "S", Scope.TENANT: "I"}
_DECISION = _COLLECTION + r"/([^/]+)/(approve|reject|revoke)"
_PENDING = GrantStatus.AWAITING_DECISION
_PENDING_STATES = frozenset({_PENDING, GrantStatus.PENDING_APPROVER})
_ACTIVE = GrantStatus.ACTIVE
_STAFF_DUTIES = {
    Role.TRAINER: frozenset({"trainer", "assessor"}),
    Role.ME_OFFICER: frozenset({"me", "import"}),
    Role.EXPERT_APPROVER: frozenset({"reviewer"}),
}
_TRANSITIONS = {
    "approve": (_PENDING, _ACTIVE, "role.granted"),
    "reject": (_PENDING, GrantStatus.REJECTED, "role.rejected"),
    "revoke": (_ACTIVE, GrantStatus.REVOKED, "role.revoked"),
}


def _stored_state(row, now):
    state = GrantStatus(row["state"])
    if (state in _PENDING_STATES or state is _ACTIVE) and row["valid_to"] is not None:
        if now >= datetime.fromisoformat(row["valid_to"]):
            return GrantStatus.EXPIRED
    return state


def _representation(row, state):
    return {
        "id": row["id"], "subject_user_id": row["subject_id"], "role": row["role"],
        "scope": _scope_fields(loads(row["scope"])), "scope_level": "S",
        "state": state.value, "valid_from": row["starts_at"], "valid_to": row["valid_to"],
        "requested_by": row["requester_id"],
        "approved_by": row["approved_by"], "audit_ref": row["approval_ref"],
        "version": row["version"],
    }


def _staff_scope(row):
    return row.program_id, row.cohort_id, row.group_id


def _staff_current(row, now):
    return (row.valid_from <= now
            and (row.valid_until is None or now < row.valid_until)
            and (row.revoked_at is None or now < row.revoked_at))


class _RoleAssignments:
    def __init__(self, *, sessions, clock, identities, tenant_data_levels, bootstrap_roles,
                 staff_assignments, current_authority, current_revocation_authority,
                 reason_codes, ledger):
        if not sessions.scoped_roles_enabled:
            raise ValueError("Role assignment routes require scoped session evidence")
        self._sessions = sessions
        self._clock = clock
        self._identities = identities
        self._levels = tenant_data_levels
        self._bootstrap = bootstrap_roles
        self._staff = staff_assignments
        self._authority = current_authority
        self._revocation_authority = current_revocation_authority
        self._reason_codes = frozenset(reason_codes)
        self._ledger = ledger
        self._cursor_secret = token_bytes(32)

    def _active_assignments(self, tenant, user, now):
        return (
            row for row in self._ledger.list(tenant, user)
            if _stored_state(row, now) is _ACTIVE
            and datetime.fromisoformat(row["starts_at"]) <= now
            and self._ledger.has_event(tenant, row["approval_ref"], row["id"],
                                       "role.granted", row["approved_by"])
        )

    def assigned_roles(self, identity):
        """Current role choices for M01. Scope is checked separately on use."""
        key = (identity.tenant_id, identity.user_id)
        with self._ledger.lock:
            if self._levels.get(identity.tenant_id) != "L2":
                return frozenset()
            return self._bootstrap.get(key, frozenset()) | {
                Role(row["role"]) for row in self._active_assignments(*key, self._clock())
            }

    def assigned_role_scopes(self, identity):
        """Live attributable scope evidence for a session's active role."""
        key = identity.tenant_id, identity.user_id
        with self._ledger.lock:
            if self._levels.get(identity.tenant_id) != "L2":
                return {}
            if identity.role in self._bootstrap.get(key, ()):
                return {f"bootstrap:{identity.role.value}": None}
            return {
                row["id"]: tuple(loads(row["scope"]))
                for row in self._active_assignments(*key, self._clock())
                if row["role"] == identity.role.value
            }

    def _subject_current(self, tenant, subject):
        return self._sessions.current_account(tenant, subject) is not None

    def _identity_current(self, actor):
        identity = self._sessions.current_account(actor.tenant_id, actor.user_id)
        if identity is None or identity.auth_epoch != actor.auth_epoch:
            return False
        if not isinstance(actor, Principal):
            return True
        resolved = self._sessions.current(actor.session_id, allow_scoped=True)
        return resolved == replace(identity, role=actor.role)

    def _bootstrap_admin(self, actor):
        return actor.role is Role.ORG_ADMIN and self._tenant_role(actor)

    def _tenant_role(self, actor):
        return (actor.role in self._bootstrap.get((actor.tenant_id, actor.user_id), ())
                and self._sessions.role_covers(actor))

    def _scope_bound(self, actor, scope):
        return (self._sessions.role_covers(actor, scope)
                and any(bound is None or _covers(bound, scope)
                        for bound in self.assigned_role_scopes(actor).values()))

    def _staff_for(self, tenant, user, now):
        rows = _staff_assignments(self._staff, tenant_id=tenant, user_id=user, as_of=now)
        if any(_scope(_scope_fields(_staff_scope(row))) != _staff_scope(row) for row in rows):
            raise ValueError("Invalid staff scope evidence")
        return rows

    def _scope_exists(self, tenant, scope, now):
        try:
            return any(
                _covers(scope, _staff_scope(row))
                for owner, user in tuple(self._identities) if owner == tenant
                for row in self._staff_for(tenant, user, now)
            )
        except Exception:
            return False

    def _scoped_reviewer(self, actor, row, now, *, revoke=False):
        if actor.role is not Role.EXPERT_APPROVER:
            return False
        if CANONICAL_BUNDLE.cell(actor.role, "R02", Action.APPROVE) is None:
            return False
        parties = frozenset({row["requester_id"], row["subject_id"]})
        if actor.user_id in parties:
            return False
        lookup = self._revocation_authority if revoke else self._authority
        try:
            scope = tuple(loads(row["scope"]))
            key = actor.tenant_id, actor.user_id
            if row["tenant_id"] != actor.tenant_id or scope[1] is None:
                return False
            staff = self._staff_for(*key, now)
            authority = lookup(*key)
            if (not isinstance(authority, IndependentAuthority)
                    or not isinstance(authority.scope, AuthorityScope)
                    or type(authority.auth_epoch) is not int):
                return False
            if staff != self._staff_for(*key, self._clock()) or authority != lookup(*key):
                return False
            if not self._identity_current(actor) or not self._scope_bound(actor, scope):
                return False
            at = self._clock()
            return (self._levels.get(actor.tenant_id) == "L2"
                    and any(staff_row.duty == "reviewer" and _staff_scope(staff_row) == scope
                            and _staff_current(staff_row, at) for staff_row in staff)
                    and authority_is_current(
                        authority=authority, tenant_id=actor.tenant_id, user_id=actor.user_id,
                        role=actor.role, scope_ref=scope[2] or scope[1], auth_epoch=actor.auth_epoch,
                        as_of=at, forbidden_persons=parties,
                    ))
        except Exception:
            return False

    def _pending_state(self, row, now):
        for tenant, user in tuple(self._identities):
            if tenant != row["tenant_id"]:
                continue
            identity = self._sessions.current_account(tenant, user)
            if identity is not None and self._scoped_reviewer(
                replace(identity, role=Role.EXPERT_APPROVER), row, now,
            ):
                return _PENDING
        return GrantStatus.PENDING_APPROVER

    def _state(self, row, now):
        state = _stored_state(row, now)
        if state not in _PENDING_STATES:
            return state
        pending = self._pending_state(row, now)
        return GrantStatus.EXPIRED if _stored_state(row, self._clock()) is GrantStatus.EXPIRED else pending

    def __call__(self, method, path, headers, body=None):
        headers = _normalized_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        collection = route == _COLLECTION and method in ("GET", "POST")
        decision = fullmatch(_DECISION, route) if method == "POST" else None
        switch = route == _ROLE_SWITCH and method == "POST"
        actions = route == _MY_ACTIONS and method == "GET"
        if not (collection or decision or switch or actions):
            return _problem("not_found", headers)
        sid = _session_id(headers.get("cookie", ""))
        # M01 can enter assigned_roles() while holding its session lock.
        with self._sessions.credential_change(), self._ledger.lock:
            now = self._clock()
            identity = self._sessions.current(sid, allow_scoped=True)
            if identity is None:
                return self._deny("unauthenticated", headers, None, now)
            actor = Principal(identity.tenant_id, identity.user_id, identity.role, sid,
                              identity.auth_epoch)
            if self._levels.get(actor.tenant_id) != "L2":
                return self._deny("not_found", headers, actor, now)
            if actions:
                if query:
                    return self._deny("unknown_parameter", headers, actor, now)
                return self._my_actions(actor, now)
            if method == "GET":
                return self._list(query, headers, actor, now)
            proof = RequestProof(headers.get("x-csrf-token"), headers.get("origin"),
                                 headers.get("referer"), headers.get("sec-fetch-site"))
            check = self._sessions.check_unsafe(sid, proof, allow_scoped=True)
            if check is not SessionCheck.ALLOWED:
                code = "csrf_rejected" if check is SessionCheck.CSRF_REJECTED else "unauthenticated"
                return self._deny(code, headers, actor, now)
            if query:
                return self._deny("unknown_parameter", headers, actor, now)
            if switch:
                return self._switch(body, proof, headers, actor, sid, now)
            if collection:
                return self._request(headers, body, actor, now)
            return self._decide(decision[2], _uuid(decision[1]), headers, body, actor, sid, now)

    def _my_actions(self, actor, now):
        scopes = {Scope.OWN}
        if self._tenant_role(actor):
            scopes.add(Scope.TENANT)
        try:
            staff = self._staff_for(actor.tenant_id, actor.user_id, now)
            now = self._clock()
            duties = _STAFF_DUTIES.get(actor.role, ())
            if any(row.cohort_id is not None and row.duty in duties and _staff_current(row, now)
                   and self._scope_bound(actor, _staff_scope(row)) for row in staff):
                scopes.add(Scope.ASSIGNED)
        except Exception:
            # Unavailable evidence cannot add hints for assigned resources.
            pass
        if not self._identity_current(actor):
            return _problem("unauthenticated", {})

        # Object-free UI hints omit actions that need a separate grant or
        # decision authority. Access to a concrete object still uses the PDP.
        actions = [
            {"resource": cell.resource_type, "action": cell.action.value, "scope": _SCOPE_CODES[cell.scope]}
            for cell in CANONICAL_BUNDLE.cells
            if cell.role is actor.role and cell.scope in scopes and cell.grant_type is None
            and not (cell.sensitive_config or cell.authority_required or cell.step_up or cell.sod)
            and cell.action is not Action.EXPORT
            and not (cell.request_only and cell.action in (Action.UPDATE, Action.DELETE))
        ]
        return _json(200, {"active_role": actor.role.value, "policy_version": CANONICAL_BUNDLE.version,
                           "actions": actions})

    def _switch(self, body, proof, headers, actor, sid, now):
        if not isinstance(body, dict) or set(body) != {"role"}:
            return self._deny("validation_failed", headers, actor, now)
        target = next((role for role in Role if role.value == body["role"]), None)
        if target is None:
            return self._deny("validation_failed", headers, actor, now)

        def record_denied_switch(event):
            if event.outcome is AuditOutcome.DENIED:
                self._ledger.record(event)

        try:
            roles = self.assigned_roles(actor)
        except Exception:
            return self._deny("unavailable", headers, actor, now)
        result = role_switch_decision(
            principal=actor, target_role=target, assigned_roles=roles, as_of=now,
            fresh_step_up=self._sessions.has_fresh_step_up(sid), record_event=record_denied_switch,
        )
        if result.decision is Decision.REAUTH_REQUIRED:
            return _problem("reauth_required", headers)
        if result.decision is not Decision.PERMIT:
            code = "unavailable" if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE else "forbidden"
            return _problem(code, headers)

        switched = self._sessions.switch_role(sid, target, proof)
        if switched.session is None:
            code = {
                "mfa_rejected": "reauth_required",
                "reauth_rejected": "reauth_required",
                "audit_unavailable": "unavailable",
                "csrf_rejected": "csrf_rejected",
            }.get(switched.reason_code, "forbidden")
            return _problem(code, headers)
        issued = switched.session
        cookie = SimpleCookie()
        cookie[issued.cookie.name] = issued.identifier
        value = cookie[issued.cookie.name]
        value["path"] = issued.cookie.path
        value["secure"] = issued.cookie.secure
        value["httponly"] = issued.cookie.http_only
        value["samesite"] = issued.cookie.same_site
        body = {
            "state": "active", "user_id": actor.user_id, "active_role": target.value,
            "csrf_token": issued.csrf_token,
        }
        try:
            body["available_roles"] = sorted(role.value for role in self.assigned_roles(switched.identity))
        except Exception:
            # Rotation is already committed. Its response can omit unavailable hints.
            pass
        return _json(200, body, **{"Set-Cookie": value.OutputString()})

    @staticmethod
    def _event(event_type, outcome, actor, now, assignment_id, *, reason=None,
               reference=None, before=None, after=None):
        return AuditEvent(
            event_id=str(uuid4()), occurred_at=now, event_type=event_type,
            tenant_id=actor.tenant_id if actor else None, actor_id=actor.user_id if actor else None,
            actor_role=actor.role.value if actor else None, resource_type="R02",
            resource_id=assignment_id, action=event_type, outcome=outcome, reason_code=reason,
            policy_version=CANONICAL_BUNDLE.version, reference=reference,
            before_reference=before, after_reference=after, coi_result=None,
        )

    def _deny(self, code, headers, actor, now, assignment_id=None):
        try:
            self._ledger.record(self._event(
                "access.denied", AuditOutcome.DENIED, actor, now, assignment_id, reason=code
            ))
        except Exception:
            if code not in ("not_found", "unauthenticated"):
                code = "unavailable"
        return _problem(code, headers)

    def _write(self, event, guard, mutate, actor, now, headers, *, related_events=()):
        result = self._ledger.write(
            event, authorize=guard, mutate=mutate, related_events=related_events,
            verify_after_audit=guard,
            denied_event=lambda reason: self._event(
                "access.denied", AuditOutcome.DENIED, actor, now, event.resource_id, reason=reason
            ),
        )
        if result["outcome"] == AuditOutcome.SUCCEEDED.value:
            return None
        code = "forbidden" if result.get("reason_code") == "authorization_denied" else "unavailable"
        return _problem(code, headers)

    def _cursor(self, actor, filters, after):
        binding = dumps((actor.tenant_id, actor.user_id, actor.role.value, actor.auth_epoch,
                         filters, after)).encode("utf-8")
        return f"{after}.{digest(self._cursor_secret, binding, 'sha256').hex()}"

    def _can_see(self, actor, row, now):
        if self._bootstrap_admin(actor):
            return True
        if row["subject_id"] == actor.user_id and self._scope_bound(actor, tuple(loads(row["scope"]))):
            return True
        return self._scoped_reviewer(actor, row, now)

    def _list(self, query, headers, actor, now):
        try:
            filters = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=5)
        except ValueError:
            return self._deny("unknown_parameter", headers, actor, now)
        if set(filters) - {"state", "subject_user_id", "role", "limit", "cursor"} or any(
            len(values) != 1 for values in filters.values()
        ):
            return self._deny("unknown_parameter", headers, actor, now)
        subject, role, state = (filters.get(key, [None])[0]
                                for key in ("subject_user_id", "role", "state"))
        if ((subject is not None and _uuid(subject) is None)
                or (role is not None and role not in {item.value for item in Role})
                or (state is not None and state not in {item.value for item in GrantStatus})):
            return self._deny("validation_failed", headers, actor, now)
        limit = filters.get("limit", ["50"])[0]
        if not fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= 200:
            return self._deny("malformed_request", headers, actor, now)
        limit = int(limit)
        binding = _uuid(subject), role, state
        cursor = filters.get("cursor", [None])[0]
        after = ""
        if cursor is not None:
            after, _, signature = cursor.partition(".")
            if (_uuid(after) != after or not fullmatch(r"[a-f0-9]{64}", signature)
                    or not compare_digest(cursor, self._cursor(actor, binding, after))):
                return self._deny("malformed_request", headers, actor, now)
        results = []
        for row in self._ledger.list(actor.tenant_id, _uuid(subject), after=after):
            if role is not None and row["role"] != role:
                continue
            if not self._can_see(actor, row, self._clock()):
                continue
            current = self._state(row, self._clock())
            if state is None or current.value == state:
                results.append((row, current))
            if len(results) > limit:
                break
        results = [_representation(row, state) for row, state in results
                   if self._can_see(actor, row, self._clock())]
        if not self._identity_current(actor):
            return self._deny("unauthenticated", headers, actor, self._clock())
        has_more = len(results) > limit
        page = {"has_more": has_more}
        if has_more:
            page["next_cursor"] = self._cursor(actor, binding, results[limit - 1]["id"])
        return _json(200, {"data": results[:limit], "page": page, "meta": _meta()})

    @staticmethod
    def _assignment_response(status, row, state, *, replayed=False):
        headers = {"Idempotent-Replayed": "true"} if replayed else {}
        return _json(status, _representation(row, state), ETag=_tag(row, state), **headers)

    def _request(self, headers, body, actor, now):
        cell = CANONICAL_BUNDLE.cell(actor.role, "R02", Action.CREATE)
        if not self._bootstrap_admin(actor) or cell is None or not cell.request_only:
            return self._deny("forbidden", headers, actor, now)
        required = {"subject_user_id", "role", "scope", "scope_level", "reason"}
        optional = {"valid_from", "valid_to"}
        if not isinstance(body, dict) or not required <= set(body) <= required | optional:
            return self._deny("validation_failed", headers, actor, now)
        if body["scope_level"] != "S":
            return self._deny("validation_failed", headers, actor, now)
        subject = _uuid(body["subject_user_id"])
        scope = _scope(body["scope"])
        key = _uuid(headers.get("idempotency-key"))
        role = next((item for item in Role if item.value == body["role"]), None)
        valid_from = _utc(body.get("valid_from")) if "valid_from" in body else now
        valid_to = _utc(body.get("valid_to"))
        reason = _reason(body["reason"], self._reason_codes)
        if (None in (subject, scope, key, role, valid_from, reason)
                or (("valid_to" in body or role in SENSITIVE_ROLES) and valid_to is None)
                or ("valid_from" in body and valid_to is not None and valid_to <= valid_from)):
            return self._deny("validation_failed", headers, actor, now)
        if _uuid(actor.user_id) != actor.user_id or not self._subject_current(actor.tenant_id, subject):
            return self._deny("not_found", headers, actor, now)
        if not self._scope_exists(actor.tenant_id, scope, now):
            return self._deny("not_found", headers, actor, now)
        if not self._identity_current(actor) or not self._bootstrap_admin(actor):
            return self._deny("forbidden", headers, actor, self._clock())
        valid_to_text = valid_to.isoformat().replace("+00:00", "Z") if valid_to else None
        scope_text = dumps(scope)
        starts_at = valid_from.isoformat().replace("+00:00", "Z")
        request_facts = ("POST", _COLLECTION, (), subject, role.value, "S", scope,
                         starts_at if "valid_from" in body else None, valid_to_text, reason)
        fingerprint = sha256(dumps(request_facts).encode("utf-8")).hexdigest()
        key = sha256(key.encode("ascii")).hexdigest()

        def may_publish(row, state):
            at = self._clock()
            return (self._levels.get(actor.tenant_id) == "L2"
                    and self._scope_exists(actor.tenant_id, scope, at)
                    and self._state(row, self._clock()) is state
                    and self._subject_current(actor.tenant_id, subject)
                    and self._identity_current(actor) and self._bootstrap_admin(actor)
                    and (valid_to is None or self._clock() < valid_to))

        replay = self._ledger.replay(actor.tenant_id, actor.user_id, key)
        if replay is not None:
            if not compare_digest(replay["request_digest"], fingerprint):
                return self._deny("idempotency_key_reused", headers, actor, now)
            if valid_to is not None and self._clock() >= valid_to:
                return self._deny("state_conflict", headers, actor, self._clock())
            state = self._state(replay, self._clock())
            assignment_id = replay["id"]

            def replay_guard():
                return (may_publish(replay, state)
                        and self._ledger.has_event(actor.tenant_id, replay["request_ref"], assignment_id,
                                                   "role.requested", actor.user_id))

            event = self._event("role.replayed", AuditOutcome.SUCCEEDED, actor, self._clock(),
                                assignment_id, reference=replay["request_ref"], after=state.value)
            error = self._write(event, replay_guard, lambda _: None, actor, now, headers)
            return error or self._assignment_response(201, replay, state, replayed=True)

        if valid_to is not None and valid_to <= max(self._clock(), valid_from):
            return self._deny("validation_failed", headers, actor, now)

        assignment_id = str(uuid4())
        pending_record = {
            "tenant_id": actor.tenant_id, "subject_id": subject, "requester_id": actor.user_id,
            "scope": scope_text, "state": _PENDING.value, "valid_to": valid_to_text,
        }
        state = self._state(pending_record, self._clock())
        if state not in _PENDING_STATES:
            return self._deny("validation_failed", headers, actor, now)
        event = self._event("role.requested", AuditOutcome.SUCCEEDED, actor, now, assignment_id,
                            reason=reason[0], after=state.value)
        related = ()
        if role in SENSITIVE_ROLES and state is GrantStatus.PENDING_APPROVER:
            related = (self._event("escalation.raised", AuditOutcome.SUCCEEDED, actor, now,
                                   assignment_id, reason="pending_approver", reference=event.event_id,
                                   after=state.value),)

        def insert(sql):
            sql.execute(
                """
                INSERT INTO role_assignments (
                    tenant_id, id, subject_id, requester_id, role, scope,
                    starts_at, request_note, valid_to, replay_key, request_digest, state, request_ref
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (actor.tenant_id, assignment_id, subject, actor.user_id, role.value, scope_text,
                 starts_at, reason[1], valid_to_text, key, fingerprint, state.value, event.event_id),
            )

        error = self._write(event, partial(may_publish, pending_record, state), insert, actor, now,
                            headers, related_events=related)
        return error or self._assignment_response(201, self._ledger.get(actor.tenant_id, assignment_id), state)

    def _decide(self, action, assignment_id, headers, body, actor, sid, now):
        row = self._ledger.get(actor.tenant_id, assignment_id)
        if row is None:
            return self._deny("not_found", headers, actor, now)
        deny = partial(self._deny, headers=headers, actor=actor, now=now, assignment_id=assignment_id)
        is_party = actor.user_id in (row["requester_id"], row["subject_id"])
        bound_party = is_party and self._scope_bound(actor, tuple(loads(row["scope"])))
        if actor.role is not Role.EXPERT_APPROVER:
            if self._bootstrap_admin(actor) or bound_party:
                return deny("forbidden")
            return self._deny("not_found", headers, actor, now)
        if bound_party:
            return deny("separation_of_duties")
        revoke = action == "revoke"
        approve = action == "approve"
        if not self._scoped_reviewer(actor, row, now, revoke=revoke):
            return self._deny("not_found", headers, actor, now)

        before, after, event_type = _TRANSITIONS[action]

        if not self._sessions.has_fresh_step_up(sid):
            return deny("reauth_required")
        now = self._clock()
        state = self._state(row, now)
        if "if-match" not in headers:
            return deny("precondition_required")
        if headers["if-match"] != _tag(row, state):
            return deny("precondition_failed")
        reason = _reason(body.get("reason"), self._reason_codes) if (
            isinstance(body, dict) and set(body) == {"reason"}
        ) else None
        if reason is None:
            return deny("validation_failed")
        if state is not before:
            return deny("state_conflict")

        if approve and (now < datetime.fromisoformat(row["starts_at"])
                        or not self._subject_current(actor.tenant_id, row["subject_id"])):
            return deny("state_conflict")

        evidence_type = "role.granted" if revoke else "role.requested"
        evidence_ref = row["approval_ref"] if revoke else row["request_ref"]
        evidence_actor = row["approved_by"] if revoke else row["requester_id"]
        resolve = partial(self._ledger.has_event, event_type=evidence_type, actor=evidence_actor)
        if not resolve(actor.tenant_id, evidence_ref, assignment_id):
            return deny("forbidden")

        def guard():
            at = self._clock()
            return (self._state(row, at) is before
                    and (not approve or (datetime.fromisoformat(row["starts_at"]) <= at
                                        and self._subject_current(actor.tenant_id, row["subject_id"])))
                    and resolve(actor.tenant_id, evidence_ref, assignment_id)
                    and self._scoped_reviewer(actor, row, self._clock(), revoke=revoke)
                    and self._sessions.has_fresh_step_up(sid)
                    and _stored_state(row, self._clock()) is not GrantStatus.EXPIRED)

        role = Role(row["role"])
        if approve and role in SENSITIVE_ROLES:
            program, cohort, group = loads(row["scope"])
            candidate = Grant(
                grant_id=assignment_id, tenant_id=actor.tenant_id,
                grant_type=GrantType.SENSITIVE_ROLE, grantee_user_id=row["subject_id"],
                grantee_role=role, requested_by=row["requester_id"], requester_role=Role.ORG_ADMIN,
                approved_by=actor.user_id, purpose_code="ROLE_ADMIN", evidence_ref=evidence_ref,
                valid_from=datetime.fromisoformat(row["starts_at"]),
                valid_to=datetime.fromisoformat(row["valid_to"]), status=_PENDING,
                audit_ref=evidence_ref, scope=GrantScope(
                    frozenset({program}), frozenset({cohort} if cohort else ()),
                    frozenset({group} if group else ()),
                ),
            )
            result = review_grant(
                grant=candidate, actor=actor,
                as_of=now, authority_current=lambda *_: guard(), resolve_audit_reference=resolve,
                fresh_step_up=True, record_event=self._ledger.record,
            )
            if result.decision is not Decision.PERMIT:
                return _problem("unavailable" if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE
                                else "forbidden", headers)

        event = self._event(
            event_type, AuditOutcome.SUCCEEDED, actor, now,
            assignment_id, reason=reason[0], reference=evidence_ref, before=before.value,
            after=after.value,
        )

        def transition(sql):
            if revoke:
                sql.execute(
                    """
                    UPDATE role_assignments SET state = ?, version = version + 1, revoked_by = ?,
                        revoked_at = ?, revocation_ref = ?, revocation_note = ?
                    WHERE tenant_id = ? AND id = ?
                    """,
                    (after.value, actor.user_id, now.isoformat(), event.event_id, reason[1],
                     actor.tenant_id, assignment_id),
                )
            elif action == "reject":
                sql.execute(
                    """
                    UPDATE role_assignments SET state = ?, version = version + 1,
                        rejection_ref = ?, rejection_note = ? WHERE tenant_id = ? AND id = ?
                    """,
                    (after.value, event.event_id, reason[1], actor.tenant_id, assignment_id),
                )
            else:
                sql.execute(
                    """
                    UPDATE role_assignments SET state = ?, version = version + 1, approved_by = ?,
                        approval_ref = ?, approval_note = ? WHERE tenant_id = ? AND id = ?
                    """,
                    (after.value, actor.user_id, event.event_id, reason[1], actor.tenant_id, assignment_id),
                )

        revoker = self._sessions.current(sid, allow_scoped=True) if revoke else None
        error = self._write(event, guard, transition, actor, now, headers)
        if error:
            return error
        if revoke:
            try:
                self._sessions.revoke_role(actor.tenant_id, row["subject_id"], role,
                                           actor=revoker, assignment_id=assignment_id)
            except Exception:
                # The ledger has committed. Every request rechecks the captured
                # role evidence, even if eager cleanup or its audit failed.
                return deny("unavailable")
        return self._assignment_response(200, self._ledger.get(actor.tenant_id, assignment_id), after)


def create_role_assignments_handler(**bindings):
    """Bind trusted L2 facts, M01 sessions and the audited assignment ledger."""
    return _RoleAssignments(**bindings)
