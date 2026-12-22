"""Canonical database authority for the R13 aggregation operation."""
import json

from psycopg.pq import TransactionStatus
from psycopg.rows import tuple_row


def read_aggregate_inputs(sql, session_proof, requests):
    """The checked SQL reader fences M01 and locks current M03 assignments.

    All scopes are checked before any run is opened. This private result
    contains measurement evidence and must never be returned as a projection.
    """
    if (sql.info.transaction_status != TransactionStatus.INTRANS
            or not isinstance(session_proof, str) or not session_proof):
        raise PermissionError("aggregate_unavailable")
    with sql.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute(
            "SELECT * FROM app.m06_read_aggregate_inputs(%s,%s::jsonb)",
            (session_proof, json.dumps(requests, allow_nan=False)),
        ).fetchall()
