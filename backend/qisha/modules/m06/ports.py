"""M06 public ports for composition roots."""


def create_metrics_app(service, **bindings):
    """Construct the API-M-02/03/04 surface from trusted bindings."""
    from .metrics_http import create_metrics_app as _create

    return _create(service, **bindings)


def completeness_dashboard(denominators, **bindings):
    """Project authorized completeness through the M06 port."""
    from .dashboard import completeness_dashboard as _project

    return _project(denominators, **bindings)


def ingest_committed(db, batch, rows):
    """Link synthetic observations only to a committed import/live job."""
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


def recompute_run(snapshot):
    """Recompute a run from a frozen snapshot (BL-014 propagation)."""
    from .provenance import recompute_run as _recompute

    return _recompute(snapshot)


def mark_runs_stale(runs, dependents, **bindings):
    from .provenance import mark_stale as _mark

    return _mark(runs, dependents, **bindings)


def reconcile_runs(old_run, new_run, dependents):
    from .provenance import reconcile as _reconcile

    return _reconcile(old_run, new_run, dependents)


def snapshot_digest(snapshot):
    from .provenance import manifest_digest as _digest

    return _digest(snapshot)
