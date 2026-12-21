"""S2-BL-014 correction propagation (AC-110, BR-070..072).

Actual integration with existing modules, no parallel system: a new
observation version supersedes the original (preserved), the record is
marked corrected, current runs containing the old observation are marked
stale via M06 provenance, recomputed with the same version set, and
dependents move to needs_re_review only when exact metrics differ
(BR-072); equal metrics relink and preserve the prior decision.
"""
import copy

from ..m06.ports import (mark_runs_stale, reconcile_runs,
                         recompute_run, snapshot_digest)


def correction_propagation(*, observations, runs, dependents,
                           snapshot_for=None, record_event=None):
    """Return a commit_accept(record, event) executing propagation.

    observations: list of observation dicts (id, obs_version, value).
    runs: list of CalculationRun; each run may carry input_observation_ids.
    dependents: recommendation/passport dicts with run_id and state.
    snapshot_for(new_observation) -> frozen snapshot for recomputation.
    Any failure raises before the caller stores the decided record.
    """
    def commit_accept(record, event):
        original_id = record.get("record_ref") or record.get(
            "evidence_item_ref")
        original = next((o for o in observations
                         if o.get("id") == original_id), None)
        if original is None:
            raise ValueError("original_observation_not_found")
        new_observation = copy.deepcopy(original)
        new_observation["id"] = f"{original_id}-v{original.get('obs_version', 1) + 1}"
        new_observation["obs_version"] = original.get("obs_version", 1) + 1
        new_observation["supersedes_id"] = original_id
        if "new_value" in record:
            new_observation["value"] = record["new_value"]
        for field in ("tenant_id", "program_id"):
            if record.get(field) is not None and \
                    original.get(field) != record[field]:
                raise ValueError("propagation_scope_mismatch")
        if any(o.get("supersedes_id") == original_id
               for o in observations):
            raise ValueError("observation_already_superseded")
        current = [run for run in runs if run.state == "current"]
        if any(not isinstance(
                getattr(run, "input_observation_ids", None),
                (tuple, list, set, frozenset))
                or not all(isinstance(i, str) and i
                           for i in run.input_observation_ids)
               for run in current):
            raise ValueError("run_input_linkage_unknown")
        affected = [run for run in current
                    if original_id in run.input_observation_ids]
        # Independent recomputation per affected run: each run's own
        # frozen snapshot, inputs and versions, replacing only the
        # corrected observation. No merged lineage or dependents.
        new_runs = []
        for run in affected:
            if snapshot_for is not None:
                snapshot = snapshot_for(
                    copy.deepcopy(new_observation), run)
            else:
                snapshot = copy.deepcopy(
                    getattr(run, "snapshot", None))
            if not isinstance(snapshot, dict):
                raise ValueError("run_snapshot_unknown")
            snapshot = copy.deepcopy(snapshot)
            if snapshot_digest(snapshot) != run.input_manifest_sha256:
                raise ValueError("run_snapshot_digest_mismatch")
            if snapshot.get("versions") != run.versions:
                raise ValueError("recompute_version_set_changed")
            if "new_value" in record:
                replaced = False
                for obs in snapshot.get("observations", []):
                    if obs.get("member") == original.get("member") \
                            and obs.get("occasion") == \
                            original.get("occasion"):
                        obs["score"] = str(record["new_value"])
                        replaced = True
                if not replaced:
                    raise ValueError(
                        "corrected_value_absent_from_snapshot")
            new_run = recompute_run(snapshot)
            lineage = (set(run.input_observation_ids)
                       - {original_id}) | {new_observation["id"]}
            new_run.input_observation_ids = tuple(sorted(lineage))
            new_runs.append(new_run)
        # Stage every mutation on copies and emit all events first;
        # an audit failure leaves observations, runs and dependents
        # exactly as they were (P10 atomicity, retry-safe).
        staged_runs = [copy.copy(run) for run in affected]
        staged_dependents = [copy.deepcopy(d) for d in dependents]
        events = [{"action": "record.corrected",
                   "record_id": original_id,
                   "new_observation_id": new_observation["id"]}]
        mark_runs_stale(staged_runs, staged_dependents,
                        reason="source_corrected",
                        record_event=events.append)
        outcomes = []
        for old_run, new_run in zip(staged_runs, new_runs):
            outcomes.append(reconcile_runs(
                old_run, new_run, staged_dependents))
        events.append(event)
        if record_event is not None:
            # Single atomic sink call: the binder persists the whole
            # batch in the same transaction or none of it.
            record_event({"action": "correction.propagation",
                          "events": events})
        observations.append(new_observation)
        for run, staged in zip(affected, staged_runs):
            run.state = staged.state
            if hasattr(staged, "stale_reason"):
                run.stale_reason = staged.stale_reason
        for dependent, staged in zip(dependents, staged_dependents):
            dependent.clear()
            dependent.update(staged)
        runs.extend(new_runs)
        return {"new_observation": new_observation,
                "new_run": new_runs[0] if new_runs else None,
                "new_runs": new_runs,
                "metrics_differ": any(o["metrics_differ"]
                                      for o in outcomes)}
    return commit_accept
