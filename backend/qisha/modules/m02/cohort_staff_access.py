"""Current M01 identity and M02 policy binding for W04 P-10 through P-14."""

from contextlib import contextmanager
from dataclasses import replace

from qisha.modules.m12.contracts import AuditOutcome

from . import policy
from .http_request import normalized_headers, session_id, unsafe_request_problem


_FEATURES = policy.FeatureFlags(nlp_enabled=False, l3_enabled=False, export_enabled=False)
_ENDPOINTS = {
    "P-10": ("R03", policy.Action.READ),
    "P-11": ("R03", policy.Action.CREATE),
    "P-12": ("R04", policy.Action.READ),
    "P-13": ("R04", policy.Action.CREATE),
    "P-14": ("R04", policy.Action.UPDATE),
}
_ROLE_DUTIES = {
    policy.Role.TRAINING_MANAGER: "manager",
    policy.Role.TRAINER: "trainer",
    policy.Role.ME_OFFICER: "me",
    policy.Role.EXPERT_APPROVER: "reviewer",
}
# W04-04 role definitions and W04-03 API-AS-07. A duty confers neither
# an account role nor an independent grant.
_DUTY_ROLES = {
    "manager": (policy.Role.TRAINING_MANAGER,),
    "trainer": (policy.Role.TRAINER,),
    "me": (policy.Role.ME_OFFICER,),
    "reviewer": (policy.Role.TRAINING_MANAGER, policy.Role.ME_OFFICER,
                 policy.Role.EXPERT_APPROVER),
    "assessor": (policy.Role.TRAINER,),
}


class LocalCohortStaffAccess:
    """Fence local session changes and check current scoped role evidence."""

    normalize_headers = staticmethod(normalized_headers)
    policy_version = policy.POLICY_VERSION
    duties = frozenset(_DUTY_ROLES)

    def __init__(self, sessions):
        self.sessions = sessions

    def _actor(self, identifier):
        identity = self.sessions.current(identifier, allow_scoped=True)
        if (identity is None or not isinstance(identity.role, policy.Role)
                or type(identity.auth_epoch) is not int or identity.auth_epoch < 1
                or not all(type(value) is str and value and value == value.strip()
                           and value.isprintable() for value in (identity.tenant_id, identity.user_id))):
            return None
        return policy.Principal(
            identity.tenant_id, identity.user_id, identity.role, identifier, identity.auth_epoch,
        )

    @contextmanager
    def session(self, headers, *, unsafe):
        identifier = session_id(headers.get("cookie", ""))
        # Match BL-023 lock ordering. Hold M01 before starting an M03 transaction.
        with self.sessions.credential_change():
            actor = self._actor(identifier)
            problem = None
            if actor is None:
                problem = "unauthenticated"
            elif unsafe:
                problem = unsafe_request_problem(self.sessions, identifier, headers, allow_scoped=True)
            yield actor, problem

    def authorize(self, actor, operation, cohort, assignments, clock, record, *, owns_assignment):
        if self._actor(actor.session_id) != actor:
            return None, "unauthenticated"
        resource_type, action = _ENDPOINTS[operation]
        scope_key = (cohort["program_id"], cohort["id"], None)
        role_scope = None if actor.role is policy.Role.ORG_ADMIN else scope_key
        if not self.sessions.role_covers(actor, role_scope):
            return None, "not_found"
        if self._actor(actor.session_id) != actor:
            return None, "unauthenticated"
        resource = policy.Resource(
            tenant_id=actor.tenant_id, resource_type=resource_type, resource_id=cohort["id"],
            program_id=cohort["program_id"], cohort_id=cohort["id"],
            owner_id=actor.user_id if owns_assignment else None,
            state=cohort["status"], privacy_level="L2",
        )

        def record_decision(event):
            if event.outcome is AuditOutcome.DENIED:
                record(replace(event, resource_id=None))
            return True

        # Evaluate assignment expiry after the current session and role lookups.
        result = policy.authorize(
            principal=actor, resource=resource, action=action, purpose=operation, as_of=clock(),
            features=_FEATURES, assignments=assignments, assignment_duty=_ROLE_DUTIES.get(actor.role),
            grant=None, resolve_audit_reference=None, fresh_step_up=False, authority_current=None,
            artifact_parties=frozenset(), eligible_reviewers=frozenset(), record_event=record_decision,
        )
        if result.reason_code in (policy.ReasonCode.AUDIT_UNAVAILABLE,
                                  policy.ReasonCode.EVIDENCE_UNAVAILABLE):
            return None, "unavailable"
        if (result.decision is policy.Decision.NOT_FOUND
                or result.reason_code is policy.ReasonCode.SCOPE_DENIED):
            return None, "not_found"
        if result.decision is not policy.Decision.PERMIT:
            return None, "forbidden"
        obligations = result.obligations
        scope = obligations.scope_predicate
        if (scope.tenant_id != actor.tenant_id or scope.user_id != actor.user_id
                or scope.cohort_ids != frozenset({cohort["id"]})
                or scope.program_ids != frozenset({cohort["program_id"]}) or scope.group_ids
                or obligations.request_only or obligations.suppress_required
                or obligations.audit_required is not True or obligations.synthetic_label_required is not True
                or obligations.projection_profile != "P-META"):
            return None, "forbidden"
        return scope.kind.value, None

    def staff_eligible(self, tenant, user, duty, cohort):
        account = self.sessions.current_account(tenant, user)
        if account is None:
            return False
        scope = (cohort["program_id"], cohort["id"], None)
        return any(self.sessions.role_covers(replace(account, role=role), scope)
                   for role in _DUTY_ROLES[duty])
