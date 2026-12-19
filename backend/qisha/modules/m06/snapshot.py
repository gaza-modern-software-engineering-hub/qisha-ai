"""Committed-snapshot adapter for the measurement engine.

BL-025 commits record linkage in ``measurement.observation``; the permitted
measurement values themselves live in the committed batch's
``source_record`` cells. This adapter reads values only from batches in
``committed`` state, joined to the linkage row, so staged/validated or
quarantined records can never enter a calculation. Persisting values on
the observation row itself remains a documented follow-up gap.
"""
from .engine import compute


def committed_observations(db, tenant, batch, *, skill):
    if not skill:
        raise ValueError("skill_required")
    rows = db.execute("""
        SELECT sr.cells FROM measurement.observation o
        JOIN "import".source_record sr
          ON (sr.tenant_id,sr.batch_id,sr.row_locator)
           = (o.tenant_id,o.batch_id,o.row_locator)
        JOIN "import".import_batch b
          ON (b.tenant_id,b.id)=(o.tenant_id,o.batch_id)
        WHERE o.tenant_id=%s AND o.batch_id=%s AND b.state='committed'
          AND o.status='accepted'
        ORDER BY o.row_locator""", (tenant, batch)).fetchall()
    rows = [(c,) for (c,) in rows
            if c.get("grain", "total") == "total"
            and skill in (c.get("skill_code"),
                          c.get("instrument_code"))]
    return [{"member": cells.get("trainee_pseudo_id"),
             "occasion": cells.get("occasion"),
             "score": (cells.get("raw_score").replace(",", ".")
                       if isinstance(cells.get("raw_score"), str)
                       else cells.get("raw_score")),
             "status": "accepted"} for (cells,) in rows]


def compute_committed(db, tenant, batch, *, eligible, skill, target=None,
                      bounds=("0", "100"), applicability=None,
                      universal_applicability=False):
    return compute(eligible=eligible,
                   observations=committed_observations(db, tenant, batch, skill=skill),
                   target=target, bounds=bounds, applicability=applicability,
                   universal_applicability=universal_applicability)
