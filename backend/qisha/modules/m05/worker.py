"""Lease-bound synthetic import worker.

Business validation runs with no transaction or lock held, so cancelling an
actively validating batch can win. Effects, audit and job completion still
share one final transaction fenced by the lease: if the batch state or
version moved while validation ran (cancel, re-request), the worker loses
with Conflict and publishes nothing. A validation exception reaches the job
process, which retries it or fails the job (W04-05 section 10).
"""
from dataclasses import asdict
from hashlib import sha256
from json import dumps, loads
from inspect import signature

from .lifecycle import Batch, Conflict, Result, finish, reconcile


def _load(db, proof, job):
    try:
        db.execute("SELECT app.bind_worker_lease(%s)", (proof,))
    except Exception as error:
        # A dropped connection is not lost authority; only a refusal is.
        if getattr(error, "sqlstate", "42501") != "42501":
            raise
        raise PermissionError("worker lease lost") from None
    target = db.execute(
        "SELECT tenant_id::text,job_id::text FROM app.current_worker_target()").fetchone()
    if not target or target[1] != job:
        raise PermissionError
    tenant = target[0]
    item = db.execute("""
        SELECT id::text,state,version,rows_read,trailing_blanks,validation,
               requested_by::text,destination,destination_digest,program_id::text,cohort_id::text,
               header_order
        FROM "import".import_batch WHERE tenant_id=%s AND job_id=%s
    """, (tenant, job)).fetchone()
    if not item:
        raise Conflict
    return tenant, item


def _matches_destination(destination, digest, tenant, program, cohort):
    scope = destination.get("scope") if isinstance(destination, dict) else None
    if not isinstance(scope, dict) or (scope.get("tenant_id"), scope.get("program_id"),
                                       scope.get("cohort_id")) != (tenant, program, cohort):
        return False
    encoded = dumps(destination, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return bool(digest) and sha256(encoded.encode()).hexdigest() == digest


def diagnostic_rows(findings, fates, codes, cells, header_order):
    """Value-free (row, column position, permitted header, reason, fate) tuples.

    Only an uploaded header is named. For a file staged before header order was
    persisted, the stored cells prove the header and its position is unknown. Duplicates and conflicts concern the
    whole observation key, so they name no single column.
    """
    rows = []
    for locator, (finding, fate, code, row) in enumerate(zip(findings, fates, codes, cells), 1):
        if fate == "accepted":
            continue
        header = finding.column if fate == finding.status and code == finding.reason else None
        if header not in (row if header_order is None else header_order):
            header = None
        position = header_order.index(header) + 1 if header and header_order else None
        rows.append((locator, position, header, code, fate))
    return rows


def _record_statuses(db, tenant, batch, version, findings, result, codes,
                     provenance):
    """Append reasoned status events; open one quarantine case per key.

    The five record states stay separate (duplicate_collapsed is a
    diagnostic fate, not a sixth state). Pre-commit revalidation replaces
    the prior initial events/cases; committed history is append-only.
    """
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


def perform(db, proof, job, current, validate, ingest_committed, audit, *, verify_destination=None):
    """Trusted ports must lock authority, template, roster and measurement versions."""
    from psycopg.types.json import Jsonb

    if not db.autocommit or db.info.transaction_status != 0:
        raise Conflict
    with db.transaction():
        tenant, item = _load(db, proof, job)
        batch, state, version, read, trailing, prior, actor, destination, digest, program, cohort, header_order = item
        pinned = (state, version)
        if (not db.execute("SELECT app.import_worker_authorized(%s)", (batch,)).fetchone()[0]
                or current(db, tenant, actor, batch, state) is not True):
            raise PermissionError
        if verify_destination is not None and not _matches_destination(destination, digest, tenant, program, cohort):
            raise Conflict
        rows = [r[0] for r in db.execute("""
            SELECT cells FROM "import".source_record
            WHERE tenant_id=%s AND batch_id=%s ORDER BY row_locator
        """, (tenant, batch))]
    # Business validation with no lock held; a cancel can win here.
    try:
        if len(signature(validate).parameters) >= 4:
            findings, snapshot = validate(db, batch, rows, destination)
        else:
            findings, snapshot = validate(db, batch, rows)
    except PermissionError:
        # The validator refuses its persisted input; the actor's authority is intact.
        raise ValueError("validation input rejected") from None
    failure = False
    with db.transaction():
        tenant, item = _load(db, proof, job)
        batch, state, version, read, trailing, prior, actor, destination, digest, program, cohort, header_order = item
        locked = db.execute("""
            SELECT state,version FROM "import".import_batch
            WHERE tenant_id=%s AND id=%s AND job_id=%s FOR UPDATE
        """, (tenant, batch, job)).fetchone()
        if not locked or locked != pinned or (state, version) != pinned:
            raise Conflict
        if (not db.execute("SELECT app.import_worker_authorized(%s)", (batch,)).fetchone()[0]
                or current(db, tenant, actor, batch, state) is not True):
            raise PermissionError
        if verify_destination is not None:
            try:
                verified = verify_destination(db, tenant, actor, destination)
            except PermissionError:
                verified = None
            failure = (not _matches_destination(destination, digest, tenant, program, cohort)
                       or verified != destination)
        if failure:
            prior_result = Result(**prior["result"]) if state == "commit_pending" and prior else None
            new = finish(Batch(state, version, prior_result, job), job, version, failed=True)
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
            evidence = {"result": asdict(result), "snapshot": snapshot, "reasons": codes}
            if state == "validating":
                # Refresh diagnostics: stale codes never survive revalidation.
                db.execute('DELETE FROM "import".row_diagnostic '
                           'WHERE tenant_id=%s AND batch_id=%s', (tenant, batch))
                for diagnostic in diagnostic_rows(findings, result.fates, codes, rows, header_order):
                    db.execute(
                        'INSERT INTO "import".row_diagnostic (tenant_id,batch_id,row_locator,'
                        'column_position,permitted_header,reason_code,fate) '
                        'VALUES (%s,%s,%s,%s,%s,%s,%s)', (tenant, batch, *diagnostic))
                new = finish(Batch(state, version, job=job), job, version, result)
                _record_statuses(db, tenant, batch, new.version, findings,
                                 result, codes, "validation")
            elif state == "commit_pending" and prior:
                stale = prior != loads(dumps(evidence, allow_nan=False))
                # A validation performed before the quarantine migration may
                # have conflict fates without the corresponding durable cases.
                if not stale and "quarantined_conflict" in result.fates:
                    quarantined = db.execute("""
                        SELECT count(*) FROM "import".quarantine_case_record
                        WHERE tenant_id=%s AND batch_id=%s
                    """, (tenant, batch)).fetchone()[0]
                    stale = quarantined != result.fates.count("quarantined_conflict")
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
        if (not db.execute("SELECT app.import_worker_authorized(%s)", (batch,)).fetchone()[0]
                or current(db, tenant, actor, batch, state) is not True):
            raise PermissionError
        db.execute("SELECT app.complete_job(%s)", (job,))
        return {new.state: len(rows)} if failure else dict(result.counts)
