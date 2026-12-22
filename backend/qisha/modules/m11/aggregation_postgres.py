"""Compose canonical R13 authority and exact M06 aggregation safely."""
from qisha.modules.m02.ports import read_postgres_aggregate_inputs
from qisha.modules.m06.ports import aggregate_authorized_rows


class PostgresAggregationService:
    """Current M01/M03 authority is concrete SQL, never a permit callback.

    Product M11 history-backed release proof is not yet available for joint
    group aggregates. This operation therefore computes and acknowledges
    valid inputs with fixed withheld slots; it never exposes exact evidence.
    """
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def aggregate(self, session_proof, requests, *, language="en"):
        failure = None
        with self._open(session_proof) as sql:
            rows = read_postgres_aggregate_inputs(sql, session_proof, requests)
            try:
                result = aggregate_authorized_rows(requests, rows, language=language)
            except (PermissionError, ValueError, TypeError, KeyError):
                # Commit the concrete SQL access decision before uniform denial.
                # No exception may roll back the durable denial audit event.
                failure = PermissionError("aggregate_unavailable")
        if failure is not None:
            raise failure
        return result
