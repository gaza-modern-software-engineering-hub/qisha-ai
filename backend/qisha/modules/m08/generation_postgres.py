"""The authenticated requester of a generated draft."""

from uuid import uuid4

from ..m02.ports import postgres_current_session
from ..m12.contracts import AuditEvent, AuditOutcome
from ..m12.ports import append_postgres_event
from .recommendations import RecommendationError


def record_generation(sql, *, session_proof, recommendation_id):
    """Bind a new draft to the MEOfficer whose current session requested it.

    Call this in the generation transaction, after C-01 is authorized and the
    draft is stored. A draft without this record has an unknown requester, and
    the record is never added later.
    """
    actor = postgres_current_session(sql, session_proof) if isinstance(session_proof, str) else None
    row = None
    if actor is not None and actor.role.value == "MEOfficer":
        row = sql.execute("""
            SELECT r.run_id, r.rule_id, r.program_id::text, r.cohort_id::text, run.group_id::text
            FROM decision.recommendation r
            JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
            WHERE (r.tenant_id, r.id) = (%s, %s) AND r.state = 'draft'
            FOR UPDATE OF r
            """, (actor.tenant_id, recommendation_id)).fetchone()
    if row is None or not actor.covers(row[2:]):
        raise RecommendationError(404, "not_found")
    run_id, rule_id = row[:2]
    now, = sql.execute("SELECT clock_timestamp()").fetchone()
    audit_id = str(uuid4())
    if append_postgres_event(sql, AuditEvent(
        event_id=audit_id, occurred_at=now, event_type="rec.generated", tenant_id=actor.tenant_id,
        actor_id=actor.user_id, actor_role=actor.role.value, resource_type="R16",
        resource_id=recommendation_id, action="C", outcome=AuditOutcome.SUCCEEDED, reason_code=None,
        policy_version="qisha-access-matrix-1.0.0", reference=str(run_id), before_reference=None,
        after_reference=None, coi_result=None,
    )) is not True:
        raise RecommendationError(503, "audit_unavailable")
    sql.execute("""
        INSERT INTO decision.recommendation_generation (
            tenant_id, recommendation_id, run_id, rule_id, requested_by, requested_at, audit_event_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (actor.tenant_id, recommendation_id, run_id, rule_id, actor.user_id, now, audit_id))


def generation_requester(sql, *, tenant_id, recommendation_id):
    """Return the recorded requester account, or None when it is unknown."""
    row = sql.execute("""
        SELECT requested_by::text FROM decision.recommendation_generation
        WHERE (tenant_id, recommendation_id) = (%s, %s)
        """, (tenant_id, recommendation_id)).fetchone()
    return row[0] if row else None
