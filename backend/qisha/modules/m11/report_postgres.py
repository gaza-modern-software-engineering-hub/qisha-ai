"""Report snapshots over the M11 release ledger (API-RP-01/02/03, FR-027, FR-215/216).

A snapshot stores references and the identifier of the release it was made
from. Every read replays that release and rebuilds the values from the verified
source, so a stored report can never show more than the ledger allows today.
"""
import hashlib
import json
import random
from typing import NamedTuple
from uuid import UUID

from .release_postgres import _call, release_in_transaction
from .results_postgres import record_refusal

_WITHHELD = {"state": "withheld"}
# Replays per list request: each one locks the tenant history. This is the
# contract's default page size; a longer page continues from its cursor.
_MAX_EXAMINED = 50


class ReportOutcome(NamedTuple):
    """Returned instead of raised: the caller commits first, then denies."""
    refusal: str | None = None
    payload: dict | None = None
    replayed: bool = False


def canonical_projection(projection):
    """The one text form of a projection; a snapshot stores the digest of exactly this."""
    return json.dumps(projection, sort_keys=True, separators=(",", ":"))


def _digest(projection):
    return hashlib.sha256(canonical_projection(projection).encode()).hexdigest()


def _report(record, report_type, request, context, projection):
    return {
        "state": "available", "id": record["id"], "report_type": report_type,
        "scope": {key: request[key] for key in ("program_id", "cohort_id", "group_id")},
        "context": context, "generated_at": record["generated_at"],
        "rows": [{"state": "available", "section_ref": "indicators", "context": context,
                  "denominators": projection["denominators"],
                  "metrics": projection["metrics"]}],
        # Omitted when no trace can be shown, as the contract requires.
        **({"decision_traces": record["traces"]} if record.get("traces") else {})}


def _authorized(sql, proof, record, request, authorize_traces):
    """Keep the traces only under a recorded M02 decision on the drafts of this scope."""
    if record.get("traces") and (authorize_traces is None or authorize_traces(sql, proof, request) is not True):
        return {**record, "traces": []}
    return record


def generate_in_transaction(sql, proof, csrf, key, request, *, authorize_traces=None):
    opened = _call(sql, "SELECT app.m11_open_report(%s,%s,%s,%s::jsonb)",
                   proof, csrf, key, json.dumps(request))
    if "refusal" in opened:
        return ReportOutcome(opened["refusal"])
    if opened.get("replay"):
        if opened["report_id"] is None:
            return ReportOutcome(payload=dict(_WITHHELD), replayed=True)
        return read_in_transaction(
            sql, proof, opened["report_id"], authorize_traces=authorize_traces)._replace(replayed=True)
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
    record = _authorized(sql, proof, record, run["request"], authorize_traces)
    return ReportOutcome(payload=_report(
        record, request["report_type"], run["request"], context, projection))


def read_in_transaction(sql, proof, report_id, *, listed=False, authorize_traces=None):
    stored = _call(sql, "SELECT app.m11_resolve_report(%s,%s)", proof, report_id)
    if stored is None:
        return ReportOutcome("not_found")
    if stored.get("session") is False:
        return ReportOutcome("unauthenticated")
    _, context, projection = release_in_transaction(
        sql, proof, stored, expected=stored["release_id"]) or (None, None, None)
    if (projection is not None and context == stored["context"] and _digest(projection) == stored["digest"]):
        stored = _authorized(sql, proof, stored, stored["request"], authorize_traces)
        return ReportOutcome(payload=_report(
            stored, stored["report_type"], stored["request"], context, projection))
    if not listed:
        record_refusal(sql, proof, resource="R22", reason="report_withheld")
    return ReportOutcome(payload=dict(_WITHHELD))


class ReportService:
    def __init__(self, *, open_application, authorize_traces=None):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application
        self._authorize_traces = authorize_traces

    def generate(self, proof, csrf, key, request):
        with self._open(proof) as sql:
            return generate_in_transaction(
                sql, proof, csrf, key, request, authorize_traces=self._authorize_traces)

    def authorize(self, proof, csrf, scope=None):
        """Audited refusal of an unsafe or unprivileged command, or None."""
        with self._open(proof) as sql:
            return _call(sql, "SELECT app.m11_authorize_report(%s,%s,%s::jsonb)",
                         proof, csrf, None if scope is None else json.dumps(scope))

    def read(self, proof, report_id, *, listed=False):
        try:
            report_id = str(UUID(report_id))
        except ValueError:
            # Still resolved, so that the refusal is audited like any other.
            report_id = str(UUID(int=0))
        with self._open(proof) as sql:
            return read_in_transaction(
                sql, proof, report_id, listed=listed, authorize_traces=self._authorize_traces)

    def list(self, proof, *, limit, after=None):
        """Only reports that would be shown in full; nothing hints at the others.

        The query already leaves out what the ledger withholds. A row that still
        fails its replay is omitted without a denial: the caller asked for the
        permitted reports, not for that one, and got them. The audit of the
        evidence read itself is kept.
        """
        examined = min(limit, _MAX_EXAMINED)
        with self._open(proof) as sql:
            candidates = _call(sql, "SELECT app.m11_list_reports(%s,%s,%s)",
                               proof, after, examined + 1)
        if candidates is None:
            return ReportOutcome("unauthenticated")
        data = []
        for identifier in candidates[:examined]:
            outcome = self.read(proof, str(identifier), listed=True)
            if outcome.refusal == "unauthenticated":
                return outcome
            if outcome.refusal is None and outcome.payload["state"] == "available":
                data.append(outcome.payload)
        cursor = None
        if len(candidates) > examined:
            last, following = candidates[examined - 1:]
            cursor = str(last)
            if not data or data[-1]["id"] != cursor:
                # A position between the two rows, so the cursor never names an omitted one.
                cursor = str(UUID(int=random.randrange(last.int + 1, following.int)))
        return ReportOutcome(payload={"data": data, "page": {
            "has_more": cursor is not None, "next_cursor": cursor}})
