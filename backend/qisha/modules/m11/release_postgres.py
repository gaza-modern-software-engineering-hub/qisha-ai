"""History-aware release of persisted R13 results (GR-010, FR-215/216).

One application transaction resolves the authorized scope, reads the source
under lock, records the decision in the release ledger and audits it. A
payload leaves this module only after that transaction has committed.
"""
import json
import logging
from uuid import UUID

from psycopg.rows import tuple_row

from qisha.modules.m06.ports import member_evidence, release_projection
from .results_postgres import PersistedResultSource

_log = logging.getLogger(__name__)
_VERSIONS = {"instruments": "post_instrument_version_id",
             "attempt-policies": "attempt_policy_version_id",
             "skill-maps": "map_version_id", "targets": "target_version_id"}


def _call(sql, statement, *values):
    with sql.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute(statement, values).fetchone()[0]


def _context(request, result, row, decision):
    destination, batch = row[5], str(row[6])
    versions = {"roster_version_id": request["roster_version_id"],
                "post_occurrence_id": destination["validation"]["occurrences"]["post"]}
    for kind, name in _VERSIONS.items():
        if kind in destination["versions"]:
            versions[name] = destination["versions"][kind]["id"]
    return {
        "run_ref": request["run_id"], "version_set": versions,
        "period": {"starts_at": decision["period_start"] + "T00:00:00Z",
                   "ends_at": decision["period_end"] + "T00:00:00Z"},
        "source_refs": [{"kind": "approved_import_batch", "ref": batch}],
        "result_status": result["status"]}


class ResultReleaseService:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def metrics(self, session_proof, run_id, *, language="en"):
        """API-M-04 MetricSet."""
        release = self._evaluate(session_proof, run_id, language)
        if release is None:
            return {"state": "withheld"}
        request, context, projection = release
        return {"state": "available", "temporal_status": "current",
                "context": context, "denominators": projection["denominators"],
                "metrics": projection["metrics"]}

    def run(self, session_proof, run_id, *, language="en"):
        """API-M-03 CalculationRun; exclusion cells stay omitted."""
        release = self._evaluate(session_proof, run_id, language)
        if release is None:
            return {"state": "withheld"}
        return self._detail(*release[:2])

    def runs(self, session_proof, *, limit=50, after=None, language="en"):
        """API-M-02: only runs that released something are listed."""
        with self._open(session_proof) as sql:
            candidates = _call(sql, "SELECT app.m11_list_runs(%s,%s,%s)",
                               session_proof, after, limit + 1)
        if candidates is None:
            raise PermissionError("result_unauthenticated")
        more = len(candidates) > limit
        data = []
        for identifier in candidates[:limit]:
            try:
                release = self._evaluate(session_proof, str(identifier), language)
            except PermissionError:
                continue
            if release is not None:
                data.append(self._detail(*release[:2]))
        return {"data": data, "page": {
            "has_more": more,
            "next_cursor": str(candidates[limit - 1]) if more else None}}

    @staticmethod
    def _detail(request, context):
        return {
            "state": "available", "id": context["run_ref"],
            "kind": ("cohort_skill" if "map_version_id" in context["version_set"]
                     else "cohort_indicator"),
            "execution_state": "succeeded", "temporal_status": "current",
            "scope": {key: request[key]
                      for key in ("program_id", "cohort_id", "group_id")},
            "context": context}

    def _evaluate(self, session_proof, run_id, language):
        """(request, context, projection), None when withheld; else refused."""
        with self._open(session_proof) as sql:
            outcome = self._release(sql, session_proof, run_id, language)
        if outcome is False:
            raise PermissionError("result_unavailable")
        return outcome

    def _release(self, sql, proof, run_id, language):
        try:
            run_id = str(UUID(run_id))
        except (ValueError, TypeError, AttributeError):
            # Still resolved, so that the refusal is audited like any other.
            run_id = str(UUID(int=0))
        request = _call(sql, "SELECT app.m11_resolve_run(%s,%s)", proof, run_id)
        if request is None:
            return False
        # History is locked before the source so tenant releases are ordered.
        _call(sql, "SELECT app.m11_lock_release_history(%s)", proof)
        found = PersistedResultSource.current_in_transaction(sql, proof, request)
        if found is None:
            return False
        result, row = found
        try:
            candidate = member_evidence(request, row)
        except Exception as error:
            _log.error("release_evidence_fault type=%s", type(error).__name__)
            return None
        decision = _call(sql, "SELECT app.m11_record_release(%s,%s::jsonb,%s::jsonb)",
                         proof, json.dumps(request), json.dumps(candidate))
        projection = release_projection(
            result, decision["released"], decision["statistics"], language=language)
        if projection["state"] != "available":
            return None
        return request, _context(request, result, row, decision), projection
