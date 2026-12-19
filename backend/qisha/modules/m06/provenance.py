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
import secrets
from fractions import Fraction

from .engine import compute


def _canonical(value):
    if isinstance(value, float):
        raise TypeError("float_refused_in_manifest")
    if isinstance(value, Fraction):
        return {"__fraction__": str(value)}
    if isinstance(value, dict):
        return {key: _canonical(value[key]) for key in sorted(value)}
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
        self.result = result
        self.state = "current"

    @classmethod
    def create(cls, *, snapshot, result):
        return cls(run_id=secrets.token_hex(16),
                   digest=manifest_digest(snapshot),
                   versions=snapshot.get("versions", {}), result=result)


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
    match = all(result.get(key) == run.result.get(key) for key in keys)
    return {"match": match,
            "state": "current" if match else "mismatch",
            "result": result}


def mark_stale(runs, dependents, *, reason, record_event=None):
    """Mark runs stale and dependents needs_re_review; preserve history."""
    stale = []
    for run in runs:
        if run.state == "current":
            run.state = "stale"
            run.stale_reason = reason
            stale.append(run.id)
            if record_event is not None:
                record_event({"action": "calculation_run.stale",
                              "run_id": run.id, "reason": reason})
    stale_ids = {run.id for run in runs if run.state == "stale"}
    for dependent in dependents:
        if dependent.get("run_id") in stale_ids:
            dependent["state"] = "needs_re_review"
    return stale
