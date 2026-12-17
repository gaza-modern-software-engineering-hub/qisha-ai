"""Bind local roster routes to M01 sessions and the M02 R05 policy."""

from qisha.modules.m01.contracts import RequestProof, Role, SessionCheck

from .policy import (
    POLICY_VERSION, Action, Decision, FeatureFlags, Principal, ReasonCode, Resource,
    _within_scope, authorize,
)


_DUTIES = {
    Role.TRAINING_MANAGER: "manager",
    Role.TRAINER: "trainer",
    Role.ME_OFFICER: "me",
}


class _AssignmentSnapshot:
    def __init__(self, rows):
        self.rows = tuple(rows)

    def assignments(self, **kwargs):
        return self.rows


class LocalRosterAccess:
    policy_version = POLICY_VERSION

    def __init__(self, *, sessions, assignments, record_event):
        self._sessions = sessions
        self._assignments = assignments
        self._record = record_event

    def session_guard(self):
        """Keep the local session current while the roster event and write publish."""
        return self._sessions.credential_change()

    def authenticate(self, session_id, headers, *, unsafe):
        if unsafe:
            proof = RequestProof(
                headers.get("x-csrf-token"), headers.get("origin"),
                headers.get("referer"), headers.get("sec-fetch-site"),
            )
            check = self._sessions.check_unsafe(session_id, proof, allow_scoped=True)
            if check is not SessionCheck.ALLOWED:
                return None, "csrf_rejected" if check is SessionCheck.CSRF_REJECTED else "unauthenticated"
        actor = self._sessions.current(session_id, allow_scoped=True)
        if actor is None:
            return None, "unauthenticated"
        return Principal(actor.tenant_id, actor.user_id, actor.role, session_id, actor.auth_epoch), None

    def current(self, actor):
        identity = self._sessions.current(actor.session_id, allow_scoped=True)
        return identity is not None and (identity.tenant_id, identity.user_id, identity.role,
                                         identity.auth_epoch) == (
            actor.tenant_id, actor.user_id, actor.active_role, actor.auth_epoch,
        )

    @staticmethod
    def _resource(actor, scope, resource_id, state):
        return Resource(
            actor.tenant_id, "R05", resource_id, scope["program_id"], scope["cohort_id"],
            None, state, "L2", group_id=scope["group_id"],
        )

    def _role_covers(self, actor, scope):
        return self._sessions.role_covers(actor, (scope["program_id"], scope["cohort_id"], scope["group_id"]))

    def permit(self, actor, *, scope, resource_id, state, action, now):
        action = Action(action)
        role_bound = self._role_covers(actor, scope)
        # M&E creation is reserved for the committed T-02 import route.
        local_creation_allowed = action is not Action.CREATE or actor.active_role is Role.TRAINING_MANAGER
        result = authorize(
            principal=actor,
            resource=self._resource(actor, scope, resource_id, state),
            action=action, purpose="roster_management", as_of=now,
            features=FeatureFlags(False, False, False),
            assignments=self._assignments if role_bound and local_creation_allowed else None,
            assignment_duty=_DUTIES.get(actor.active_role), grant=None,
            resolve_audit_reference=None,
            fresh_step_up=action is Action.APPROVE and self._sessions.has_fresh_step_up(actor.session_id),
            authority_current=None, artifact_parties=frozenset(), eligible_reviewers=frozenset(),
            record_event=self._record,
        )
        if result.decision is Decision.PERMIT:
            return None
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            return "unavailable"
        if result.decision is Decision.REAUTH_REQUIRED:
            return "reauth_required"
        return "not_found" if result.decision is Decision.NOT_FOUND else "forbidden"

    def publication_failure(self, actor, *, scope, resource_id, state, action, clock, verify_binding):
        if not self.current(actor):
            return "unauthenticated"
        failure = self.permit(
            actor, scope=scope, resource_id=resource_id, state=state, action=action, now=clock(),
        )
        if failure is not None:
            return failure if self.current(actor) else "unauthenticated"
        # Materialize even lazy readers under the assignment fence. Sample time
        # after the final database round trip and the identity lookups.
        snapshot = _AssignmentSnapshot(self._assignments.assignments(
            tenant_id=actor.tenant_id, user_id=actor.user_id, as_of=clock(),
        ))
        verify_binding()
        if not self.current(actor):
            return "unauthenticated"
        if not self._role_covers(actor, scope):
            return "forbidden"
        if action == Action.APPROVE and not self._sessions.has_fresh_step_up(actor.session_id):
            return "reauth_required"
        if not _within_scope(
            reader=snapshot, principal=actor, resource=self._resource(actor, scope, resource_id, state),
            duty=_DUTIES.get(actor.active_role), as_of=clock(),
        ):
            return "forbidden"
        return None

    @staticmethod
    def pseudonyms_only(actor):
        return actor.active_role is Role.TRAINER
