"""M01 session and canonical M02 policy binding for the local M03 create adapter."""

from contextlib import contextmanager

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
        with self.sessions.credential_change():
            problem = unsafe_request_problem(self.sessions, identifier, headers)
            identity = self.sessions.current(identifier) if problem is None else None
            if identity is None:
                yield None, problem or "unauthenticated"
                return
            yield policy.Principal(
                identity.tenant_id, identity.user_id, identity.role, identifier, identity.auth_epoch
            ), None

    def authorize(self, actor, program_id, state, operation, now):
        resource = policy.Resource(
            tenant_id=actor.tenant_id, resource_type="R03", resource_id=program_id,
            program_id=program_id, cohort_id=None, owner_id=None, state=state, privacy_level="L2",
        )
        result = policy.authorize(
            principal=actor, resource=resource, action=policy.Action.CREATE, purpose=operation,
            as_of=now, features=_FEATURES, assignments=None, assignment_duty=None, grant=None,
            resolve_audit_reference=None, fresh_step_up=False, authority_current=None,
            artifact_parties=frozenset(), eligible_reviewers=frozenset(),
            record_event=self.record_audit,
        )
        if result.decision is not policy.Decision.PERMIT:
            if result.reason_code is policy.ReasonCode.AUDIT_UNAVAILABLE:
                return None, "unavailable"
            code = {
                policy.Decision.NOT_FOUND: "not_found",
                policy.Decision.REAUTH_REQUIRED: "reauth_required",
            }.get(result.decision, "forbidden")
            return None, code

        obligations = result.obligations
        scope = obligations.scope_predicate
        if (scope.kind is not policy.Scope.TENANT or scope.tenant_id != actor.tenant_id
                or obligations.request_only or obligations.suppress_required
                or obligations.projection_profile != "P-META"):
            return None, "forbidden"
        return scope, None
