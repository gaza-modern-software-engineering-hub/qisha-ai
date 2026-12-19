"""M12 local audit bindings."""


def local_audit_binding(checkpoint=None):
    """Supply the initializer, transaction runner and checkpoint resolver."""
    from .audit_chain import local_audit_components

    return local_audit_components(checkpoint)


def verify_audit_stream(rows, tenant, stream, checkpoint, *, verify_detail):
    from .audit_chain import verify_audit_rows

    return verify_audit_rows(rows, tenant, stream, checkpoint, verify_detail=verify_detail)


def next_audit_link(head, attempt, detail_sha256):
    from .audit_chain import build_audit_link

    return build_audit_link(head, attempt, detail_sha256)


def _append_chained(db, *, tenant, event_type, actor, batch, outcome, reason=None, version=None):
    """Append one import audit event linked to the tenant chain head.

    The per-tenant advisory lock is held only for this insert (no I/O), so
    concurrent writers serialize on the chain head, not on request work.
    """
    from hashlib import sha256
    from json import dumps
    from uuid import uuid4

    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 12))",
               (str(tenant) + ":audit",))
    try:
        with db.transaction():
            head = db.execute(
                "SELECT event_hash FROM audit.audit_event WHERE tenant_id=%s "
                "AND event_hash IS NOT NULL ORDER BY chain_seq DESC LIMIT 1",
                (tenant,)).fetchone()
    except Exception:
        head = db.execute("SELECT app.import_audit_head()").fetchone()
    prev = head[0] if head and head[0] else "0" * 64
    event_id = str(uuid4())
    canonical = dumps([tenant, event_id, event_type, actor, batch, outcome, reason],
                      separators=(",", ":"), sort_keys=True)
    event_hash = sha256(bytes.fromhex(prev) + canonical.encode()).hexdigest()
    db.execute("""
        INSERT INTO audit.audit_event
        (tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,resource_id,
         action,outcome,reason_code,versions,prev_hash,event_hash)
        VALUES (%s,%s,clock_timestamp(),%s,%s,'MEOfficer','R10',%s,%s,%s,%s,%s,%s,%s)
    """, (tenant, event_id, event_type, actor, batch, event_type, outcome,
          reason, [str(version)] if version is not None else [], prev, event_hash))
    return event_id


def append_import_event(db, event, batch):
    """Append a value-free, hash-chained import event in the caller's tx."""
    names = {
        "import.created": "import.batch_created", "import.validating": "import.validation_started",
        "import.commit_pending": "import.commit_requested", "import.staged": "import.staged",
        "import.rejected": "import.rejected", "import.reimport_identical": "import.reimport_identical",
        "import.discarded": "import.discarded", "import.validated": "import.validated",
        "import.committed": "import.committed", "import.commit_failed": "import.commit_failed",
        "import.validation_failed": "import.validation_failed",
    }
    worker = event in ("import.validated", "import.committed", "import.commit_failed",
                       "import.validation_failed")
    row = db.execute("""
        SELECT tenant_id::text, CASE WHEN %s THEN requested_by ELSE creator END::text, version
        FROM "import".import_batch WHERE id=%s
    """, (worker, batch)).fetchone()
    if not row:
        raise PermissionError
    return _append_chained(db, tenant=row[0], event_type=names[event],
                           actor=row[1], batch=str(batch), outcome="succeeded", version=row[2])


def append_import_denial(db, tenant, actor, action, batch=None):
    """Append a chained denial event; reason is a code, never free text."""
    return _append_chained(db, tenant=str(tenant), event_type="import.denied",
                           actor=str(actor), batch=str(batch) if batch else None,
                           outcome="denied", reason="IMP-DENIED-" + str(action).upper()[:32])
