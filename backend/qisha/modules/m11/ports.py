"""Public M11 composition ports."""


def create_postgres_aggregation_service(**bindings):
    """Construct the canonical R13 aggregate operation."""
    from .aggregation_postgres import PostgresAggregationService
    return PostgresAggregationService(**bindings)


def create_postgres_aggregate_app(**bindings):
    from .aggregation_http import create_aggregate_app
    return create_aggregate_app(**bindings)


def create_results_app(**bindings):
    """API-M-02/03/04 bound to the current session and the release ledger."""
    from .results_http import create_results_app as create
    return create(**bindings)


def create_reports_app(**bindings):
    """API-RP-01/02/03 bound to the current session and the release ledger."""
    from .report_http import create_reports_app as create
    return create(**bindings)


def create_exports_app(**bindings):
    """API-RP-04/05 over stored reports, their release and the caller's export grant."""
    from .export_http import create_exports_app as create
    return create(**bindings)


def generate_report(sql, session_proof, csrf, key, request):
    """Generate one report inside the caller's open application transaction.

    Commit before using the outcome: a refusal is returned, not raised, so that
    its audit event persists.
    """
    from .report_postgres import generate_in_transaction
    return generate_in_transaction(sql, session_proof, csrf, key, request)


def create_result_release_service(**bindings):
    """Bind the history-aware release of persisted R13 results."""
    from .release_postgres import ResultReleaseService
    return ResultReleaseService(**bindings)


def create_persisted_result_source(**bindings):
    """Bind the concrete canonical R13 measurement source without a proof callback."""
    from .results_postgres import PersistedResultSource
    return PersistedResultSource(**bindings)
