"""Canonical persisted measurement source for R13 result composition.

Private source only. Public release requires the actual M11 joint-history
ledger transaction; this module grants no disclosure permission.
"""
from qisha.modules.m02.ports import read_postgres_aggregate_inputs
from qisha.modules.m06.ports import verify_persisted_result


class PersistedResultSource:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def current(self, session_proof, *, scope, run_id):
        request = dict(scope, run_id=run_id)
        with self._open(session_proof) as sql:
            rows = read_postgres_aggregate_inputs(sql, session_proof, [request])
            return verify_persisted_result(request, rows)
