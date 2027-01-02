"""The calc.recompute_stale job: rerun a corrected batch with its pinned versions (W04-05 section 14).

The database supplies the input and accepts the result only for the job that this worker has
leased. The approval of the correction is the authority, so the job needs no user session.
"""
import json

from qisha.modules.m00.ports import bind_lease

from .provenance import _EXACT_METRICS, CalculationRun, _decode, _payload, reproduce
from .snapshot import _committed_observations


def recompute(inputs):
    """Return one successor for each stale run, or raise when the stored evidence does not agree."""
    validation, corrected = inputs["validation"], set(inputs["corrected"])
    observations = _committed_observations(
        [(row["cells"], row["id"], row["row_locator"]) for row in inputs["rows"]],
        validation=validation, instrument=tuple(validation["instrument"]), eligible=validation["eligible"])

    def untouched(rows):
        return sorted(_payload(row) for row in rows if row["source_record_id"] not in corrected)

    made = []
    for stored in inputs["runs"]:
        old = CalculationRun.from_storage(
            stored["id"], snapshot_payload=stored["snapshot_payload"], result_payload=stored["result_payload"],
            manifest_sha256=stored["manifest_sha256"], state="stale")
        previous = reproduce(old)
        if not previous["match"]:
            raise ValueError("stale_run_not_reproducible")
        snapshot = _decode(json.loads(stored["snapshot_payload"]))
        if untouched(snapshot["observations"]) != untouched(observations):
            raise ValueError("uncorrected_observation_changed")
        # Everything else, the engine version included, stays as the first run pinned it.
        new = CalculationRun.create(snapshot={**snapshot, "observations": observations})
        result = new.result
        made.append({
            "run_id": old.id, "id": new.id, **new.storage_payload(),
            "metrics_differ": any(_payload(previous["result"].get(key)) != _payload(result.get(key))
                                  for key in (*_EXACT_METRICS, "member_scores"))})
    return made


def perform_recompute(db, proof, job):
    """Read, compute without a transaction, then save, link and complete the job in one."""
    with db.transaction():
        bind_lease(db, proof)
        inputs = db.execute("SELECT app.m06_recompute_inputs()").fetchone()[0]
    made = recompute(inputs)
    with db.transaction():
        bind_lease(db, proof)
        return db.execute("SELECT app.m06_finish_recompute(%s, %s::jsonb)",
                          (inputs["revision"], json.dumps(made))).fetchone()[0]
