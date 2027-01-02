"""Exports of stored reports (API-RP-04/05): authorize, replay, render and commit at once.

The file is rendered from the replayed report only, in the transaction that
records the export. No byte leaves before that transaction has committed.
"""
import logging
from typing import NamedTuple
from uuid import UUID

from qisha.modules.m02.ports import postgres_current_session
from .export_csv import render_csv
from .release_postgres import _call
from .report_postgres import ReportService, canonical_projection, read_in_transaction
from .results_postgres import record_refusal

_log = logging.getLogger(__name__)
# Past this many replayed reports, a page of the history ends at the next export it may show.
_MAX_EXAMINED = 50
# The query leaves out what the ledger withholds. More failed replays than this are a fault of the store.
_MAX_WITHHELD = 50


class ExportOutcome(NamedTuple):
    """Returned instead of raised: the caller commits first, then denies."""
    refusal: str | None = None
    content: bytes | None = None


def _projection(report):
    """The text whose digest the snapshot stored; the database verifies it."""
    table = report["rows"][0]
    return canonical_projection({key: table[key] for key in ("state", "denominators", "metrics")})


def export_in_transaction(sql, proof, csrf, report_id, grant_id):
    refusal = _call(sql, "SELECT app.m11_authorize_export(%s,%s,%s,%s,true)",
                    proof, csrf, report_id, grant_id)
    if refusal:
        return ExportOutcome(refusal)
    # Listed: a withheld report is refused below, as an export.
    report = read_in_transaction(sql, proof, report_id, listed=True)
    if report.refusal:
        return ExportOutcome(report.refusal)
    projection = content = None
    if report.payload["state"] == "available":
        projection, content = _projection(report.payload), render_csv(report.payload)
    recorded = _call(sql, "SELECT app.m11_commit_export(%s,%s,%s,%s,%s,%s)",
                     proof, csrf, report_id, grant_id, projection, content)
    if "refusal" in recorded:
        return ExportOutcome(recorded["refusal"])
    return ExportOutcome(content=content)


class ExportService:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application
        self._reports = ReportService(open_application=open_application)

    def authorize(self, proof, csrf, report_id):
        """Audited refusal before the request body is read, or None."""
        with self._open(proof) as sql:
            return _call(sql, "SELECT app.m11_authorize_export(%s,%s,%s,NULL,false)",
                         proof, csrf, report_id)

    def export(self, proof, csrf, report_id, grant_id):
        with self._open(proof) as sql:
            return export_in_transaction(sql, proof, csrf, report_id, grant_id)

    def limited(self, proof, action, policy_version, report_id=None):
        """Audit a rate limit refusal. An unknown session is refused as such."""
        with self._open(proof) as sql:
            if postgres_current_session(sql, proof) is None:
                return "unauthenticated"
            record_refusal(sql, proof, resource="R23", action=action, reason="rate_limited",
                           resource_id=report_id, policy_version=policy_version)
        return "rate_limited"

    def list(self, proof, *, limit, after=None):
        """(refusal, page): metadata of the exports whose report would be shown.

        Each distinct report is replayed once, before the page is cut. A report whose replay fails is
        passed over until another export that may be shown is found, or none is left: neither a short
        page nor has_more tells the caller that something was left out. Too many of them end the request.
        """
        def call(position, before=None, shown=None, size=None):
            with self._open(proof) as sql:
                return _call(sql, "SELECT app.m11_list_exports(%s,%s,%s,%s,%s::uuid[])",
                             proof, position, before, size, shown)

        step, verdicts, position, rows = min(limit + 1, _MAX_EXAMINED), {}, after, []
        while True:
            found = call(position, size=step + 1)
            if "refusal" in found:
                return found["refusal"], None
            for candidate in found["reports"][:step]:
                if candidate["id"] not in verdicts:
                    outcome = self._reports.read(proof, candidate["id"], listed=True)
                    if outcome.refusal == "unauthenticated":
                        return outcome.refusal, None
                    verdicts[candidate["id"]] = (outcome.refusal is None
                                                 and outcome.payload["state"] == "available")
                    if list(verdicts.values()).count(False) > _MAX_WITHHELD:
                        _log.error("export_history_fault failed_replays=%d", _MAX_WITHHELD + 1)
                        return "unavailable", None
            shown = [identifier for identifier, allowed in verdicts.items() if allowed]
            if shown:
                # Exports from the first report not examined yet are left for a later round.
                listed = call(after, found["reports"][step]["first"] if found["more"] else None, shown, limit + 1)
                if "refusal" in listed:
                    return listed["refusal"], None
                rows = listed["data"]
            if not found["more"]:
                data = rows[:limit]
                break
            if len(rows) > limit or len(verdicts) >= _MAX_EXAMINED and len(rows) > 1:
                data = rows[:min(limit, len(rows) - 1)]
                break
            position = found["last"]
        more = len(rows) > len(data)
        return None, {"data": data, "page": {"has_more": more, "next_cursor": data[-1]["id"] if more else None}}


def report_identifier(value):
    """A malformed identifier is still resolved, so that its refusal is audited like any other."""
    try:
        return str(UUID(value))
    except ValueError:
        return str(UUID(int=0))
