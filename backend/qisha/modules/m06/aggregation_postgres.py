"""Canonical committed-run aggregation; public output remains privacy withheld."""
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from uuid import UUID

from .engine import aggregate
from .provenance import CalculationRun, _decode, _payload, reproduce
from .projection import _held
from .snapshot import _committed_observations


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
        identifier, snapshot, result, digest, eligible, destination, batch, receipt, source_rows, payloads = row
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
        validation = destination.get("validation", {})
        eligible_map = validation.get("eligible", {})
        if (len(set(eligible_map.values())) != len(eligible_map)
                or sorted(eligible_map.values()) != sorted(str(value) for value in eligible)):
            raise PermissionError("aggregate_unavailable")
        expected_observations = _committed_observations(
            [(row["cells"], row["id"], row["row_locator"]) for row in source_rows],
            validation=validation, instrument=tuple(validation.get("instrument", ())),
            eligible=eligible_map,
        )
        if sorted(map(_payload, expected_observations)) != sorted(map(_payload, stored["observations"])):
            raise PermissionError("aggregate_unavailable")
        values = run.result
        definitions = run.versions["definitions"]
        if set(payloads) != set(definitions):
            raise PermissionError("aggregate_unavailable")
        contents = {}
        for kind, reference in definitions.items():
            artifact = payloads[kind]
            text = artifact["content"]
            if (artifact["id"] != reference["id"] or artifact["sha256"] != reference["sha256"]
                    or artifact["kind"] != kind or artifact["approved_by"] == artifact["drafted_by"]
                    or hashlib.sha256(text.encode()).hexdigest() != reference["sha256"]):
                raise PermissionError("aggregate_unavailable")
            contents[kind] = json.loads(text, parse_float=str)
        instrument = contents["instruments"]
        raw = (run.versions.get("source_contract") == "raw-units/1"
               or destination.get("measurement_mode") == "raw_units")
        if raw:
            unit = instrument.get("raw_unit")
            policy = contents["attempt-policies"]
            if (run.versions.get("source_contract") != "raw-units/1"
                    or destination.get("measurement_mode") != "raw_units"
                    or set(definitions) != {"instruments", "attempt-policies"}
                    or instrument.get("measurement_type") not in {"knowledge", "observed_performance"}
                    or not isinstance(unit, str) or not unit.strip()
                    or "scale_l" in instrument or "scale_u" in instrument
                    or "target" in destination or validation.get("measurement_mode") != "raw_units"
                    or validation.get("bounds") is not None or validation.get("raw_unit") != unit
                    or stored.get("raw_unit") != unit or stored.get("bounds") is not None
                    or stored.get("target") is not None or stored.get("applicability") not in (None, {})
                    or stored.get("universal_applicability", False) is not False
                    or values["raw_unit"] != unit or values["bounds"] is not None or values["target"] is not None
                    or values["status"] != "RAW_UNITS_ONLY" or values["V"] != 0 or values["A"] != 0
                    or any(values[name] is not None for name in ("improvement_pp", "evidence_coverage_pct",
                        "attainment_pct", "mean_post_pct", "mean_gap_pp", "missing_or_insufficient"))
                    or destination.get("instrument") != definitions["instruments"]["id"]
                    or destination.get("policy") != definitions["attempt-policies"]["id"]
                    or policy.get("instrument_version_id") != definitions["instruments"]["id"]
                    or policy.get("selection_rule") != "first_valid"
                    or datetime.fromisoformat(payloads["attempt-policies"]["approval_time"]) != stored.get("policy_approved_at")):
                raise PermissionError("aggregate_unavailable")
        else:
            target = contents["targets"]
            if (instrument.get("measurement_type") not in {"knowledge","observed_performance"}
                    or tuple(Fraction(str(instrument[key])) for key in ("scale_l","scale_u")) != values["bounds"]
                    or Fraction(str(target["value"])) != values["target"]
                    or datetime.fromisoformat(payloads["attempt-policies"]["approval_time"]) != stored.get("policy_approved_at")):
                raise PermissionError("aggregate_unavailable")
            mapping=contents["skill-maps"]
            policy=contents["attempt-policies"]
            if (any(target.get(field)!=definitions[kind]["id"] for field,kind in (
                    ("skill_version_id","skills"),("map_version_id","skill-maps"),("instrument_version_id","instruments")))
                    or any(mapping.get(field)!=target.get(field) for field in ("skill_version_id","instrument_version_id"))
                    or policy.get("instrument_version_id")!=definitions["instruments"]["id"]
                    or policy.get("selection_rule")!="first_valid"
                    or destination.get("target")!=definitions["targets"]["id"]
                    or destination.get("policy")!=definitions["attempt-policies"]["id"]
                    or not target["valid_from"]<=destination["as_of"]<target["valid_until"]
                    or tuple(map(str,validation.get("bounds",()))) != tuple(map(str,(instrument["scale_l"],instrument["scale_u"])))):
                raise PermissionError("aggregate_unavailable")
            approved = target.get("applicability", {"universal":False,"assertions":{}})
            if ((stored.get("applicability") or {}) != {key:state=="valid" for key,state in approved["assertions"].items()}
                    or stored.get("universal_applicability",False) is not approved["universal"]):
                raise PermissionError("aggregate_unavailable")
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


def verified_run(request, rows):
    """The one run behind canonically authorized rows, checked against its committed source."""
    _verified_evidence([request], rows)
    identifier, snapshot, result, digest = rows[0][:4]
    return CalculationRun.from_storage(
        str(identifier), snapshot_payload=snapshot, result_payload=result, manifest_sha256=digest)


def aggregate_authorized_rows(requests, rows, *, language="en"):
    """Consume checked internal source rows and return only a fixed projection."""
    requests = _requests(requests)
    _verified_evidence(requests, rows)
    return {"operation": "completed", "disclosure": "withheld",
            "projection": _held(language)}
