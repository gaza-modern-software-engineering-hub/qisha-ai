"""Canonical committed-run aggregation; public output remains privacy withheld."""
import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from .engine import aggregate
from .provenance import CalculationRun, _decode, _payload, reproduce
from .projection import _held


@dataclass(frozen=True)
class AggregateEvidence:
    """Immutable internal evidence; never expose source identifiers or members."""
    sources: tuple
    result_payload: str

    @property
    def result(self):
        return _decode(json.loads(self.result_payload))


def _requests(requests):
    keys = {"tenant_id", "program_id", "cohort_id", "group_id", "roster_version_id", "run_id"}
    if type(requests) is not list or not 1 <= len(requests) <= 100:
        raise PermissionError("aggregate_unavailable")
    normalized = []
    for request in requests:
        if type(request) is not dict or set(request) != keys:
            raise PermissionError("aggregate_unavailable")
        try:
            normalized.append({key: str(UUID(request[key])) for key in keys})
        except (ValueError, TypeError, AttributeError):
            raise PermissionError("aggregate_unavailable") from None
    return normalized


def _verified_evidence(requests, rows):
    # Called only after the SQL function has authorized every requested source.
    if len(rows) != len(requests) or len({r["run_id"] for r in requests}) != len(requests):
        raise PermissionError("aggregate_unavailable")
    indexed = {str(row[0]): row for row in rows}
    if len(indexed) != len(requests):
        raise PermissionError("aggregate_unavailable")
    scopes = {(r["tenant_id"], r["program_id"], r["cohort_id"]) for r in requests}
    if len(scopes) != 1:
        raise ValueError("INCOMPATIBLE_GROUPS")
    results, sources = [], []
    for request in requests:
        row = indexed.get(request["run_id"])
        if row is None:
            raise PermissionError("aggregate_unavailable")
        identifier, snapshot, result, digest, eligible, destination, batch, receipt, source_rows = row
        run = CalculationRun.from_storage(str(identifier), snapshot_payload=snapshot,
            result_payload=result, manifest_sha256=digest)
        scope = {k: v for k, v in request.items() if k != "run_id"}
        encoded = json.dumps(destination, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if (run.scope != scope or not reproduce(run)["match"]
                or destination.get("scope") != scope
                or hashlib.sha256(encoded.encode()).hexdigest() != receipt
                or run.source != {"batch": str(batch), "destination_sha256": receipt}
                or run.versions["definitions"] != destination.get("versions")):
            raise PermissionError("aggregate_unavailable")
        stored = _decode(json.loads(snapshot))
        committed = {row["id"]: row for row in source_rows}
        for observation in stored["observations"]:
            source_row = committed.get(observation.get("source_record_id"))
            if source_row is None:
                raise PermissionError("aggregate_unavailable")
            cells = source_row["cells"]
            member = destination.get("validation", {}).get("eligible", {}).get(cells.get("trainee_pseudo_id"))
            if (member != observation.get("member")
                    or source_row["row_locator"] != observation.get("row_locator")
                    or cells.get("occasion") != observation.get("occasion")
                    or (None if cells.get("raw_score") == "" else cells.get("raw_score")) != observation.get("score")
                    or cells.get("result_status") != "submitted"):
                raise PermissionError("aggregate_unavailable")
        values = run.result
        members = tuple(sorted(str(member) for member in eligible))
        if (tuple(sorted(values["members"])) != members or values["E"] != len(members)
                or len(set(members)) != len(members)):
            raise PermissionError("aggregate_unavailable")
        definitions = run.versions["definitions"]
        signature = (scope["tenant_id"], scope["program_id"],
                     tuple(sorted((kind, ref["id"], ref["sha256"])
                                  for kind, ref in definitions.items())))
        if values["compatibility"] != signature:
            raise PermissionError("aggregate_unavailable")
        results.append(values)
        sources.append((run.id, run.input_manifest_sha256))
    return AggregateEvidence(tuple(sorted(sources)), _payload(aggregate(results)))


def aggregate_authorized_rows(requests, rows, *, language="en"):
    """Consume checked internal source rows and return only a fixed projection."""
    requests = _requests(requests)
    _verified_evidence(requests, rows)
    return {"operation": "completed", "disclosure": "withheld",
            "projection": _held(language)}
