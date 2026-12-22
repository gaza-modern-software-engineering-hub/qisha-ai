"""Public M11 report port."""


def create_report_app(source, **bindings):
    from .report_http import create_report_app as _create

    return _create(source, **bindings)


def create_postgres_export_commit(**bindings):
    """Construct the canonical bound export transaction adapter."""
    from .export_postgres import PostgresExportCommit
    return PostgresExportCommit(**bindings)
