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
