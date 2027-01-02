"""The calc.run job: the first run of a committed batch, computed from its approved versions."""
import json
from datetime import datetime

from qisha.modules.m00.ports import bind_lease

from .snapshot import create_run

_READS = 3


def compute_run(inputs):
    """Return the run of the requested inputs, or raise when the stored evidence does not agree."""
    destination, definitions = inputs["destination"], inputs["definitions"]
    scope, eligible = destination["scope"], destination["validation"]["eligible"]
    # The frozen roster decides who is eligible; the batch adds only the pseudonyms it was validated with.
    if len(set(eligible.values())) != len(eligible) or sorted(eligible.values()) != sorted(inputs["members"]):
        raise ValueError("roster_changed_since_validation")
    bundle = {
        "scope": [scope[key] for key in ("tenant_id", "program_id", "cohort_id", "group_id")],
        "versions": destination["versions"], "instrument": destination["validation"]["instrument"],
        "content": {kind: artifact["content"] for kind, artifact in definitions.items()},
        "policy_approved_at": datetime.fromisoformat(definitions["attempt-policies"]["approval_time"]),
        **({"measurement_mode": "raw_units"} if destination.get("measurement_mode") == "raw_units" else {})}
    roster = {"scope": scope, "status": "frozen", "memberships": [
        {"trainee_in_program_id": member, "trainee_pseudo_id": pseudo, "eligible": True}
        for pseudo, member in eligible.items()]}
    run = create_run(
        inputs["batch"], destination, inputs["destination_sha256"], inputs["validated_sha256"],
        [(row["cells"], row["id"], row["row_locator"]) for row in inputs["rows"]],
        scope=scope, roster=roster, definitions=bundle)
    return {"id": inputs["run_id"], **run.storage_payload()}


def perform_run(db, proof, job):
    """Read, compute without a transaction, then save and complete the job in one."""
    for _ in range(_READS):
        with db.transaction():
            bind_lease(db, proof)
            inputs = db.execute("SELECT app.m06_run_inputs()").fetchone()[0]
        made = compute_run(inputs)
        with db.transaction():
            bind_lease(db, proof)
            outcome = db.execute("SELECT app.m06_finish_run(%s, %s::jsonb)",
                                 (inputs["revision"], json.dumps(made))).fetchone()[0]
        if outcome != "moved":
            return outcome
    # The lease runs out and the job is tried again within its bound.
    raise RuntimeError("corrections_kept_arriving")
