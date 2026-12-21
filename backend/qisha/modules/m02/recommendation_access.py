"""Canonical authority for the endpoint-bound R16 evidence command."""

from qisha.modules.m01.contracts import Role

from .policy import (
    Action, Decision, FeatureFlags, Principal, ReasonCode, Resource,
    R16_FEEDBACK_PURPOSE, authorize,
)
from .postgres_authority import current_session


def create_postgres_feedback_authority(*, reader_factory, record_event):
    """Authorize against the M01 fence and M03 assignments in the command transaction.

    Session and CSRF proofs come from the trusted request binder. The scope
    passed to this adapter comes from the locked recommendation row.
    """
    if not callable(reader_factory) or not callable(record_event):
        raise ValueError("Current staff authority and durable audit bindings are required")

    def permit(sql, credentials, scope):
        session_proof = credentials.get("session_proof")
        csrf_proof = credentials.get("csrf_proof")
        if not isinstance(session_proof, str) or not isinstance(csrf_proof, str):
            return False
        actor = current_session(sql, session_proof)
        if actor is None or actor.role is not Role.ME_OFFICER or (
                actor.tenant_id, actor.user_id, actor.role.value
        ) != (credentials.get("tenant_id"), credentials.get("user_id"),
              credentials.get("role")):
            return False
        if sql.execute("SELECT app.int001_csrf_valid(%s, %s)",
                       (session_proof, csrf_proof)).fetchone() != (True,):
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
            principal=principal, resource=resource, action=Action.CREATE,
            purpose=R16_FEEDBACK_PURPOSE, as_of=now,
            features=FeatureFlags(False, False, False),
            assignments=reader_factory(sql, session_proof), assignment_duty="me",
            grant=None, resolve_audit_reference=None, fresh_step_up=actor.fresh_step_up,
            authority_current=lambda p, r, at: actor.covers((r.program_id, r.cohort_id, None)),
            artifact_parties=None, eligible_reviewers=None,
            record_event=lambda event: record_event(sql, event),
        )
        if result.reason_code is ReasonCode.AUDIT_UNAVAILABLE:
            raise OSError("Recommendation authorization audit is unavailable")
        return result.decision is Decision.PERMIT

    return permit
