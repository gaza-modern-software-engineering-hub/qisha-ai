"""M01 session and canonical M02 policy binding for the local M03 create adapter."""

from contextlib import ExitStack, contextmanager

from . import policy
from .http_request import normalized_headers, session_id, unsafe_request_problem


_FEATURES = policy.FeatureFlags(nlp_enabled=False, l3_enabled=False, export_enabled=False)


class LocalProgramCreateAccess:
    """Provide a session fence and institution-scoped R03 create decisions to M03."""

    normalize_headers = staticmethod(normalized_headers)
    policy_version = policy.POLICY_VERSION

    def __init__(self, sessions, record_audit):
        self.sessions = sessions
        self.record_audit = record_audit

    @contextmanager
    def session(self, headers):
        identifier = session_id(headers.get("cookie", ""))
        with ExitStack() as fence:
            try:
                fence.enter_context(self.sessions.credential_change())
                problem = unsafe_request_problem(self.sessions, identifier, headers)
                actor = self._actor(identifier) if problem is None else None
            except Exception:
                actor, problem = None, "unavailable"
            yield actor, problem or ("unauthenticated" if actor is None else None)

    def _actor(self, identifier):
        identity = self.sessions.current(identifier)
        if identity is None:
            return None
        return policy.Principal(
            identity.tenant_id, identity.user_id, identity.role, identifier, identity.auth_epoch
        )

    def current(self, actor):
        """Recheck the same session and active authority after trusted callbacks."""
        try:
            return self._actor(actor.session_id) == actor
        except Exception:
            return False

    def _record_decision(self, event):
        result = self.record_audit(event)
        return result is None or result is True

    def authorize(self, actor, program_id, state, operation, now):
        resource = policy.Resource(
            tenant_id=actor.tenant_id, resource_type="R03", resource_id=program_id,
            program_id=program_id, cohort_id=None, owner_id=None, state=state, privacy_level="L2",
        )
        if not self.current(actor):
            return None, "unauthenticated"
        try:
            result = policy.authorize(
                principal=actor, resource=resource, action=policy.Action.CREATE, purpose=operation,
                as_of=now, features=_FEATURES, assignments=None, assignment_duty=None, grant=None,
                resolve_audit_reference=None, fresh_step_up=False, authority_current=None,
                artifact_parties=frozenset(), eligible_reviewers=frozenset(),
                record_event=self._record_decision,
            )
        except Exception:
            return None, "unavailable"
        if not isinstance(result, policy.PolicyResult) or result.policy_version != self.policy_version:
            return None, "unavailable"
        if not self.current(actor):
            return None, "unauthenticated"
        if result.decision is not policy.Decision.PERMIT:
            if result.reason_code in (policy.ReasonCode.AUDIT_UNAVAILABLE, policy.ReasonCode.EVIDENCE_UNAVAILABLE):
                return None, "unavailable"
            code = {
                policy.Decision.NOT_FOUND: "not_found",
                policy.Decision.REAUTH_REQUIRED: "reauth_required",
            }.get(result.decision, "forbidden")
            return None, code

        obligations = result.obligations
        if not isinstance(obligations, policy.Obligations):
            return None, "unavailable"
        scope = obligations.scope_predicate
        expected_programs = frozenset() if program_id is None else frozenset({program_id})
        if (not isinstance(scope, policy.ScopePredicate) or scope.kind is not policy.Scope.TENANT
                or actor.role is not policy.Role.TRAINING_MANAGER
                or type(scope.tenant_id) is not str or scope.tenant_id != actor.tenant_id
                or type(scope.user_id) is not str or scope.user_id != actor.user_id
                or type(scope.program_ids) is not frozenset or scope.program_ids != expected_programs
                or any(type(ids) is not frozenset or ids for ids in (scope.cohort_ids, scope.group_ids))
                or scope.duty is not None or scope.allow_ungrouped_group is not False
                or scope.allowed_states is not None or scope.redaction_status is not None
                or obligations.request_only is not False or obligations.suppress_required is not False
                or obligations.audit_required is not True or obligations.synthetic_label_required is not True
                or obligations.rotate_session_required is not False or obligations.projection_profile != "P-META"):
            return None, "forbidden"
        return scope, None
