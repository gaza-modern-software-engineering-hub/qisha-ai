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


def resolve_aggregate_sources(sql, proof, csrf, components):
    with sql.cursor(row_factory=tuple_row) as cursor:
        row = cursor.execute("SELECT app.m06_resolve_aggregate_sources(%s,%s,%s::jsonb)",
            (proof,csrf,json.dumps(components,allow_nan=False))).fetchone()
        return row[0] if row else None


def commit_aggregate(sql, proof, csrf, key, request, requests):
    with sql.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute("SELECT * FROM app.m06_commit_aggregate(%s,%s,%s,%s::jsonb,%s::jsonb)",
            (proof,csrf,key,json.dumps(request,sort_keys=True,separators=(",",":")),
             json.dumps(requests,sort_keys=True,separators=(",",":")))).fetchone()
