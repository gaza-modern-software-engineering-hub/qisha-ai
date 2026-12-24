"""Report snapshots over the M11 release ledger (API-RP-01/02/03, FR-027, FR-215/216).

A snapshot stores references and the identifier of the release it was made
from. Every read replays that release and rebuilds the values from the verified
source, so a stored report can never show more than the ledger allows today.
"""
import hashlib
import json
from typing import NamedTuple
from uuid import UUID

from .release_postgres import _call, release_in_transaction
from .results_postgres import record_refusal

_WITHHELD = {"state": "withheld"}


class ReportOutcome(NamedTuple):
    """Returned instead of raised: the caller commits first, then denies."""
    refusal: str | None = None
    payload: dict | None = None
    replayed: bool = False


def _digest(projection):
    return hashlib.sha256(json.dumps(
        projection, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _report(record, report_type, request, context, projection):
    return {
        "state": "available", "id": record["id"], "report_type": report_type,
        "scope": {key: request[key] for key in ("program_id", "cohort_id", "group_id")},
        "context": context, "generated_at": record["generated_at"],
        "rows": [{"state": "available", "section_ref": "indicators", "context": context,
                  "denominators": projection["denominators"],
                  "metrics": projection["metrics"]}]}


def generate_in_transaction(sql, proof, csrf, key, request):
    opened = _call(sql, "SELECT app.m11_open_report(%s,%s,%s,%s::jsonb)",
                   proof, csrf, key, json.dumps(request))
    if "refusal" in opened:
        return ReportOutcome(opened["refusal"])
    if opened.get("replay"):
        if opened["report_id"] is None:
            return ReportOutcome(payload=dict(_WITHHELD), replayed=True)
        return read_in_transaction(sql, proof, opened["report_id"])._replace(replayed=True)
    run, release, context, projection = opened["run"], None, None, None
    if run is not None:
        release, context, projection = (
            release_in_transaction(sql, proof, run) or (None, None, None))
    shown = projection is not None
    record = _call(
        sql, "SELECT app.m11_store_report(%s,%s,%s,%s::jsonb,%s,%s,%s::jsonb,%s)",
        proof, csrf, key, json.dumps(request), run["request"]["run_id"] if shown else None,
        release if shown else None, json.dumps(context) if shown else None,
        _digest(projection) if shown else None)
    if not shown:
        return ReportOutcome(payload=dict(_WITHHELD))
    return ReportOutcome(payload=_report(
        record, request["report_type"], run["request"], context, projection))


def read_in_transaction(sql, proof, report_id):
    stored = _call(sql, "SELECT app.m11_resolve_report(%s,%s)", proof, report_id)
    if stored is None:
        return ReportOutcome("not_found")
    if stored.get("session") is False:
        return ReportOutcome("unauthenticated")
    # Kept outside the savepoint, so that undoing a new decision keeps the lock.
    _call(sql, "SELECT app.m11_lock_release_history(%s)", proof)
    sql.execute("SAVEPOINT report_replay")
    release, context, projection = (
        release_in_transaction(sql, proof, stored) or (None, None, None))
    if (projection is not None and release == stored["release_id"]
            and context == stored["context"] and _digest(projection) == stored["digest"]):
        return ReportOutcome(payload=_report(
            stored, stored["report_type"], stored["request"], context, projection))
    # Nothing is shown, so a decision that differs from the stored one is not a release.
    sql.execute("ROLLBACK TO SAVEPOINT report_replay")
    record_refusal(sql, proof, resource="R22", reason="report_withheld")
    return ReportOutcome(payload=dict(_WITHHELD))


class ReportService:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def generate(self, proof, csrf, key, request):
        with self._open(proof) as sql:
            return generate_in_transaction(sql, proof, csrf, key, request)

    def read(self, proof, report_id):
        try:
            report_id = str(UUID(report_id))
        except ValueError:
            # Still resolved, so that the refusal is audited like any other.
            report_id = str(UUID(int=0))
        with self._open(proof) as sql:
            return read_in_transaction(sql, proof, report_id)

    def list(self, proof, *, limit, after=None):
        """Only reports that would be shown in full; nothing hints at the others."""
        data, exhausted = [], False
        while len(data) <= limit and not exhausted:
            with self._open(proof) as sql:
                candidates = _call(sql, "SELECT app.m11_list_reports(%s,%s,%s)",
                                   proof, after, limit + 1)
            if candidates is None:
                return ReportOutcome("unauthenticated")
            exhausted = len(candidates) <= limit
            for identifier in candidates:
                after = identifier
                outcome = self.read(proof, str(identifier))
                if outcome.refusal == "unauthenticated":
                    return outcome
                if outcome.refusal is None and outcome.payload["state"] == "available":
                    data.append(outcome.payload)
                if len(data) > limit:
                    break
        more = len(data) > limit
        data = data[:limit]
        return ReportOutcome(payload={"data": data, "page": {
            "has_more": more, "next_cursor": data[-1]["id"] if more else None}})
