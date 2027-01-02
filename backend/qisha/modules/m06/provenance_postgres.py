"""Private calculation evidence for the guarded PostgreSQL profile.

The caller supplies an already authorized database transaction and checked
scope. The store is not registered with HTTP routes or shared runtime roles.
"""
from qisha.modules.m03.contracts import roster_scope_key

from .provenance import CalculationRun, reproduce


def save_run(db, scope, batch, run):
    """Store evidence within the caller’s transaction without committing it."""
    from psycopg.pq import TransactionStatus

    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("calculation_transaction_required")
    key = _scope_key(scope)
    if (run.scope != scope or run.source["batch"] != str(batch)
            or run.state != "current" or not reproduce(run)["match"]):
        raise ValueError("invalid_calculation_evidence")

    payload = run.storage_payload()
    # A correction approved since the inputs were read would leave this run current with the old value.
    # The lock is the one that an approval holds, so the revision cannot move before this insert commits.
    db.execute("SELECT pg_advisory_xact_lock_shared(measure.batch_lock_key(%s))", (batch,))
    row = db.execute("""
        INSERT INTO measure.calculation_run
            (tenant_id, program_id, cohort_id, group_id, roster_version_id, id,
             batch_id, input_manifest_sha256, snapshot_payload, result_payload)
        SELECT b.tenant_id, b.program_id, b.cohort_id, r.group_id, r.id, %s,
               b.id, %s, %s, %s
        FROM "import".import_batch b
        JOIN core.roster_version r
          ON (r.tenant_id, r.program_id, r.cohort_id) =
             (b.tenant_id, b.program_id, b.cohort_id)
        WHERE (b.tenant_id, b.program_id, b.cohort_id, r.group_id, r.id)
              = (%s, %s, %s, %s, %s)
          AND b.id = %s AND b.state = 'committed' AND r.frozen_at IS NOT NULL
          AND b.destination->'scope'->>'group_id' = r.group_id::text
          AND b.destination->'scope'->>'roster_version_id' = r.id::text
          AND b.destination_digest = %s
          AND b.validation->'snapshot'->>'destination_digest' = b.destination_digest
          AND (SELECT coalesce(max(v.revision), 0) FROM measure.observation_version v
               WHERE (v.tenant_id, v.batch_id) = (b.tenant_id, b.id)) = %s
        ON CONFLICT (tenant_id, id) DO NOTHING
        RETURNING id
        """, (run.id, payload["manifest_sha256"], payload["snapshot_payload"],
              payload["result_payload"], *key, batch,
              run.source["destination_sha256"], run.observation_revision)).fetchone()
    if row is not None:
        return run
    existing = load_run(db, scope, run.id)
    if existing is None:
        raise PermissionError("committed_run_source_unavailable")
    if existing.storage_payload() != payload:
        raise ValueError("calculation_run_id_conflict")
    return existing


def load_run(db, scope, run_id):
    row = db.execute("""
        SELECT r.id, r.snapshot_payload, r.result_payload, r.input_manifest_sha256,
               coalesce(e.state, 'current'), r.batch_id
        FROM measure.calculation_run r
        LEFT JOIN measure.result_status_event e
          ON (e.tenant_id, e.run_id) = (r.tenant_id, r.id)
        WHERE (r.tenant_id, r.program_id, r.cohort_id, r.group_id, r.roster_version_id)
              = (%s, %s, %s, %s, %s) AND r.id = %s
        """, (*_scope_key(scope), run_id)).fetchone()
    if row is None:
        return None
    identifier, snapshot, result, digest, state, batch = row
    run = CalculationRun.from_storage(
        str(identifier), snapshot_payload=snapshot, result_payload=result,
        manifest_sha256=digest, state=state,
    )
    if run.scope != scope or run.source["batch"] != str(batch):
        raise ValueError("invalid_calculation_evidence")
    return run


def mark_run_stale(db, scope, run_id, *, reason, record_event):
    """Append the stale event and its audit record in the same transaction.

    The caller identifies the affected run and writes audit evidence using the
    supplied transaction. The audit callback must raise on failure.
    """
    if not isinstance(reason, str) or not reason or not callable(record_event):
        raise ValueError("stale_audit_required")

    with db.transaction():
        db.execute("""SELECT id FROM measure.calculation_run
            WHERE (tenant_id,program_id,cohort_id,group_id,roster_version_id)=(%s,%s,%s,%s,%s)
              AND id=%s FOR UPDATE""", (*_scope_key(scope),run_id)).fetchone()
        row = db.execute("""
            INSERT INTO measure.result_status_event (tenant_id, run_id, state)
            SELECT tenant_id, id, 'stale'
            FROM measure.calculation_run
            WHERE (tenant_id, program_id, cohort_id, group_id, roster_version_id)
                  = (%s, %s, %s, %s, %s) AND id = %s
            ON CONFLICT DO NOTHING
            RETURNING run_id
            """, (*_scope_key(scope), run_id)).fetchone()
        if row is None:
            return False
        record_event(db, {"action": "calc.marked_stale", "run_id": str(row[0]),
                          "reason": reason})
        return True


def _scope_key(scope):
    key = roster_scope_key(scope)
    if key is None:
        raise ValueError("invalid_calculation_scope")
    return key
