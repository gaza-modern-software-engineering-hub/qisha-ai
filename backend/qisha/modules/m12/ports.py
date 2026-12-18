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


def append_import_event(db, event, batch):
    """Append a value-free import event using the caller's open transaction."""
    from uuid import uuid4
    names = {
        "import.created": "import.batch_created", "import.validating": "import.validation_started",
        "import.commit_pending": "import.commit_requested", "import.staged": "import.staged",
        "import.rejected": "import.rejected", "import.reimport_identical": "import.reimport_identical",
        "import.discarded": "import.discarded", "import.validated": "import.validated",
        "import.committed": "import.committed", "import.commit_failed": "import.commit_failed",
    }
    worker = event in ("import.validated", "import.committed", "import.commit_failed")
    result = db.execute("""
        INSERT INTO audit.audit_event
        (tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,resource_id,
         action,outcome,versions)
        SELECT tenant_id,%s,clock_timestamp(),%s,
               CASE WHEN %s THEN requested_by ELSE creator END::text,'MEOfficer','R10',id::text,
               %s,'succeeded',ARRAY[version::text] FROM "import".import_batch WHERE id=%s
    """, (str(uuid4()), names[event], worker, names[event], batch))
    if result.rowcount != 1:
        raise PermissionError
