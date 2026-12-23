"""Public M11 composition ports."""


def create_postgres_aggregation_service(**bindings):
    """Construct the canonical R13 aggregate operation."""
    from .aggregation_postgres import PostgresAggregationService
    return PostgresAggregationService(**bindings)


def create_postgres_aggregate_app(**bindings):
    from .aggregation_http import create_aggregate_app
    return create_aggregate_app(**bindings)


def create_persisted_result_source(**bindings):
    """Bind the concrete canonical R13 measurement source without a proof callback."""
    from .results_postgres import PersistedResultSource
    return PersistedResultSource(**bindings)
