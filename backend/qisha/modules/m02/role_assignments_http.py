"""Local synthetic L2 role-assignment binding for W04-03 A-06 through A-10."""

from datetime import datetime
from functools import partial
from hashlib import sha256
from http.cookies import SimpleCookie
from json import dumps, loads
from re import fullmatch
from urllib.parse import parse_qs
from uuid import uuid4

from qisha.modules.m01.contracts import RequestProof, Role, SENSITIVE_ROLES, SessionCheck
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .authority import authority_is_current
from .grants_http import _covers, _response_list, _scope, _scope_fields, _utc
from .policy import (
    Action, CANONICAL_BUNDLE, Decision, Grant, GrantScope, GrantStatus, GrantType,
    Principal, ReasonCode, Scope, review_grant, role_switch_decision,
)
from .recovery_http import _json, _problem, _reason, _session_id, _uuid


_COLLECTION = "/api/v1/role-assignments"
_ROLE_SWITCH = "/api/v1/session/role-switch"
_MY_ACTIONS = "/api/v1/policy/my-actions"
_SCOPE_CODES = {Scope.OWN: "O", Scope.ASSIGNED: "S", Scope.TENANT: "I"}
_DECISION = _COLLECTION + r"/([^/]+)/(approve|reject|revoke)"
_PENDING = GrantStatus.AWAITING_DECISION
_ACTIVE = GrantStatus.ACTIVE
_TRANSITIONS = {
    "approve": (_PENDING, _ACTIVE, "role.granted"),
    "reject": (_PENDING, GrantStatus.REJECTED, "role.rejected"),
    "revoke": (_ACTIVE, GrantStatus.REVOKED, "role.revoked"),
}


def _state(row, now):
    state = GrantStatus(row["state"])
    if state in (_PENDING, _ACTIVE) and row["valid_to"] is not None:
        if now >= datetime.fromisoformat(row["valid_to"]):
            return GrantStatus.EXPIRED
    return state


def _representation(row, now):
    return {
        "id": row["id"], "subject_user_id": row["subject_id"], "role": row["role"],
        "scope": _scope_fields(loads(row["scope"])), "scope_level": "S",
        "state": _state(row, now).value, "valid_from": row["starts_at"], "valid_to": row["valid_to"],
        "requested_by": row["requester_id"],
        "approved_by": row["approved_by"], "audit_ref": row["approval_ref"],
        "version": row["version"],
    }


class _RoleAssignments:
    def __init__(self, *, sessions, clock, identities, tenant_data_levels, bootstrap_roles,
                 staff_assignments, current_authority, current_revocation_authority,
                 reason_codes, ledger):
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

    def _active_assignments(self, tenant, user, now):
        return (
            row for row in self._ledger.list(tenant, user)
            if _state(row, now) is _ACTIVE and self._ledger.has_event(
                tenant, row["approval_ref"], row["id"], "role.granted", row["approved_by"]
            )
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

    def _subject_current(self, tenant, subject):
        identity = self._identities.get((tenant, subject))
        return (getattr(identity, "tenant_id", None), getattr(identity, "user_id", None)) == (tenant, subject)

    def _bootstrap_admin(self, actor):
        return (actor.role is Role.ORG_ADMIN and
                Role.ORG_ADMIN in self._bootstrap.get((actor.tenant_id, actor.user_id), ()))

    def _scoped_reviewer(self, actor, row, now, *, revoke=False):
        if actor.role is not Role.EXPERT_APPROVER:
            return False
        if CANONICAL_BUNDLE.cell(actor.role, "R02", Action.APPROVE) is None:
            return False
        parties = frozenset({row["requester_id"], row["subject_id"]})
        if actor.user_id in parties:
            return False
        scope = loads(row["scope"])
        key = (actor.tenant_id, actor.user_id)
        if actor.role not in self._bootstrap.get(key, ()) and not any(
            assignment["role"] == actor.role.value and _covers(loads(assignment["scope"]), scope)
            for assignment in self._active_assignments(*key, now)
        ):
            return False
        if not any(
            (staff.tenant_id, staff.user_id) == key and staff.duty == "reviewer"
            and (staff.program_id, staff.cohort_id, staff.group_id) == tuple(scope)
            and staff.valid_from <= now
            and (staff.valid_until is None or now < staff.valid_until)
            and (staff.revoked_at is None or now < staff.revoked_at)
            for staff in self._staff
        ):
            return False
        lookup = self._revocation_authority if revoke else self._authority
        try:
            authority = lookup(*key)
        except Exception:
            return False
        return authority_is_current(
            authority=authority, tenant_id=actor.tenant_id, user_id=actor.user_id,
            role=actor.role, scope_ref=next(value for value in reversed(scope) if value is not None),
            auth_epoch=actor.auth_epoch, as_of=now, forbidden_persons=parties,
        )

    def __call__(self, method, path, headers, body=None):
        headers = {name.lower(): value for name, value in headers.items()}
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
            actor = self._sessions.current(sid)
            if actor is None:
                return self._deny("unauthenticated", headers, actor, now)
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
            check = self._sessions.check_unsafe(sid, proof)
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
        key = (actor.tenant_id, actor.user_id)
        bootstrapped = actor.role in self._bootstrap.get(key, ())
        role_scopes = tuple(
            loads(row["scope"]) for row in self._active_assignments(*key, now)
            if row["role"] == actor.role.value
        )
        has_staff_scope = any(
            (staff.tenant_id, staff.user_id) == key
            and staff.program_id is not None and staff.cohort_id is not None
            and staff.valid_from <= now
            and (staff.valid_until is None or now < staff.valid_until)
            and (staff.revoked_at is None or now < staff.revoked_at)
            and (bootstrapped or any(_covers(scope, (staff.program_id, staff.cohort_id, staff.group_id))
                                     for scope in role_scopes))
            for staff in self._staff
        )
        scopes = {Scope.OWN}
        if bootstrapped:
            scopes.add(Scope.TENANT)
        if has_staff_scope:
            scopes.add(Scope.ASSIGNED)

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

        result = role_switch_decision(
            principal=Principal(actor.tenant_id, actor.user_id, actor.role, sid, actor.auth_epoch),
            target_role=target, assigned_roles=self.assigned_roles(actor), as_of=now,
            fresh_step_up=self._sessions.has_fresh_step_up(sid), record_event=self._ledger.record,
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
            }.get(switched.reason_code, "forbidden")
            return _problem(code, headers)
        self._identities[actor.tenant_id, actor.user_id] = switched.identity
        issued = switched.session
        cookie = SimpleCookie()
        cookie[issued.cookie.name] = issued.identifier
        value = cookie[issued.cookie.name]
        value["path"] = issued.cookie.path
        value["secure"] = issued.cookie.secure
        value["httponly"] = issued.cookie.http_only
        value["samesite"] = issued.cookie.same_site
        return _json(200, {
            "state": "active", "user_id": actor.user_id, "active_role": target.value,
            "available_roles": sorted(role.value for role in self.assigned_roles(switched.identity)),
            "csrf_token": issued.csrf_token,
        }, **{"Set-Cookie": value.OutputString()})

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

    def _write(self, event, guard, mutate, actor, now, headers):
        result = self._ledger.write(
            event, authorize=guard, mutate=mutate,
            denied_event=lambda reason: self._event(
                "access.denied", AuditOutcome.DENIED, actor, now, event.resource_id, reason=reason
            ),
        )
        if result["outcome"] == AuditOutcome.SUCCEEDED.value:
            return None
        code = "forbidden" if result.get("reason_code") == "authorization_denied" else "unavailable"
        return _problem(code, headers)

    def _list(self, query, headers, actor, now):
        filters = parse_qs(query, keep_blank_values=True)
        if set(filters) - {"state", "subject_user_id", "role"} or any(
            len(values) != 1 for values in filters.values()
        ):
            return self._deny("unknown_parameter", headers, actor, now)
        subject, role, state = (filters.get(key, [None])[0]
                                for key in ("subject_user_id", "role", "state"))
        if ((subject is not None and _uuid(subject) is None)
                or (role is not None and role not in {item.value for item in Role})
                or (state is not None and state not in {item.value for item in GrantStatus})):
            return self._deny("validation_failed", headers, actor, now)
        admin = self._bootstrap_admin(actor)
        return _response_list([
            _representation(row, now) for row in self._ledger.list(actor.tenant_id, _uuid(subject))
            if (admin or row["subject_id"] == actor.user_id or self._scoped_reviewer(actor, row, now))
            and (role is None or row["role"] == role)
            and (state is None or _state(row, now).value == state)
        ])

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
                or (valid_to is not None and valid_to <= max(now, valid_from))):
            return self._deny("validation_failed", headers, actor, now)
        if _uuid(actor.user_id) != actor.user_id or not self._subject_current(actor.tenant_id, subject):
            return self._deny("not_found", headers, actor, now)
        if not any(staff.tenant_id == actor.tenant_id
                   and _covers(scope, (staff.program_id, staff.cohort_id, staff.group_id))
                   for staff in self._staff):
            return self._deny("not_found", headers, actor, now)
        valid_to_text = valid_to.isoformat().replace("+00:00", "Z") if valid_to else None
        scope_text = dumps(scope)
        starts_at = valid_from.isoformat().replace("+00:00", "Z")
        request_facts = (subject, role.value, scope, starts_at if "valid_from" in body else None,
                         valid_to_text, reason)
        digest = sha256(dumps(request_facts).encode("utf-8")).hexdigest()
        key = sha256(key.encode("ascii")).hexdigest()
        replay = self._ledger.replay(actor.tenant_id, actor.user_id, key)
        if replay is not None:
            if replay["request_digest"] != digest:
                return self._deny("idempotency_key_reused", headers, actor, now)
            return _json(201, _representation(replay, now), **{"Idempotent-Replayed": "true"})

        assignment_id = str(uuid4())
        event = self._event("role.requested", AuditOutcome.SUCCEEDED, actor, now, assignment_id,
                            reason=reason[0], after=_PENDING.value)

        def insert(sql):
            sql.execute(
                """
                INSERT INTO role_assignments (
                    tenant_id, id, subject_id, requester_id, role, scope,
                    starts_at, request_note, valid_to, replay_key, request_digest, state, request_ref
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (actor.tenant_id, assignment_id, subject, actor.user_id, role.value, scope_text,
                 starts_at, reason[1], valid_to_text, key, digest, _PENDING.value, event.event_id),
            )

        error = self._write(event, lambda: self._bootstrap_admin(actor), insert, actor, now, headers)
        return error or _json(201, _representation(self._ledger.get(actor.tenant_id, assignment_id), now))

    def _decide(self, action, assignment_id, headers, body, actor, sid, now):
        row = self._ledger.get(actor.tenant_id, assignment_id)
        if row is None:
            return self._deny("not_found", headers, actor, now)
        deny = partial(self._deny, headers=headers, actor=actor, now=now, assignment_id=assignment_id)
        if actor.role is not Role.EXPERT_APPROVER:
            if self._bootstrap_admin(actor) or row["subject_id"] == actor.user_id:
                return deny("forbidden")
            return self._deny("not_found", headers, actor, now)
        if actor.user_id in (row["requester_id"], row["subject_id"]):
            return deny("separation_of_duties")
        revoke = action == "revoke"
        approve = action == "approve"
        if not self._scoped_reviewer(actor, row, now, revoke=revoke):
            return self._deny("not_found", headers, actor, now)

        before, after, event_type = _TRANSITIONS[action]

        def guard():
            at = self._clock()
            return (self._scoped_reviewer(actor, row, at, revoke=revoke)
                    and self._sessions.has_fresh_step_up(sid)
                    and _state(row, at) is before
                    and (not approve or self._subject_current(actor.tenant_id, row["subject_id"])))

        if not self._sessions.has_fresh_step_up(sid):
            return deny("reauth_required")
        if "if-match" not in headers:
            return deny("precondition_required")
        if headers["if-match"] != f'"{row["id"]}:{row["version"]}"':
            return deny("precondition_failed")
        reason = _reason(body.get("reason"), self._reason_codes) if (
            isinstance(body, dict) and set(body) == {"reason"}
        ) else None
        if reason is None:
            return deny("validation_failed")
        if _state(row, now) is not before:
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
                grant=candidate, actor=Principal(actor.tenant_id, actor.user_id, actor.role, sid,
                                                 actor.auth_epoch),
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
                        revoked_at = ?, revocation_ref = ? WHERE tenant_id = ? AND id = ?
                    """,
                    (after.value, actor.user_id, now.isoformat(), event.event_id,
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
                        approval_ref = ? WHERE tenant_id = ? AND id = ?
                    """,
                    (after.value, actor.user_id, event.event_id, actor.tenant_id, assignment_id),
                )

        error = self._write(event, guard, transition, actor, now, headers)
        if error:
            return error
        if revoke:
            self._sessions.revoke_role(actor.tenant_id, row["subject_id"], role, actor=actor)
        return _json(200, _representation(self._ledger.get(actor.tenant_id, assignment_id), now))


def create_role_assignments_handler(**bindings):
    """Bind trusted L2 facts, M01 sessions and the audited assignment ledger."""
    return _RoleAssignments(**bindings)
