"""Bind M01 sessions and M02 scope decisions to the local P-10..P-14 adapter."""

from dataclasses import replace

from qisha.modules.m12.contracts import AuditOutcome

from . import policy
from .http_request import local_request_principal, normalized_headers


_FEATURES = policy.FeatureFlags(nlp_enabled=False, l3_enabled=False, export_enabled=False)
_ENDPOINTS = {
    "P-10": ("R03", policy.Action.READ),
    "P-11": ("R03", policy.Action.CREATE),
    "P-12": ("R04", policy.Action.READ),
    "P-13": ("R04", policy.Action.CREATE),
    "P-14": ("R04", policy.Action.UPDATE),
}
_DUTIES = {
    policy.Role.TRAINING_MANAGER: "manager",
    policy.Role.TRAINER: "trainer",
    policy.Role.ME_OFFICER: "me",
    policy.Role.EXPERT_APPROVER: "reviewer",
}


class LocalCohortStaffAccess:
    """Use live assignment facts for every request, including idempotent replay."""

    normalize_headers = staticmethod(normalized_headers)
    policy_version = policy.POLICY_VERSION

    def __init__(self, sessions, record_audit):
        self.sessions = sessions
        self.record_audit = record_audit

    def session(self, headers, *, unsafe):
        return local_request_principal(self.sessions, headers, unsafe=unsafe)

    def authorize(self, actor, operation, cohort, assignments, now, *, owns_assignment=False):
        resource_type, action = _ENDPOINTS[operation]
        resource = policy.Resource(
            tenant_id=actor.tenant_id, resource_type=resource_type, resource_id=cohort["id"],
            program_id=cohort["program_id"], cohort_id=cohort["id"],
            owner_id=actor.user_id if owns_assignment else None,
            state=cohort.get("status") or "active", privacy_level="L2",
        )
        duty = _DUTIES.get(actor.role)
        if operation == "P-10" and actor.role is policy.Role.EXPERT_APPROVER:
            if policy._within_scope(reader=assignments, principal=actor, resource=resource,
                                    duty="assessor", as_of=now):
                duty = "assessor"
        result = policy.authorize(
            principal=actor, resource=resource, action=action, purpose=operation, as_of=now,
            features=_FEATURES, assignments=assignments, assignment_duty=duty, grant=None,
            resolve_audit_reference=None, fresh_step_up=False, authority_current=None,
            artifact_parties=frozenset(), eligible_reviewers=frozenset(),
            record_event=self.record_decision,
        )
        if result.reason_code is policy.ReasonCode.AUDIT_UNAVAILABLE:
            return False, "unavailable"
        if (result.decision is policy.Decision.NOT_FOUND
                or result.reason_code is policy.ReasonCode.SCOPE_DENIED):
            return False, "not_found"
        if result.decision is not policy.Decision.PERMIT:
            return False, "forbidden"
        obligations = result.obligations
        scope = obligations.scope_predicate
        if (scope.tenant_id != actor.tenant_id or cohort["id"] not in scope.cohort_ids
                or cohort["program_id"] not in scope.program_ids
                or obligations.request_only or obligations.suppress_required
                or obligations.projection_profile != "P-META"):
            return False, "forbidden"
        return scope.kind is policy.Scope.OWN, None

    def record_decision(self, event):
        if event.outcome is AuditOutcome.DENIED:
            event = replace(event, resource_id=None)
        return self.record_audit(event)

    @staticmethod
    def is_staff(identity, tenant, user):
        return (identity is not None and identity.tenant_id == tenant
                and identity.user_id == user and isinstance(identity.role, policy.Role)
                and identity.role is not policy.Role.TRAINEE)
