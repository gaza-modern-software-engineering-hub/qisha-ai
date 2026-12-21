"""S1-BL-027 provenance, reproducibility and stale propagation.

A calculation run pins its full input manifest (eligible roster,
committed observations, target, bounds and definition/roster/instrument
versions) by canonical SHA-256 digest, independent of row order.
Reproduction recomputes from the pinned snapshot and compares exact
fractions; a mismatch is reported, never silently published. When a
source is corrected, the run becomes ``stale`` and dependents move to
``needs_re_review`` — original results and human decisions are preserved,
never overwritten.
"""
import hashlib
import json
import copy
import secrets
from types import MappingProxyType
from fractions import Fraction

from .engine import compute


def _canonical(value):
    if isinstance(value, float):
        raise TypeError("float_refused_in_manifest")
    if isinstance(value, Fraction):
        return {"__fraction__": str(value)}
    if isinstance(value, dict):
        return {"__dict__": {key: _canonical(value[key])
                             for key in sorted(value)}}
    if isinstance(value, tuple):
        return {"tuple": [_canonical(item) for item in value]}
    if isinstance(value, list):
        items = [_canonical(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True))
    return value


def manifest_digest(snapshot):
    payload = json.dumps(_canonical(snapshot), sort_keys=True,
                         separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


class CalculationRun:
    def __init__(self, *, run_id, digest, versions, result):
        self.id = run_id
        self.input_manifest_sha256 = digest
        self.versions = dict(versions)
        self.result = MappingProxyType(copy.deepcopy(dict(result)))
        self.state = "current"

    @classmethod
    def create(cls, *, snapshot, result):
        versions = snapshot.get("versions")
        if not isinstance(versions, dict) or not {
                "roster", "definitions", "instrument"} <= set(versions):
            raise ValueError("version_set_required")
        run = cls(run_id=secrets.token_hex(16),
                  digest=manifest_digest(snapshot),
                  versions=snapshot.get("versions", {}), result=result)
        run.snapshot = copy.deepcopy(snapshot)
        return run


def reproduce(run, snapshot):
    """Recompute from the pinned snapshot; exact comparison only."""
    if manifest_digest(snapshot) != run.input_manifest_sha256:
        return {"match": False, "state": "mismatch",
                "reason": "input_manifest_changed"}
    result = compute(eligible=snapshot["eligible"],
                     observations=snapshot["observations"],
                     target=snapshot.get("target"),
                     bounds=snapshot.get("bounds", ("0", "100")),
                     applicability=snapshot.get("applicability"),
                     universal_applicability=snapshot.get(
                         "universal_applicability", False))
    keys = ("status", "E", "K", "V", "A", "improvement_pp",
            "improvement_raw", "pair_coverage_pct",
            "evidence_coverage_pct", "mean_post_pct", "mean_gap_pp",
            "attainment_pct", "sum_delta", "sum_post", "sum_gap",
            "exclusions")
    match = dict(result) == dict(run.result)
    return {"match": match,
            "state": run.state if match else "mismatch",
            "result": result}


def mark_stale(runs, dependents, *, reason, record_event=None):
    """Mark runs stale and dependents needs_re_review; preserve history."""
    stale = []
    for run in runs:
        if run.state == "current":
            if record_event is not None:
                record_event({"action": "calculation_run.stale",
                              "run_id": run.id, "reason": reason})
            run.state = "stale"
            run.stale_reason = reason
            stale.append(run.id)
    stale_ids = {run.id for run in runs if run.state == "stale"}
    for dependent in dependents:
        if dependent.get("run_id") in stale_ids:
            # Flag exposure to a stale run; BR-072 state change to
            # needs_re_review happens only in reconcile() after the
            # exact-metric comparison.
            dependent["stale"] = True
    return stale


def reconcile(old_run, new_run, dependents):
    """BR-072: dependents need re-review only if exact metrics differ.

    Equal metrics relink dependents to the new current run and preserve
    their state (including approvals); the old run becomes superseded.
    """
    keys = ("status", "E", "K", "V", "A", "improvement_pp",
            "improvement_raw", "pair_coverage_pct",
            "evidence_coverage_pct", "mean_post_pct", "mean_gap_pp",
            "attainment_pct", "sum_delta", "sum_post", "sum_gap")
    if old_run.state != "stale" or new_run.state != "current":
        raise ValueError("reconcile_requires_stale_old_current_new")
    differ = any(old_run.result.get(k) != new_run.result.get(k)
                 for k in keys)
    old_run.state = "superseded"
    for dependent in dependents:
        if dependent.get("run_id") == old_run.id:
            dependent["run_id"] = new_run.id
            dependent["stale"] = False
            if differ:
                dependent["state"] = "needs_re_review"
    return {"metrics_differ": differ}


def recompute_run(snapshot):
    """Recompute a new current run from a frozen corrected snapshot."""
    result = compute(
        eligible=snapshot["eligible"],
        observations=snapshot["observations"],
        target=snapshot.get("target"),
        bounds=snapshot.get("bounds", ("0", "100")),
        applicability=snapshot.get("applicability"),
        universal_applicability=snapshot.get(
            "universal_applicability", False))
    return CalculationRun.create(snapshot=snapshot, result=result)
