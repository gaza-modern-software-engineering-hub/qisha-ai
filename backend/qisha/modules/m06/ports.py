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


def aggregate_authorized_rows(requests, rows, **options):
    """Consume private rows already checked by canonical SQL R13 authority."""
    from .aggregation_postgres import aggregate_authorized_rows as _aggregate
    return _aggregate(requests, rows, **options)


def committed_source_observations(rows, **bindings):
    """Canonical typed observation transform; the caller must authorize source rows."""
    from .snapshot import _committed_observations
    return _committed_observations(rows, **bindings)


def verify_persisted_result(request, rows):
    """Verify one private source using the same actual evidence checks as aggregates."""
    from .aggregation_postgres import _verified_evidence
    return _verified_evidence([request], rows).result


def member_evidence(request, row):
    """Private per-person cell membership and contributions for the release ledger."""
    from .release_evidence import member_evidence as derive
    return derive(request, row)


def release_projection(result, released, statistics, *, language="en"):
    """Closed payload for exactly the cells and statistics the ledger released."""
    from .release_evidence import release_projection as project
    return project(result, released, statistics, language=language)


def create_metrics_app(service, **bindings):
    """Legacy composition port; concrete PostgreSQL profiles bind authority separately."""
    from .metrics_http import create_metrics_app as create
    return create(service, **bindings)


def prepare_result_projection(result, *, language="en"):
    """Closed completeness cells from the established floor/complement rules."""
    from .projection import project_metrics
    candidate=project_metrics(result,language=language)
    if (candidate.get("status")!="OK" or not any(
            cell.get("state")=="available" for cell in candidate.get("denominators",{}).values())):
        return {"state":"withheld"}
    keys=("pair_coverage_pct","evidence_coverage_pct","attainment_pct","missing_or_insufficient")
    metrics={key:candidate["metrics"][key] for key in keys}
    return {"state":"available","denominators":candidate["denominators"],"metrics":metrics}
