"""Canonical R16, R17 and R18 authority for the mounted decision loop operations."""

from qisha.modules.m01.contracts import Role

from .governance_postgres import current_grants
from .policy import (
    R16_ESCALATION_PURPOSE, R16_FEEDBACK_PURPOSE, R16_REVIEWER_ASSIGNMENT_PURPOSE, R18_ACTION_DETAIL_PURPOSE,
    R18_ACTION_LIST_PURPOSE, Action, Decision, FeatureFlags, GrantScope, GrantType, Principal, ReasonCode, Resource,
    authorize, authorize_list,
)
from .postgres_authority import current_session

_REVIEW = "REVIEW_DECISION"
_DELEGATED = frozenset({Role.TRAINING_MANAGER, Role.ME_OFFICER})
_DUTIES = {Role.TRAINING_MANAGER: "manager", Role.TRAINER: "trainer", Role.ME_OFFICER: "me",
           Role.EXPERT_APPROVER: "reviewer"}
_LISTS = frozenset({"API-C-02", "API-C-12"})
# Operation: resource, action, purpose and resource state. None takes the recorded state.
_OPERATIONS = {
    "API-C-01": ("R16", Action.READ, "API-C-01", "draft"),
    "API-C-02": ("R16", Action.READ, "API-C-02", None),
    "API-C-03": ("R16", Action.READ, "API-C-03", None),
    "API-C-04": ("R16", Action.CREATE, R16_FEEDBACK_PURPOSE, None),
    "API-C-05": ("R16", Action.UPDATE, R16_REVIEWER_ASSIGNMENT_PURPOSE, None),
    "API-C-06": ("R17", Action.APPROVE, _REVIEW, "pending_review"),
    "API-C-07": ("R16", Action.CREATE, R16_ESCALATION_PURPOSE, None),
    "API-C-10": ("R17", Action.APPROVE, _REVIEW, "pending_review"),
    "API-C-11": ("R18", Action.CREATE, "API-C-11", "accepted"),
    "API-C-12": ("R18", Action.READ, R18_ACTION_LIST_PURPOSE, None),
    "API-C-13": ("R18", Action.READ, R18_ACTION_DETAIL_PURPOSE, "open"),
}


def create_postgres_loop_authority(*, reader_factory, record_event):
    """Authorize one operation over the exact scope that the database resolved.

    scope holds program_id, cohort_id and group_id, with the level of the caller's duty:
    M03 provisions reviewers and coordinators for the cohort, never for a group. The
    session role must cover the group in every case. scope names the duty itself when a
    delegated reviewer reads the draft assigned to them without a duty of their own role.
    """
    if not callable(reader_factory) or not callable(record_event):
        raise ValueError("The decision loop requires current staff authority and M12 audit")

    def permit(sql, credentials, operation, scope, resource_id=None):
        resource_type, action, purpose, state = _OPERATIONS[operation]
        proof = credentials["session_proof"]
        actor = current_session(sql, proof)
        if actor is None:
            return False
        reviewing, institution = resource_type == "R17", actor.role is Role.ORG_ADMIN
        group = scope["group_id"] if scope.get("level") == "group" else None
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        grant = None
        if reviewing and actor.role in _DELEGATED:
            exact = GrantScope(frozenset({scope["program_id"]}), frozenset({scope["cohort_id"]}))
            grant = max((held for held in current_grants(sql, proof)
                         if held.grant_type is GrantType.DELEGATED_REVIEW and held.scope == exact
                         and held.purpose_code == _REVIEW),
                        key=lambda held: (held.valid_to, held.grant_id), default=None)
        common = dict(
            principal=Principal(actor.tenant_id, actor.user_id, actor.role, actor.session_id, actor.auth_epoch),
            action=action, purpose=purpose, as_of=now, features=FeatureFlags(False, False, False),
            assignments=reader_factory(sql, proof), grant=grant,
            assignment_duty="reviewer" if reviewing else scope.get("duty") or _DUTIES.get(actor.role),
            resolve_audit_reference=lambda tenant, reference, identifier: grant is not None and (
                tenant, reference, identifier) == (grant.tenant_id, grant.audit_ref, grant.grant_id),
            fresh_step_up=actor.fresh_step_up,
            authority_current=lambda *_: institution or actor.covers(
                (scope["program_id"], scope["cohort_id"], scope["group_id"])),
            artifact_parties=frozenset(scope["parties"]) if reviewing and scope.get("parties") else None,
            record_event=lambda event: record_event(sql, event),
        )
        if operation in _LISTS:
            result = authorize_list(resource_type=resource_type, program_id=scope.get("program_id"),
                                    cohort_id=scope.get("cohort_id"), group_id=group, **common)
        else:
            result = authorize(
                resource=Resource(
                    tenant_id=actor.tenant_id, resource_type=resource_type, resource_id=resource_id,
                    program_id=scope["program_id"], cohort_id=scope["cohort_id"], group_id=group, owner_id=None,
                    state=state or scope["status"], privacy_level="L2"),
                eligible_reviewers=frozenset({actor.user_id}) if reviewing else None, **common)
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            raise OSError("Decision loop authorization audit is unavailable")
        return result.decision is Decision.PERMIT

    return permit
