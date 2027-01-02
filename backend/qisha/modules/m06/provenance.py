"""Pinned measurement inputs, exact reproduction and run lifecycle."""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
from re import fullmatch
from threading import RLock
from uuid import uuid4

from qisha.modules.m03.contracts import canonical_id, roster_scope_key

from .engine import compute
from .engine_v1 import compute as compute_v1
from .engine_v2 import compute as compute_v2
from .engine_weighted import compute as compute_weighted
from .projection import project_metrics

_INPUTS = {
    "eligible", "observations", "target", "bounds", "applicability",
    "universal_applicability", "policy_approved_at", "compatibility", "raw_unit",
    "skill_map",
}
_BINDINGS = {"source", "scope", "versions"}
# A semantic engine change requires a new version and a retained handler to replay this one.
_ENGINE_VERSION = "S1-BL-026/3"
# Selected explicitly by a snapshot that carries the approved weighted skill map.
_WEIGHTED_ENGINE_VERSION = "S1-BL-026/4"
_ENGINE_HANDLERS = {
    "S1-BL-026/1": compute_v1, "S1-BL-026/2": compute_v2, _ENGINE_VERSION: compute,
    _WEIGHTED_ENGINE_VERSION: compute_weighted,
}
# Raw-unit sources started with version two; stored runs keep that version.
_RAW_SOURCE_ENGINES = {"S1-BL-026/2", _ENGINE_VERSION}
_REQUIRED_INPUTS = _BINDINGS | {"eligible", "observations"}
_DEFINITIONS = {"skills", "skill-maps", "instruments", "targets", "attempt-policies"}
_STATES = {"current", "stale", "superseded"}
_EXACT_METRICS = (
    "status", "E", "K", "V", "A", "improvement_pp", "improvement_raw",
    "pair_coverage_pct", "evidence_coverage_pct", "mean_post_pct",
    "mean_gap_pp", "attainment_pct", "sum_delta", "sum_post", "sum_gap",
    "missing_or_insufficient",
)
_LIFECYCLE = RLock()


def _encode(value):
    kind = type(value)
    if kind in (str, int, bool) or value is None:
        return value
    if kind is Fraction:
        return ["fraction", value.numerator, value.denominator]
    if kind is datetime:
        if value.utcoffset() is None:
            raise ValueError("naive_manifest_timestamp")
        return ["datetime", value.astimezone(timezone.utc).isoformat()]
    if kind is dict:
        if any(type(key) is not str for key in value):
            raise TypeError("manifest_keys_must_be_strings")
        return ["dict", [[key, _encode(value[key])] for key in sorted(value)]]
    if kind in (list, tuple):
        return [kind.__name__, [_encode(item) for item in value]]
    raise TypeError("unsupported_manifest_value")


def _decode(value):
    if not isinstance(value, list):
        return value
    tag, *parts = value
    if tag == "fraction":
        return Fraction(*parts)
    if tag == "datetime":
        return datetime.fromisoformat(parts[0])
    if tag == "dict":
        return {key: _decode(item) for key, item in parts[0]}
    if tag == "list":
        return [_decode(item) for item in parts[0]]
    if tag == "tuple":
        return tuple(_decode(item) for item in parts[0])
    raise ValueError("unknown_manifest_type")


def _payload(value):
    return json.dumps(_encode(value), separators=(",", ":"), allow_nan=False)


def _digest(payload):
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _identifier(value):
    return type(value) is str and bool(value) and value == value.strip()


def _sha256(value):
    return type(value) is str and fullmatch(r"[0-9a-f]{64}", value) is not None


def _reference(value):
    return (type(value) is dict and set(value) == {"id", "sha256"}
            and canonical_id(value["id"]) is not None and _sha256(value["sha256"]))


def _manifest(snapshot):
    if type(snapshot) is not dict or not _REQUIRED_INPUTS <= set(snapshot):
        raise ValueError("snapshot_inputs_required")
    if set(snapshot) - _INPUTS - _BINDINGS - {"engine_version"}:
        raise ValueError("unknown_snapshot_input")
    if snapshot.get("engine_version", _ENGINE_VERSION) not in _ENGINE_HANDLERS:
        raise ValueError("engine_version_unavailable")
    scope, source, versions = (snapshot[key] for key in ("scope", "source", "versions"))
    if roster_scope_key(scope) is None:
        raise ValueError("snapshot_scope_required")
    if (type(source) is not dict or set(source) != {"batch", "destination_sha256"}
            or canonical_id(source["batch"]) is None or not _sha256(source["destination_sha256"])):
        raise ValueError("committed_source_required")
    if type(versions) is not dict:
        raise ValueError("version_set_required")
    raw_source = versions.get("source_contract") == "raw-units/1"
    expected_keys = {"roster", "definitions", "instrument"} | ({"source_contract"} if raw_source else set())
    if set(versions) != expected_keys:
        raise ValueError("version_set_required")
    definitions = versions["definitions"]
    weighted = snapshot.get("engine_version") == _WEIGHTED_ENGINE_VERSION
    if (weighted != ("skill_map" in snapshot)
            or weighted and set(snapshot) & {"bounds", "raw_unit", "compatibility"}):
        raise ValueError("invalid_skill_map_contract")
    if raw_source and (snapshot.get("engine_version", _ENGINE_VERSION) not in _RAW_SOURCE_ENGINES
            or snapshot.get("bounds") is not None or snapshot.get("target") is not None
            or not _identifier(snapshot.get("raw_unit"))
            or snapshot.get("applicability") not in (None, {})
            or snapshot.get("universal_applicability", False) is not False):
        raise ValueError("invalid_raw_source_contract")
    if (versions["roster"] != scope["roster_version_id"]
            or not _identifier(versions["roster"])
            or type(definitions) is not dict
            or (set(definitions) != {"instruments", "attempt-policies"} if raw_source
                else not _DEFINITIONS <= set(definitions))
            or any(not _identifier(kind) or not _reference(ref)
                   for kind, ref in definitions.items())
            or not _reference(versions["instrument"])
            or definitions.get("instruments") != versions["instrument"]):
        raise ValueError("invalid_version_reference")
    if weighted and (type(snapshot["skill_map"]) is not str or "skill-maps" not in definitions
                     or _digest(snapshot["skill_map"]) != definitions["skill-maps"]["sha256"]):
        raise ValueError("approved_definition_mismatch")
    eligible, observations = snapshot["eligible"], snapshot["observations"]
    if (type(eligible) not in (list, tuple) or any(not _identifier(member) for member in eligible)
            or type(observations) not in (list, tuple)
            or any(type(row) is not dict for row in observations)):
        raise ValueError("invalid_roster_or_observations")
    applicability = snapshot.get("applicability")
    if (applicability is not None and (type(applicability) is not dict or any(
            not _identifier(member) or type(applies) is not bool
            for member, applies in applicability.items()))):
        raise ValueError("invalid_applicability")
    if type(snapshot.get("universal_applicability", False)) is not bool:
        raise ValueError("invalid_applicability")
    return _payload({
        **snapshot,
        "engine_version": snapshot.get("engine_version", _ENGINE_VERSION),
        "eligible": sorted(eligible),
        "observations": sorted(observations, key=_payload),
    })


def manifest_digest(snapshot):
    """Hash the typed manifest used to create a calculation run."""
    return _digest(_manifest(snapshot))


def _calculate(snapshot_payload):
    snapshot = _decode(json.loads(snapshot_payload))
    return _ENGINE_HANDLERS[snapshot["engine_version"]](
        **{key: snapshot[key] for key in snapshot.keys() & _INPUTS})


@dataclass(frozen=True, slots=True)
class CalculationRun:
    id: str
    input_manifest_sha256: str = field(repr=False)
    _snapshot_payload: str = field(repr=False)
    _result_payload: str = field(repr=False)
    state: str = field(default="current", compare=False)
    stale_reason: str | None = field(default=None, compare=False)
    _successor: tuple[str, bool] | None = field(default=None, compare=False, repr=False)
    # Not stored: the last correction of the batch that the inputs were read with, 0 for none.
    observation_revision: int = field(default=0, compare=False)

    @classmethod
    def create(cls, *, snapshot):
        payload = _manifest(snapshot)
        return cls(str(uuid4()), _digest(payload), payload, _payload(_calculate(payload)))

    @classmethod
    def from_storage(cls, run_id, *, snapshot_payload, result_payload, manifest_sha256,
                     state="current"):
        """Load an internal record; reproduction verifies it before release."""
        if canonical_id(run_id) is None or not _sha256(manifest_sha256) or state not in _STATES:
            raise ValueError("invalid_calculation_run_record")
        return cls(run_id, manifest_sha256, snapshot_payload, result_payload, state)

    def storage_payload(self):
        """Internal record containing private measurement inputs and results."""
        return {
            "snapshot_payload": self._snapshot_payload,
            "result_payload": self._result_payload,
            "manifest_sha256": self.input_manifest_sha256,
        }

    @property
    def result(self):
        """A detached copy of the original exact result."""
        return _decode(json.loads(self._result_payload))

    @property
    def versions(self):
        return _decode(json.loads(self._snapshot_payload))["versions"]

    @property
    def scope(self):
        return _decode(json.loads(self._snapshot_payload))["scope"]


    @property
    def source(self):
        return _decode(json.loads(self._snapshot_payload))["source"]


def reproduce(run, snapshot=None):
    """Recompute the pinned inputs, returning a result only on an exact match."""
    with _LIFECYCLE:
        try:
            payload = run._snapshot_payload
            if (run.input_manifest_sha256 != _digest(payload)
                    or snapshot is not None and payload != _manifest(snapshot)
                    or payload != _manifest(_decode(json.loads(payload)))):
                return {"match": False, "state": "mismatch", "reason": "input_manifest_changed"}
            result = _calculate(payload)
            if _payload(result) != run._result_payload:
                return {"match": False, "state": "mismatch", "reason": "exact_result_changed"}
        except (ArithmeticError, AttributeError, KeyError, RecursionError, TypeError, ValueError):
            return {"match": False, "state": "unavailable", "reason": "reproduction_failed"}
        return {"match": True, "state": run.state, "result": result}


def measured_span(run):
    """First and last assessment time of the post attempts a run scored, or None.

    Under first_valid a person's scored attempt is the earliest one. Weighted
    item runs are not covered yet, so their times count as unknown.
    """
    snapshot = _decode(json.loads(run._snapshot_payload))
    if snapshot["engine_version"] == _WEIGHTED_ENGINE_VERSION:
        return None
    eligible, times = set(snapshot["eligible"]), {}
    for row in snapshot["observations"]:
        if (row.get("member") in eligible and row.get("occasion") == "post"
                and row.get("status") == "accepted" and row.get("score") is not None):
            times.setdefault(row["member"], []).append(row.get("assessed_at"))
    if not times or any(when is None for attempts in times.values() for when in attempts):
        return None
    scored = [min(attempts) for attempts in times.values()]
    return min(scored), max(scored)


def project_current(run, *, min_cell=5, language="en"):
    """Format an internal candidate from a verified current run."""
    with _LIFECYCLE:
        outcome = reproduce(run)
        if not outcome["match"] or outcome["state"] != "current":
            raise ValueError("current_reproduction_required")
        return project_metrics(outcome["result"], floor=min_cell, language=language)


def mark_stale(runs, dependents, *, reason, record_event=None):
    """Flag current runs after audit succeeds; use one DB transaction for durable writes."""
    with _LIFECYCLE:
        runs = {run.id: run for run in runs}
        dependents = tuple(dependents)
        changing = [run for run in runs.values() if run.state == "current"]
        if record_event is not None:
            for run in changing:
                record_event({"action": "calculation_run.stale", "run_id": run.id, "reason": reason})
        for run in changing:
            object.__setattr__(run, "state", "stale")
            object.__setattr__(run, "stale_reason", reason)
        stale_ids = {run.id for run in runs.values() if run.state == "stale"}
        for dependent in dependents:
            if dependent.get("run_id") in stale_ids:
                dependent["stale"] = True
        return [run.id for run in changing]


def _relink(dependent, successor):
    run_id, differs = successor
    dependent.setdefault("original_run_id", dependent["run_id"])
    dependent["run_id"] = run_id
    dependent["stale"] = False
    if differs:
        dependent.setdefault("original_state", dependent.get("state"))
        dependent["state"] = "needs_re_review"


def register_dependent(run, dependent):
    """Apply the run's current stale status to a dependent attached later."""
    with _LIFECYCLE:
        if dependent.get("run_id") != run.id:
            raise ValueError("dependent_run_mismatch")
        if run.state == "superseded":
            if run._successor is None:
                raise ValueError("successor_unavailable")
            _relink(dependent, run._successor)
        else:
            dependent["stale"] = run.state == "stale"


def reconcile(old_run, new_run, dependents):
    """Preserve approvals when exact metrics are equal after correction.

    The caller supplies the approved successor of the corrected source.
    """
    with _LIFECYCLE:
        if (old_run.state != "stale" or new_run.state != "current"
                or old_run.id == new_run.id):
            raise ValueError("reconcile_requires_matching_stale_and_current_runs")
        previous, replacement = reproduce(old_run), reproduce(new_run)
        if not previous["match"] or not replacement["match"]:
            raise ValueError("reconcile_requires_verified_runs")
        if (roster_scope_key(old_run.scope)[:4] != roster_scope_key(new_run.scope)[:4]
                or old_run.versions["definitions"] != new_run.versions["definitions"]
                or previous["result"]["target"] != replacement["result"]["target"]):
            raise ValueError("reconcile_successor_lineage_mismatch")
        # member_scores exists only on weighted runs, where equal totals can hide
        # that attainment moved between individuals.
        differ = any(_payload(previous["result"].get(key)) != _payload(replacement["result"].get(key))
                     for key in (*_EXACT_METRICS, "member_scores"))
        successor = (new_run.id, differ)
        for dependent in dependents:
            if dependent.get("run_id") == old_run.id:
                _relink(dependent, successor)
        object.__setattr__(old_run, "_successor", successor)
        object.__setattr__(old_run, "state", "superseded")
        return {"metrics_differ": differ}
