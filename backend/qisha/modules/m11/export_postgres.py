"""Exports of stored reports (API-RP-04/05): authorize, replay, render and commit at once.

The file is rendered from the replayed report only, in the transaction that
records the export. No byte leaves before that transaction has committed.
"""
import json
from typing import NamedTuple
from uuid import UUID

from .export_csv import render_csv
from .release_postgres import _call
from .report_postgres import read_in_transaction


class ExportOutcome(NamedTuple):
    """Returned instead of raised: the caller commits first, then denies."""
    refusal: str | None = None
    content: bytes | None = None


def _projection(report):
    """The text whose digest the snapshot stored; the database verifies it."""
    table = report["rows"][0]
    return json.dumps({key: table[key] for key in ("state", "denominators", "metrics")},
                      sort_keys=True, separators=(",", ":"))


def export_in_transaction(sql, proof, csrf, report_id, grant_id, locale):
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
        projection, content = _projection(report.payload), render_csv(report.payload, locale)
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

    def authorize(self, proof, csrf, report_id):
        """Audited refusal before the request body is read, or None."""
        with self._open(proof) as sql:
            return _call(sql, "SELECT app.m11_authorize_export(%s,%s,%s,NULL,false)",
                         proof, csrf, report_id)

    def export(self, proof, csrf, report_id, grant_id, locale):
        with self._open(proof) as sql:
            return export_in_transaction(sql, proof, csrf, report_id, grant_id, locale)

    def list(self, proof, *, limit, after=None):
        """(refusal, page): metadata of the exports the caller may see."""
        with self._open(proof) as sql:
            found = _call(sql, "SELECT app.m11_list_exports(%s,%s,%s)", proof, after, limit)
        if "refusal" in found:
            return found["refusal"], None
        data, more = found["data"][:limit], len(found["data"]) > limit
        return None, {"data": data, "page": {
            "has_more": more, "next_cursor": data[-1]["id"] if more else None}}


def report_identifier(value):
    """A malformed identifier is still resolved, so that its refusal is audited like any other."""
    try:
        return str(UUID(value))
    except ValueError:
        return str(UUID(int=0))
