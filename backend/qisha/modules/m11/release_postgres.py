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
from .results_postgres import PersistedResultSource, record_refusal

_log = logging.getLogger(__name__)
_VERSIONS = {"instruments": "post_instrument_version_id",
             "attempt-policies": "attempt_policy_version_id",
             "skill-maps": "map_version_id", "targets": "target_version_id"}
_SCOPES = ("program_id", "cohort_id", "group_id")


def _call(sql, statement, *values):
    with sql.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute(statement, values).fetchone()[0]


def _dated(resolved):
    """The contract needs both ends of the period; an open cohort has none."""
    return bool(resolved["period_start"] and resolved["period_end"])


def _context(request, result, row, period):
    destination, batch = row[5], str(row[6])
    versions = {"roster_version_id": request["roster_version_id"],
                "post_occurrence_id": destination["validation"]["occurrences"]["post"]}
    for kind, name in _VERSIONS.items():
        if kind in destination["versions"]:
            versions[name] = destination["versions"][kind]["id"]
    return {
        "run_ref": request["run_id"], "version_set": versions,
        "period": {"starts_at": period["period_start"] + "T00:00:00Z",
                   "ends_at": period["period_end"] + "T00:00:00Z"},
        "source_refs": [{"kind": "approved_import_batch", "ref": batch}],
        # Set by the run's configuration, never by anyone's results.
        "result_status": result["status"]}


def release_in_transaction(sql, proof, resolved, *, expected=None):
    """Record or replay the M11 release of one authorized run.

    Returns None when the source is unavailable, otherwise (release id, context,
    projection); the last two are None when nothing may be shown. The caller
    owns the transaction and must commit before it responds or denies.

    With an expected release this is a replay: any other decision is undone,
    because nothing is shown. Only the ledger write is undone, so the audit of
    the source read and of its refusals persists.
    """
    request = resolved["request"]
    # History is locked before the source so tenant releases are ordered.
    _call(sql, "SELECT app.m11_lock_release_history(%s)", proof)
    found = PersistedResultSource.current_in_transaction(sql, proof, request)
    if found is None:
        return None
    result, row = found
    if not _dated(resolved):
        return None, None, None
    try:
        candidate = member_evidence(request, row)
    except Exception as error:
        _log.error("release_evidence_fault type=%s", type(error).__name__)
        record_refusal(sql, proof)
        return None, None, None
    if expected is not None:
        sql.execute("SAVEPOINT release_replay")
    decision = _call(sql, "SELECT app.m11_record_release(%s,%s::jsonb,%s::jsonb)",
                     proof, json.dumps(request), json.dumps(candidate))
    release = decision.get("release_id")
    if expected is not None and release != expected:
        sql.execute("ROLLBACK TO SAVEPOINT release_replay")
        return None, None, None
    projection = release_projection(result, decision["released"], decision["statistics"])
    if projection["state"] != "available":
        return release, None, None
    return release, _context(request, result, row, resolved), projection


class ResultReleaseService:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def metrics(self, session_proof, run_id):
        """API-M-04 MetricSet: the only read that records a release."""
        release = self._transaction(session_proof, run_id, self._release)
        if release is None:
            return {"state": "withheld"}
        context, projection = release
        return {"state": "available", "temporal_status": "current",
                "context": context, "denominators": projection["denominators"],
                "metrics": projection["metrics"]}

    def run(self, session_proof, run_id):
        """API-M-03 CalculationRun, once a release exists: no counts or values."""
        return self._transaction(session_proof, run_id, self._detail)

    def runs(self, session_proof, *, limit=50, after=None, filters=None):
        """API-M-02: released runs of the caller's scopes; nothing hints at others."""
        filters, data = filters or {}, []
        # Only current run results are ever released, and no aggregate runs.
        empty = (filters.get("temporal_status", "current") != "current"
                 or filters.get("kind") == "aggregate")
        exhausted = False
        scopes = json.dumps({key: filters[key] for key in _SCOPES if key in filters})
        while len(data) <= limit and not exhausted:
            with self._open(session_proof) as sql:
                candidates = _call(sql, "SELECT app.m11_list_runs(%s,%s,%s,%s::jsonb)",
                                   session_proof, after, limit + 1, scopes)
            if candidates is None:
                raise PermissionError("result_unauthenticated")
            if empty:
                candidates = []
            exhausted = len(candidates) <= limit
            for identifier in candidates:
                if len(data) > limit:
                    break
                after = identifier
                try:
                    item = self.run(session_proof, str(identifier))
                except PermissionError as error:
                    if str(error) != "result_unavailable":
                        raise
                    continue
                if item["state"] == "available" and filters.get("kind", item["kind"]) == item["kind"]:
                    data.append(item)
        more = len(data) > limit
        data = data[:limit]
        return {"data": data, "page": {
            "has_more": more, "next_cursor": data[-1]["id"] if more else None}}

    def _transaction(self, session_proof, run_id, read):
        try:
            run_id = str(UUID(run_id))
        except (ValueError, TypeError, AttributeError):
            # Still resolved, so that the refusal is audited like any other.
            run_id = str(UUID(int=0))
        refusal, outcome = "result_unavailable", None
        # A denial audit must commit, so refusals are raised after the block.
        with self._open(session_proof) as sql:
            resolved = _call(sql, "SELECT app.m11_resolve_run(%s,%s)", session_proof, run_id)
            if resolved is not None and resolved.get("session") is False:
                refusal = "result_unauthenticated"
            elif resolved is not None:
                found, outcome = read(sql, session_proof, resolved)
                if found:
                    refusal = None
        if refusal:
            raise PermissionError(refusal)
        return outcome

    @staticmethod
    def _detail(sql, proof, resolved):
        request = resolved["request"]
        found = PersistedResultSource.current_in_transaction(sql, proof, request)
        if found is None:
            return False, None
        if not resolved["released"] or not _dated(resolved):
            return True, {"state": "withheld"}
        context = _context(request, *found, resolved)
        return True, {
            "state": "available", "id": context["run_ref"],
            "kind": ("cohort_skill" if "map_version_id" in context["version_set"]
                     else "cohort_indicator"),
            "execution_state": "succeeded", "temporal_status": "current",
            "scope": {key: request[key]
                      for key in _SCOPES},
            "context": context}

    @staticmethod
    def _release(sql, proof, resolved):
        outcome = release_in_transaction(sql, proof, resolved)
        if outcome is None:
            return False, None
        _, context, projection = outcome
        return True, None if projection is None else (context, projection)
