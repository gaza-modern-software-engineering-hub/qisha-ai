"""M03 local application bindings."""


def create_sqlite_program_store(directory, *, initialize_audit, run_audited, checkpoint):
    """Construct the local P-02/P-07 store with an injected audit binding."""
    from .program_create_sqlite import ProgramCreateSQLite

    return ProgramCreateSQLite(
        directory, initialize_audit=initialize_audit,
        run_audited=run_audited, checkpoint=checkpoint,
    )
