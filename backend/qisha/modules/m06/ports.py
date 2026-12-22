"""Synthetic observation linkage, restricted to a committed import and its live job."""


def ingest_committed(db, batch, rows):
    for locator, _, status in rows:
        if status not in ("accepted", "missing_incomplete"):
            raise PermissionError
        changed = db.execute("""
            INSERT INTO measurement.observation (tenant_id,batch_id,row_locator,status)
            SELECT b.tenant_id,b.id,r.row_locator,%s FROM "import".import_batch b
            JOIN "import".source_record r ON (r.tenant_id,r.batch_id)=(b.tenant_id,b.id)
            WHERE b.id=%s AND b.state='committed' AND r.row_locator=%s
              AND b.validation->'result'->'fates'->>(r.row_locator-1)=%s
        """, (status, batch, locator, status))
        if changed.rowcount != 1:
            raise PermissionError


def current_run_evidence(sql, scope, run_id):
    """Return the verified current definition versions and result for an exact run."""
    from .provenance import reproduce
    from .provenance_postgres import load_run

    run = load_run(sql, scope, run_id)
    if run is None or run.state != "current":
        raise ValueError("current_run_unavailable")
    proof = reproduce(run)
    if proof["match"] is not True or proof["state"] != "current":
        raise ValueError("current_run_unavailable")
    return run.versions["definitions"], proof["result"]
