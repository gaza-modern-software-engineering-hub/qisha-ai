"""Bind the local skill definition endpoints to M01 and the R07 policy."""

from contextlib import contextmanager

from . import policy
from .http_request import normalized_headers, session_id, unsafe_request_problem


_DUTY = {
    policy.Role.TRAINER: "trainer",
    policy.Role.EXPERT_APPROVER: "reviewer",
    policy.Role.TRAINING_MANAGER: "manager",
    policy.Role.ME_OFFICER: "me",
}
_FEATURES = policy.FeatureFlags(False, False, False)


class SkillDefinitionAccess:
    normalize_headers = staticmethod(normalized_headers)
    policy_version = policy.POLICY_VERSION

    def __init__(self, sessions, assignments, record_event):
        self._sessions = sessions
        self._assignments = assignments
        self._record = record_event

    def _principal(self, identifier):
        identity = self._sessions.current(identifier, allow_scoped=True)
        if identity is None:
            return None
        return policy.Principal(
            identity.tenant_id, identity.user_id, identity.role, identifier, identity.auth_epoch,
        )

    @contextmanager
    def session(self, headers, *, write):
        identifier = session_id(headers.get("cookie", ""))
        with self._sessions.credential_change():
            actor = self._principal(identifier)
            failure = None
            if actor is None:
                failure = "unauthenticated"
            elif write:
                failure = unsafe_request_problem(
                    self._sessions, identifier, headers, allow_scoped=True,
                )
            yield (None if failure else actor), failure

    def current(self, actor):
        return actor is not None and self._principal(actor.session_id) == actor

    @staticmethod
    def resource_type(kind):
        return "R08" if kind in ("instruments", "attempt-policies") else "R07"

    def default_scope(self, actor, now):
        """Resolve an omitted scope only from one exact current Trainer assignment."""
        if actor.active_role is not policy.Role.TRAINER:
            return None
        facts = policy._assignment_facts(self._assignments, actor, "trainer", now)
        if facts is None:
            return None
        scopes = [scope for scope in facts if self._sessions.role_covers(actor, scope)]
        return scopes[0] if len(scopes) == 1 else None

    @staticmethod
    def _resource(actor, scope, definition_id, state, drafter, kind):
        program, cohort, group = scope
        return policy.Resource(
            actor.tenant_id, SkillDefinitionAccess.resource_type(kind), definition_id, program, cohort, None, state, "L2",
            group_id=group, created_by=drafter,
        )

    def fault(self, actor, *, scope, definition_id, state, drafter, action, now, kind="skills"):
        if not self.current(actor):
            return "unauthenticated"
        if not isinstance(scope, tuple) or len(scope) != 3 or not scope[0]:
            return "not_found" if action == policy.Action.READ else "forbidden"
        action = policy.Action(action)
        if action is policy.Action.APPROVE and not drafter:
            return "forbidden"
        # Trainee name-only reads require their own program and projection binding.
        duty = _DUTY.get(actor.active_role)
        if duty is None:
            return "not_found" if action is policy.Action.READ else "forbidden"
        resource = self._resource(actor, scope, definition_id, state, drafter, kind)
        if action in (policy.Action.CREATE, policy.Action.UPDATE):
            author = policy.Role.ME_OFFICER if kind == "attempt-policies" else policy.Role.TRAINER
            if actor.active_role is not author:
                return "forbidden"
        covered = self._sessions.role_covers(actor, scope)
        reviewers = frozenset()
        if action is policy.Action.APPROVE and covered:
            try:
                reviewers = self._assignments.eligible_reviewers(
                    tenant_id=actor.tenant_id, scope=scope, kind=kind, as_of=now,
                )
            except Exception:
                return "unavailable"
        result = policy.authorize(
            principal=actor,
            resource=resource,
            action=action,
            purpose=kind if resource.resource_type == "R08" else "skill_definition",
            as_of=now,
            features=_FEATURES,
            assignments=self._assignments if covered else None,
            assignment_duty=duty,
            grant=None,
            resolve_audit_reference=None,
            authority_current=None,
            fresh_step_up=(
                action is policy.Action.APPROVE
                and self._sessions.has_fresh_step_up(actor.session_id)
            ),
            artifact_parties=frozenset({drafter}) if drafter is not None else frozenset(),
            eligible_reviewers=reviewers,
            record_event=self._record,
        )
        if result.policy_version != self.policy_version:
            return "unavailable"
        if result.reason_code in (
            policy.ReasonCode.AUDIT_UNAVAILABLE,
            policy.ReasonCode.EVIDENCE_UNAVAILABLE,
        ):
            return "unavailable"
        if result.decision is policy.Decision.PERMIT:
            obligations = result.obligations
            if (
                not isinstance(obligations, policy.Obligations)
                or obligations.audit_required is not True
                or obligations.synthetic_label_required is not True
                or obligations.scope_predicate.tenant_id != actor.tenant_id
                or obligations.scope_predicate.user_id != actor.user_id
            ):
                return "forbidden"
            return None
        if result.decision is policy.Decision.REAUTH_REQUIRED:
            return "reauth_required"
        if result.reason_code is policy.ReasonCode.COI:
            return "separation_of_duties"
        if result.reason_code is policy.ReasonCode.STATE_DENIED:
            if action is policy.Action.UPDATE:
                if actor.user_id != drafter:
                    return "forbidden"
                return "definition_immutable" if state in ("approved", "retired") else "state_conflict"
            return "state_conflict"
        if result.decision is policy.Decision.NOT_FOUND or (
            action in (policy.Action.CREATE, policy.Action.APPROVE, policy.Action.UPDATE)
            and result.reason_code is policy.ReasonCode.SCOPE_DENIED
        ):
            return "not_found"
        return "forbidden"

    def publication_failure(self, actor, *, scope, definition_id, state, drafter, action, now, kind="skills"):
        """Revalidate session, role scope, assignment, drafter, and step-up before publishing."""
        return self.fault(
            actor, scope=scope, definition_id=definition_id, state=state,
            drafter=drafter, action=action, now=now, kind=kind,
        )
