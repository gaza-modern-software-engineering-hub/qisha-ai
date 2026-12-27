"""Canonical M02 approval authority for the assigned C-06 reviewer."""

from qisha.modules.m01.contracts import Role
from qisha.modules.m01.ports import postgres_step_up_deadline, resolve_staff_party, resolve_staff_person

from .governance_postgres import current_grants
from .policy import (
    Action, Decision, FeatureFlags, GrantScope, GrantType, Principal, ReasonCode, Resource, authorize,
)
from .postgres_authority import current_session


_PURPOSE = "REVIEW_DECISION"
_DELEGATED_ROLES = frozenset({Role.TRAINING_MANAGER, Role.ME_OFFICER})


def postgres_staff_person(sql, *, tenant_id, account_id):
    """Read only the M01 identity evidence used by C-06."""
    return resolve_staff_person(sql, tenant_id=tenant_id, account_id=account_id)


def postgres_staff_party(sql, *, tenant_id, account_id):
    """Read the last verified M01 identity of a party to the review."""
    return resolve_staff_party(sql, tenant_id=tenant_id, account_id=account_id)


def create_postgres_review_authority(*, reader_factory, record_event):
    if not callable(reader_factory) or not callable(record_event):
        raise ValueError("C-06 requires current staff authority and M12 audit")

    def permit(sql, proof, *, tenant_id, recommendation_id, program_id, cohort_id, group_id,
               reviewer_user_id, reviewer_role, party_ids):
        actor = current_session(sql, proof)
        if (actor is None or (actor.tenant_id, actor.user_id, actor.role.value) != (
                tenant_id, reviewer_user_id, reviewer_role)
                or actor.role not in _DELEGATED_ROLES | {Role.EXPERT_APPROVER}
                or not group_id):
            return None
        deadline = postgres_step_up_deadline(sql, actor)
        scope = GrantScope(frozenset({program_id}), frozenset({cohort_id}))
        grant = None
        if actor.role in _DELEGATED_ROLES:
            # R17 decisions are cohort-scoped. A program-only or other-scope
            # grant cannot substitute for the exact governed delegation.
            applicable = (
                grant for grant in current_grants(sql, proof)
                if grant.grant_type is GrantType.DELEGATED_REVIEW and grant.scope == scope
                and grant.purpose_code == _PURPOSE
            )
            grant = max(applicable, key=lambda entry: (entry.valid_to, entry.grant_id), default=None)
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        result = authorize(
            principal=Principal(actor.tenant_id, actor.user_id, actor.role, actor.session_id, actor.auth_epoch),
            # M03 provisions reviewer duty at cohort level. The session's
            # role binding must still cover the specific locked input group.
            resource=Resource(
                tenant_id=tenant_id, resource_type="R17", resource_id=recommendation_id,
                program_id=program_id, cohort_id=cohort_id, owner_id=None, state="pending_review",
                privacy_level="L2",
            ),
            action=Action.APPROVE, purpose=_PURPOSE, as_of=now, features=FeatureFlags(False, False, False),
            assignments=reader_factory(sql, proof), assignment_duty="reviewer", grant=grant,
            resolve_audit_reference=lambda tenant, reference, identifier: (
                grant is not None
                and (tenant, reference, identifier) == (grant.tenant_id, grant.audit_ref, grant.grant_id)
            ),
            fresh_step_up=actor.fresh_step_up and deadline is not None and now < deadline,
            authority_current=lambda principal, resource, at: actor.covers((program_id, cohort_id, group_id)),
            artifact_parties=party_ids, eligible_reviewers=frozenset({actor.user_id}),
            record_event=lambda event: record_event(sql, event),
        )
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            raise OSError("C-06 authorization audit is unavailable")
        if result.decision is not Decision.PERMIT:
            return None
        return actor, deadline, grant

    return permit
