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
