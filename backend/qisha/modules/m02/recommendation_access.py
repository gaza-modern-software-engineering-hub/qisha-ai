"""Canonical authority for endpoint-bound R16 commands."""

from qisha.modules.m01.contracts import Role

from .policy import (
    Action, Decision, FeatureFlags, Principal, ReasonCode, Resource,
    R16_ESCALATION_PURPOSE, R16_FEEDBACK_PURPOSE, R16_REVIEWER_ASSIGNMENT_PURPOSE, authorize,
)
from .postgres_authority import current_session


def create_postgres_feedback_authority(*, reader_factory, record_event):
    """Authorize against the M01 fence and M03 assignments in the command transaction.

    Session and CSRF proofs come from the trusted request binder. The scope
    passed to this adapter comes from the locked recommendation row.
    """
    return _postgres_authority(
        reader_factory, record_event, Role.ME_OFFICER, "me",
        Action.CREATE, R16_FEEDBACK_PURPOSE,
    )


def create_postgres_coordination_authority(*, reader_factory, record_event):
    """Bind C-05 and C-07 to the canonical session and current manager assignment."""
    permits = {
        purpose: _postgres_authority(
            reader_factory, record_event, Role.TRAINING_MANAGER, "manager", action, purpose,
        )
        for purpose, action in (
            (R16_REVIEWER_ASSIGNMENT_PURPOSE, Action.UPDATE),
            (R16_ESCALATION_PURPOSE, Action.CREATE),
        )
    }

    def permit(sql, credentials, scope, operation):
        check = permits.get(operation)
        return check(sql, credentials, scope) if check is not None else False

    return permit


def _postgres_authority(reader_factory, record_event, role, duty, action, purpose):
    if not callable(reader_factory) or not callable(record_event):
        raise ValueError("Current staff authority and durable audit bindings are required")

    def permit(sql, credentials, scope):
        session_proof = credentials.get("session_proof")
        csrf_proof = credentials.get("csrf_proof")
        if not isinstance(session_proof, str) or not isinstance(csrf_proof, str):
            return False
        actor = current_session(sql, session_proof)
        if actor is None or actor.role is not role or (
                actor.tenant_id, actor.user_id, actor.role.value
        ) != (credentials.get("tenant_id"), credentials.get("user_id"),
              credentials.get("role")):
            return False
        if sql.execute("SELECT app.int001_csrf_valid(%s, %s)",
                       (session_proof, csrf_proof)).fetchone() != (True,):
            return False
        reader = reader_factory(sql, session_proof)
        if role is Role.TRAINING_MANAGER and (
            scope["tenant_id"] != actor.tenant_id or not reader.lock_current_manager_assignment(
                tenant_id=actor.tenant_id, user_id=actor.user_id,
                program_id=scope["program_id"], cohort_id=scope["cohort_id"],
            )
        ):
            return False
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        principal = Principal(actor.tenant_id, actor.user_id, actor.role,
                              actor.session_id, actor.auth_epoch)
        resource = Resource(
            tenant_id=scope["tenant_id"], resource_type="R16",
            resource_id=scope["id"], program_id=scope["program_id"],
            cohort_id=scope["cohort_id"], owner_id=None,
            state=scope["state"], privacy_level="L2",
        )
        result = authorize(
            principal=principal, resource=resource, action=action,
            purpose=purpose, as_of=now,
            features=FeatureFlags(False, False, False),
            assignments=reader, assignment_duty=duty,
            grant=None, resolve_audit_reference=None, fresh_step_up=actor.fresh_step_up,
            authority_current=lambda p, r, at: actor.covers((r.program_id, r.cohort_id, None)),
            artifact_parties=None, eligible_reviewers=None,
            record_event=lambda event: record_event(sql, event),
        )
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            raise OSError("Recommendation authorization audit is unavailable")
        return result.decision is Decision.PERMIT

    return permit
