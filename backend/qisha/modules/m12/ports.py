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


def append_postgres_event(sql, event):
    """Append a sanitized M12 event on the caller's active PostgreSQL transaction."""
    result = sql.execute("""
        INSERT INTO audit.audit_event (
            tenant_id, id, occurred_at, event_type, actor_id, actor_role,
            resource_type, resource_id, action, outcome, reason_code,
            policy_version, reference, before_reference, after_reference,
            coi_result, versions, justification_ref
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
    """, (
        event.tenant_id, event.event_id, event.occurred_at, event.event_type,
        event.actor_id, event.actor_role, event.resource_type, event.resource_id,
        event.action, event.outcome.value, event.reason_code, event.policy_version,
        event.reference, event.before_reference, event.after_reference, event.coi_result,
        list(event.versions), event.justification_ref,
    ))
    return result.rowcount == 1
