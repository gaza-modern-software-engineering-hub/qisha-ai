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

    @staticmethod
    def current_in_transaction(sql, session_proof, request):
        """Return (result, row), or None when the source is unavailable.

        Source locks are held until the caller's transaction ends. The caller
        must commit before denying: raising inside the transaction would roll
        back the SQL access or denial audit event.
        """
        rows = read_postgres_aggregate_inputs(sql, session_proof, [request])
        try:
            result = verify_persisted_result(request, rows)
        except (PermissionError, ValueError, TypeError, KeyError):
            return None
        return result, rows[0]

    def current(self, session_proof, *, scope, run_id):
        request = dict(scope, run_id=run_id)
        with self._open(session_proof) as sql:
            found = self.current_in_transaction(sql, session_proof, request)
        if found is None:
            raise PermissionError("aggregate_unavailable")
        return found[0]
