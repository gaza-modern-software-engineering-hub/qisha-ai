"""Composition for local QISHA fixtures."""

from qisha.modules.m03.ports import create_sqlite_program_store
from qisha.modules.m12.ports import local_audit_binding


def create_local_program_store(directory, *, checkpoint=None):
    """Bind a new synthetic M03 store to M12's SQLite audit transaction runner."""
    initialize, run, resolve_checkpoint = local_audit_binding(checkpoint)
    return create_sqlite_program_store(
        directory, initialize_audit=initialize, run_audited=run, checkpoint=resolve_checkpoint,
    )
