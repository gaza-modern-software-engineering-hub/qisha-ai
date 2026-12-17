"""M03 local application bindings."""


def create_sqlite_program_store(directory, *, initialize_audit, run_audited, checkpoint):
    """Construct the local P-02/P-07 store with an injected audit binding."""
    from .program_create_sqlite import ProgramCreateSQLite

    return ProgramCreateSQLite(
        directory, initialize_audit=initialize_audit,
        run_audited=run_audited, checkpoint=checkpoint,
    )


def create_postgres_staff_routes(**bindings):
    """Compose staff-assignment writers against the canonical authority store."""
    from .cohort_staff_postgres import create_postgres_cohort_staff_handler

    return create_postgres_cohort_staff_handler(**bindings)


def create_postgres_staff_reader(sql, session_proof):
    """Read M03 staff authority using the consumer's transaction."""
    from .cohort_staff_postgres import PostgresStaffAssignmentReader

    return PostgresStaffAssignmentReader(sql, session_proof)


def create_postgres_roster_routes(**bindings):
    from .roster_postgres import create_postgres_roster_handler

    return create_postgres_roster_handler(**bindings)
