"""M12 local audit bindings."""


def local_audit_binding(checkpoint=None):
    """Supply the initializer, transaction runner and checkpoint resolver."""
    from .audit_chain import local_audit_components

    return local_audit_components(checkpoint)
