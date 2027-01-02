"""Canonical R19 authority for the follow-up operations."""

from qisha.modules.m01.contracts import Role

from .policy import (
    Action, Decision, FeatureFlags, Principal, ReasonCode, Resource, R19_FOLLOW_UP_DETAIL_PURPOSE, authorize,
)
from .postgres_authority import current_session

_OPERATIONS = {"API-C-16": Action.CREATE, "API-C-17": Action.UPDATE, R19_FOLLOW_UP_DETAIL_PURPOSE: Action.READ}
_DUTIES = {
    Role.TRAINING_MANAGER: "manager", Role.TRAINER: "trainer",
    Role.ME_OFFICER: "me", Role.EXPERT_APPROVER: "reviewer",
}


def create_postgres_followup_authority(*, reader_factory, record_event):
    """Authorize against the M01 fence and M03 assignments in the command transaction."""
    if not callable(reader_factory) or not callable(record_event):
        raise ValueError("Follow-up requires current staff authority and M12 audit")

    def permit(sql, credentials, operation, scope, resource_id):
        verb = _OPERATIONS.get(operation)
        proof, csrf = credentials.get("session_proof"), credentials.get("csrf_proof")
        actor = current_session(sql, proof) if verb is not None and isinstance(proof, str) else None
        if actor is None or actor.role not in _DUTIES:
            return False
        if verb is not Action.READ and (not isinstance(csrf, str) or sql.execute(
                "SELECT app.int001_csrf_valid(%s, %s)", (proof, csrf)).fetchone() != (True,)):
            return False
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        # M03 provisions a reviewer duty for the cohort, as in C-06. The session role
        # must still cover the group of the follow-up.
        reviewer = actor.role is Role.EXPERT_APPROVER
        result = authorize(
            principal=Principal(actor.tenant_id, actor.user_id, actor.role, actor.session_id, actor.auth_epoch),
            resource=Resource(
                tenant_id=scope["tenant_id"], resource_type="R19", resource_id=resource_id,
                program_id=scope["program_id"], cohort_id=scope["cohort_id"], group_id=None if reviewer else scope["group_id"],
                owner_id=None, state="current", privacy_level="L2",
            ),
            action=verb, purpose=operation, as_of=now, features=FeatureFlags(False, False, False),
            assignments=reader_factory(sql, proof), assignment_duty=_DUTIES[actor.role], grant=None,
            resolve_audit_reference=None, fresh_step_up=actor.fresh_step_up,
            authority_current=lambda principal, resource, at: actor.covers(
                (resource.program_id, resource.cohort_id, scope["group_id"])),
            artifact_parties=None, eligible_reviewers=None,
            record_event=lambda event: record_event(sql, event),
        )
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            raise OSError("Follow-up authorization audit is unavailable")
        return result.decision is Decision.PERMIT

    return permit
