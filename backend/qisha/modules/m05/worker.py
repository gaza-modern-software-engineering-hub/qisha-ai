"""Lease-bound synthetic import worker. All effects share one database transaction."""
from dataclasses import asdict

from .lifecycle import Batch, Conflict, Result, finish, reconcile


def perform(db, proof, job, current, validate, ingest_committed, audit):
    """Trusted ports must lock authority, template, roster and measurement versions."""
    from psycopg.types.json import Jsonb

    if not db.autocommit or db.info.transaction_status != 0:
        raise Conflict
    with db.transaction():
        db.execute("SELECT app.bind_worker_lease(%s)", (proof,))
        target = db.execute("SELECT tenant_id::text,job_id::text FROM app.current_worker_target()").fetchone()
        if not target or target[1] != job:
            raise PermissionError
        tenant = target[0]
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4))", (tenant,))
        item = db.execute("""
            SELECT id::text,state,version,rows_read,trailing_blanks,validation,requested_by::text
            FROM "import".import_batch WHERE tenant_id=%s AND job_id=%s FOR UPDATE
        """, (tenant, job)).fetchone()
        if not item:
            raise Conflict
        batch, state, version, read, trailing, prior, actor = item
        if current(db, tenant, actor, batch, state) is not True:
            raise PermissionError
        rows = [r[0] for r in db.execute("""
            SELECT cells FROM "import".source_record WHERE tenant_id=%s AND batch_id=%s ORDER BY row_locator
        """, (tenant, batch))]
        findings, snapshot = validate(db, batch, rows)
        if len(findings) != len(rows) or not snapshot:
            raise Conflict
        result = reconcile(findings, read=read, trailing=trailing)
        reasons = {"accepted": None, "duplicate_collapsed": "EX-DUP-IDENTICAL",
                   "quarantined_conflict": "EX-CONFLICT-QUARANTINE"}
        codes = [reasons.get(fate, finding.reason) for finding, fate in zip(findings, result.fates)]
        if any(fate != "accepted" and not code for fate, code in zip(result.fates, codes)):
            raise Conflict
        evidence = {"result": asdict(result), "snapshot": snapshot, "reasons": codes}
        if state == "validating":
            for locator, code in enumerate(codes, 1):
                if code:
                    db.execute('INSERT INTO "import".row_diagnostic VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                               (tenant, batch, locator, code))
            new = finish(Batch(state, version, job=job), job, version, result)
        elif state == "commit_pending" and prior:
            from json import dumps, loads
            stale = prior != loads(dumps(evidence, allow_nan=False))
            new = finish(Batch(state, version, Result(**prior["result"]), job), job, version, failed=stale)
            if stale:
                evidence = prior
            for i, fate in enumerate(() if stale else result.fates, 1):
                if fate != "duplicate_collapsed":
                    db.execute('INSERT INTO "import".record_status_event VALUES (%s,%s,%s,%s,%s)',
                               (tenant, batch, i, new.version, fate))
        else:
            raise Conflict
        changed = db.execute("""
            UPDATE "import".import_batch SET state=%s,version=%s,validation=%s
            WHERE tenant_id=%s AND id=%s AND version=%s AND job_id=%s
        """, (new.state, new.version, Jsonb(evidence), tenant, batch, version, job))
        if changed.rowcount != 1:
            raise Conflict
        if new.state == "committed":
            ingest_committed(db, batch, tuple((i, rows[i-1], result.fates[i-1]) for i in new.eligible))
        audit(db, "import." + new.state, batch)
        if current(db, tenant, actor, batch, state) is not True:
            raise PermissionError
        db.execute("SELECT app.complete_job(%s)", (job,))
        return dict(result.counts)
