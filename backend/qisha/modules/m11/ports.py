"""Public M11 composition ports."""


def create_postgres_aggregation_service(**bindings):
    """Construct the canonical R13 aggregate operation."""
    from .aggregation_postgres import PostgresAggregationService
    return PostgresAggregationService(**bindings)
