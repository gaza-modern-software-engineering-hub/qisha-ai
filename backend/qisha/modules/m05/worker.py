"""Lease-bound synthetic import worker.

Business validation runs with no transaction or lock held, so cancelling an
actively validating batch can win. Effects, audit and job completion still
share one final transaction fenced by the lease: if the batch state or
version moved while validation ran (cancel, re-request), the worker loses
with Conflict and publishes nothing. A validation exception records the
``validation_failed`` state instead of wedging the batch in ``validating``.
"""
from dataclasses import asdict
from inspect import signature

from .lifecycle import Batch, Conflict, Result, finish, reconcile


# Canonical T-08 observation field order for diagnostic column
# positions; permitted_header carries the exact field name.
DIAGNOSTIC_COLUMNS = (
    "trainee_pseudo_id", "occasion", "instrument_code",
    "instrument_version", "attempt_seq", "raw_score",
    "result_status", "assessment_timestamp", "item_code",
    "assessor_ref", "assessment_occurrence_id", "grain")


def diagnostic_rows(findings, result, codes, header_order=None):
    """Value-free API-I-05 rows: row/column/header/reason/fate.

    Column position is the original uploaded-file position when the
    preserved header order is available; otherwise the canonical
    T-08 position.  A duplicate row is identified by its trainee
    identity column when that header was uploaded.
    """
    order = [h for h in (header_order or [])
             if isinstance(h, str)]
    rows = []
    for locator, (finding, fate, code) in enumerate(
            zip(findings, result.fates, codes), 1):
        if fate == "accepted":
            continue
        header = getattr(finding, "column", None)
        if header is None and fate == "duplicate_collapsed" \
                and (not order or "trainee_pseudo_id" in order):
            header = "trainee_pseudo_id"
        if header in order:
            position = order.index(header) + 1
        elif header in DIAGNOSTIC_COLUMNS:
            position = DIAGNOSTIC_COLUMNS.index(header) + 1
        else:
            position = None
        rows.append({
            "row_locator": locator,
            "column_position": position,
            "permitted_header": header,
            "reason_code": code,
            "fate": fate,
            "severity": "error",
        })
    return rows


def _load(db, proof, job):
    try:
        db.execute("SELECT app.bind_worker_lease(%s)", (proof,))
    except Exception:
        raise PermissionError("worker lease lost") from None
    target = db.execute(
        "SELECT tenant_id::text,job_id::text FROM app.current_worker_target()").fetchone()
    if not target or target[1] != job:
        raise PermissionError
    tenant = target[0]
    item = db.execute("""
        SELECT id::text,state,version,rows_read,trailing_blanks,validation,
               requested_by::text,destination,header_order
        FROM "import".import_batch WHERE tenant_id=%s AND job_id=%s
    """, (tenant, job)).fetchone()
    if not item:
        raise Conflict
    return tenant, item


def _record_statuses(db, tenant, batch, version, findings, result, codes,
                     provenance):
    """Append reasoned status events; open one quarantine case per key.

    The five record states stay separate (duplicate_collapsed is a
    diagnostic fate, not a sixth state). Pre-commit revalidation replaces
    the prior initial events/cases; committed history is append-only.
    """
    from hashlib import sha256
    from json import dumps
    if provenance == "validation":
        db.execute('DELETE FROM "import".quarantine_case_record '
                   'WHERE tenant_id=%s AND batch_id=%s', (tenant, batch))
        db.execute('DELETE FROM "import".quarantine_case '
                   'WHERE tenant_id=%s AND batch_id=%s', (tenant, batch))
        db.execute('DELETE FROM "import".record_status_event '
                   'WHERE tenant_id=%s AND batch_id=%s AND provenance=%s',
                   (tenant, batch, "validation"))
    cases = {}
    for i, (finding, fate) in enumerate(zip(findings, result.fates), 1):
        if fate == "duplicate_collapsed":
            continue
        db.execute(
            'INSERT INTO "import".record_status_event '
            '(tenant_id,batch_id,row_locator,version,status,reason_code,'
            'provenance) VALUES (%s,%s,%s,%s,%s,%s,%s)',
            (tenant, batch, i, version, fate, codes[i - 1], provenance))
        if fate == "quarantined_conflict" and provenance == "validation":
            key = sha256(dumps(repr(finding.key), sort_keys=True)
                         .encode()).hexdigest()
            if key not in cases:
                cases[key] = db.execute(
                    'INSERT INTO "import".quarantine_case '
                    '(tenant_id,batch_id,conceptual_key_sha256,created_version) '
                    'VALUES (%s,%s,%s,%s) RETURNING id::text',
                    (tenant, batch, key, version)).fetchone()[0]
            db.execute(
                'INSERT INTO "import".quarantine_case_record VALUES (%s,%s,%s,%s)',
                (tenant, cases[key], batch, i))


def perform(db, proof, job, current, validate, ingest_committed, audit):
    """Trusted ports must lock authority, template, roster and measurement versions."""
    from psycopg.types.json import Jsonb

    if not db.autocommit or db.info.transaction_status != 0:
        raise Conflict
    with db.transaction():
        tenant, item = _load(db, proof, job)
        batch, state, version, read, trailing, prior, actor, destination, header_order = item
        pinned = (state, version)
        if current(db, tenant, actor, batch, state) is not True:
            raise PermissionError
        rows = [r[0] for r in db.execute("""
            SELECT cells FROM "import".source_record
            WHERE tenant_id=%s AND batch_id=%s ORDER BY row_locator
        """, (tenant, batch))]
    # Business validation with no lock held; a cancel can win here.
    failure = False
    try:
        if len(signature(validate).parameters) >= 4:
            findings, snapshot = validate(db, batch, rows, destination)
        else:
            findings, snapshot = validate(db, batch, rows)
    except Exception:
        findings, snapshot, failure = None, None, True
    with db.transaction():
        tenant, item = _load(db, proof, job)
        batch, state, version, read, trailing, prior, actor, destination, header_order = item
        locked = db.execute("""
            SELECT state,version FROM "import".import_batch
            WHERE tenant_id=%s AND id=%s AND job_id=%s FOR UPDATE
        """, (tenant, batch, job)).fetchone()
        if not locked or locked != pinned or (state, version) != pinned:
            raise Conflict
        if current(db, tenant, actor, batch, state) is not True:
            raise PermissionError
        if failure:
            if state != "validating":
                raise Conflict
            new = finish(Batch(state, version, job=job), job, version, failed=True)
            evidence = prior
            result = None
        else:
            if len(findings) != len(rows) or not snapshot:
                raise Conflict
            result = reconcile(findings, read=read, trailing=trailing)
            reasons = {"accepted": None, "duplicate_collapsed": "EX-DUP-IDENTICAL",
                       "quarantined_conflict": "EX-CONFLICT-QUARANTINE"}
            codes = [reasons.get(fate, finding.reason)
                     for finding, fate in zip(findings, result.fates)]
            if any(fate != "accepted" and not code
                   for fate, code in zip(result.fates, codes)):
                raise Conflict
            evidence = {"result": asdict(result), "snapshot": snapshot,
                        "reasons": codes,
                        "diagnostics": diagnostic_rows(findings, result, codes, header_order)}
            if state == "validating":
                # Refresh diagnostics: stale codes never survive revalidation.
                db.execute('DELETE FROM "import".row_diagnostic '
                           'WHERE tenant_id=%s AND batch_id=%s', (tenant, batch))
                for locator, code in enumerate(codes, 1):
                    if code:
                        db.execute(
                            'INSERT INTO "import".row_diagnostic VALUES (%s,%s,%s,%s)',
                            (tenant, batch, locator, code))
                new = finish(Batch(state, version, job=job), job, version, result)
                _record_statuses(db, tenant, batch, new.version, findings,
                                 result, codes, "validation")
            elif state == "commit_pending" and prior:
                from json import dumps, loads
                stale = prior != loads(dumps(evidence, allow_nan=False))
                new = finish(Batch(state, version, Result(**prior["result"]), job),
                             job, version, failed=stale)
                if stale:
                    evidence = prior
                if not stale:
                    _record_statuses(db, tenant, batch, new.version, findings,
                                     result, codes, "commit")
            else:
                raise Conflict
        changed = db.execute("""
            UPDATE "import".import_batch SET state=%s,version=%s,validation=%s
            WHERE tenant_id=%s AND id=%s AND version=%s AND job_id=%s
        """, (new.state, new.version,
              Jsonb(evidence) if evidence is not None else None,
              tenant, batch, version, job))
        if changed.rowcount != 1:
            raise Conflict
        if new.state == "committed":
            ingest_committed(db, batch,
                             tuple((i, rows[i - 1], result.fates[i - 1])
                                   for i in new.eligible))
        audit(db, "import." + new.state, batch)
        if current(db, tenant, actor, batch, state) is not True:
            raise PermissionError
        db.execute("SELECT app.complete_job(%s)", (job,))
        return {"validation_failed": len(rows)} if failure else dict(result.counts)
