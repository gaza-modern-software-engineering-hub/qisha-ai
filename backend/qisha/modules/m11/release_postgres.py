"""History-aware release of persisted R13 results (GR-010, FR-215/216).

One application transaction resolves the authorized scope, reads the source
under lock, records the decision in the release ledger and audits it. The
payload leaves this module only after that transaction has committed.
"""
import json
import logging
from uuid import UUID

from psycopg.rows import tuple_row

from qisha.modules.m06.ports import member_evidence, release_projection
from .results_postgres import PersistedResultSource

_log = logging.getLogger(__name__)


class ResultReleaseService:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def metrics(self, session_proof, run_id, *, language="en"):
        with self._open(session_proof) as sql:
            payload = self._release(sql, session_proof, run_id, language)
        if payload is None:
            raise PermissionError("result_unavailable")
        return payload

    def _release(self, sql, proof, run_id, language):
        def call(statement, *values):
            with sql.cursor(row_factory=tuple_row) as cursor:
                return cursor.execute(statement, values).fetchone()[0]

        try:
            run_id = str(UUID(run_id))
        except (ValueError, TypeError, AttributeError):
            # Still resolved, so that the refusal is audited like any other.
            run_id = str(UUID(int=0))
        request = call("SELECT app.m11_resolve_run(%s,%s)", proof, run_id)
        if request is None:
            return None
        # History is locked before the source so tenant releases are ordered.
        call("SELECT app.m11_lock_release_history(%s)", proof)
        found = PersistedResultSource.current_in_transaction(sql, proof, request)
        if found is None:
            return None
        result, row = found
        try:
            candidate = member_evidence(request, row)
        except Exception as error:
            _log.error("release_evidence_fault type=%s", type(error).__name__)
            return {"state": "withheld"}
        decision = call("SELECT app.m11_record_release(%s,%s::jsonb,%s::jsonb)",
                        proof, json.dumps(request), json.dumps(candidate))
        return release_projection(
            result, decision["released"], decision["statistics"], language=language)
