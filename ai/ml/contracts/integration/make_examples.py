"""Replays a complete integration walkthrough against the synthetic QALE prototype and records every request/response pair, in the shape of the PROPOSED OpenAPI
contract (v1.10). Each response is produced by the real prototype (not typed by hand) and validated against its schema by tests/adaptive/test_integration_examples.py.
Large row lists are truncated in the file (request_rows_total says how many were sent; request_sha256 covers the full body). Synthetic data only.
Run: python -I -B make_examples.py <empty work dir>   (writes examples/walkthrough.json next to this file)"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "pipeline" / "l2" / "adaptive"))
import qale  # noqa: E402
import sim  # noqa: E402

P1 = {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290}
P2 = {"dev_cutoff": 390, "eval_from": 400, "eval_to": 490}


def build(work, full=None):
    plat, ctx = sim.platform(os.path.join(work, "walk"), sim.POLICY, ("A", "B"))
    a = ctx["A"]
    pa = ctx["platform:A"]
    calls = []

    def call(name, method, path, schema, fn, body=None, status=200, params=None):
        try:
            out, st = fn(), status
        except qale.Denied as err:
            out, st = {"code": "TENANT_MISMATCH" if str(err) == "tenant_mismatch" else "DENIED", "message": "denied"}, 403
        except qale.Refused as err:
            out, st = {"code": "STATE_CONFLICT" if str(err) == "state_conflict" else "REFUSED", "message": str(err)}, 409
        sent = json.dumps(body, sort_keys=True) if body is not None else ""
        if full is not None and body is not None:
            full[name] = json.loads(sent)  # v1.14: the complete body, for replay
        rec = {"name": name, "method": method, "path": path, "path_params": params or {}, "response_status": st, "response_schema": schema if st < 400 else "Error", "response": out}
        if body is not None:
            shown = json.loads(json.dumps(body))
            if "rows" in shown:
                rec["request_rows_total"] = len(shown["rows"])
                shown["rows"] = shown["rows"][:2]
            rec["request"], rec["request_sha256"] = shown, hashlib.sha256(sent.encode("utf-8")).hexdigest()
        calls.append(rec)
        return out

    T = "/tenants/{tenant_id}"
    P = {"tenant_id": "A"}
    call("register source mapping", "POST", T + "/source-mappings", "SourceMappingResult", lambda: plat.register_source_mapping(a, "A", sim.SCHEMAS["A"]), {"mapping": sim.SCHEMAS["A"]}, 200, P)
    for b, period in (("b1", 1), ("b2", 2)):
        rows = sim.to_source("A", sim.gen("A", 450, period, 5, sim.INSTITUTIONS["A"]))
        body = {"dataset_id": b, "source_schema": {"schema_id": "inst-a-sis", "schema_version": 1}, "rows": rows}
        call("submit institutional data %s" % b, "POST", T + "/datasets", "DatasetAccepted", lambda: plat.ingest_source(a, "A", b, "inst-a-sis", 1, rows), body, 202, P)
        call("batch validation / readiness %s" % b, "GET", T + "/datasets/{dataset_id}/readiness", "DatasetReadiness", lambda: plat.dataset_readiness(a, "A", b), None, 200, dict(P, dataset_id=b))
    call("tenant-level readiness", "GET", T + "/readiness", "DatasetReadiness", lambda: plat.tenant_readiness(a, "A"), None, 200, P)
    call("model availability before any model", "GET", T + "/model", "ModelAvailability", lambda: plat.model_availability(a, "A"), None, 200, P)
    body = {"dataset_ids": ["b1", "b2"], "kind": "initial", "reason": "first model", "partition": P1}
    call("initial training request", "POST", T + "/training-requests", "TrainingRequestStatus", lambda: plat.request_training(a, "A", ["b1", "b2"], "initial", "first model", P1), body, 202, P)
    call("training status", "GET", T + "/training-requests/{request_id}", "TrainingRequestStatus", lambda: plat.training_status(a, "A", "tr-001"), None, 200, dict(P, request_id="tr-001"))
    call("model version lookup", "GET", T + "/models/{model_version}", "ModelVersion", lambda: plat.model_version(a, "A", "v1"), None, 200, dict(P, model_version="v1"))
    call("provenance verification", "GET", T + "/models/{model_version}/provenance", "ProvenanceVerification", lambda: plat.verify_provenance(a, "A", "v1"), None, 200, dict(P, model_version="v1"))
    rv = {"decision": "APPROVE", "note": "SIMULATED review"}
    call("candidate review (simulated approval)", "POST", T + "/models/{model_version}/review", "ReviewResult", lambda: plat.review(a, "A", "v1", "APPROVE", "SIMULATED review"), rv, 200, dict(P, model_version="v1"))
    call("model availability after activation", "GET", T + "/model", "ModelAvailability", lambda: plat.model_availability(a, "A"), None, 200, P)
    call("prediction", "POST", T + "/predictions", "PredictionResult", lambda: plat.predict(a, "A", [{sim.ACT: 12, sim.SUB: 0}, {sim.ACT: None, sim.SUB: None}]),
         {"records": [{sim.ACT: 12, sim.SUB: 0}, {sim.ACT: None, sim.SUB: None}]}, 200, P)
    for b, period in (("b3", 3), ("b4", 4)):
        rows = sim.to_source("A", sim.gen("A", 600, period, 5, sim.A_SHIFTED))
        call("submit institutional data %s" % b, "POST", T + "/datasets", "DatasetAccepted", lambda: plat.ingest_source(a, "A", b, "inst-a-sis", 1, rows),
             {"dataset_id": b, "source_schema": {"schema_id": "inst-a-sis", "schema_version": 1}, "rows": rows}, 202, P)
    body = {"dataset_ids": ["b3", "b4"], "kind": "retraining", "reason": "new mature labels", "partition": P2}
    call("retraining request", "POST", T + "/training-requests", "TrainingRequestStatus", lambda: plat.request_training(a, "A", ["b3", "b4"], "retraining", "new mature labels", P2), body, 202, P)
    call("candidate review v2", "POST", T + "/models/{model_version}/review", "ReviewResult", lambda: plat.review(a, "A", "v2", "APPROVE", "SIMULATED review"), rv, 200, dict(P, model_version="v2"))
    late = sim.to_source("A", sim.gen("A", 400, 3, 6, sim.A_SHIFTED, start=1000))
    call("submit late records b5", "POST", T + "/datasets", "DatasetAccepted", lambda: plat.ingest_source(a, "A", "b5", "inst-a-sis", 1, late),
         {"dataset_id": "b5", "source_schema": {"schema_id": "inst-a-sis", "schema_version": 1}, "rows": late}, 202, P)
    body = {"dataset_ids": ["b3", "b4", "b5"], "kind": "retraining", "reason": "tuning attempt", "partition": P2}
    call("retraining on a consumed evaluation window is refused", "POST", T + "/training-requests", "TrainingRequestStatus",
         lambda: plat.request_training(a, "A", ["b3", "b4", "b5"], "retraining", "tuning attempt", P2), body, 202, P)
    part = {"dev_cutoff": 490, "eval_from": 500, "eval_to": 590}
    call("retraining deferred: too little fresh evaluation data", "POST", T + "/training-requests", "TrainingRequestStatus",
         lambda: plat.request_training(a, "A", ["b3", "b4", "b5"], "retraining", "fresh window empty", part), {"dataset_ids": ["b3", "b4", "b5"], "kind": "retraining", "reason": "fresh window empty", "partition": part}, 202, P)
    call("rollback (simulated)", "POST", T + "/models/{model_version}/review", "ReviewResult", lambda: plat.review(pa, "A", "v2", "ROLLBACK", "SIMULATED rollback"),
         {"decision": "ROLLBACK", "note": "SIMULATED rollback"}, 200, dict(P, model_version="v2"))
    call("rollback again is a state conflict", "POST", T + "/models/{model_version}/review", "ReviewResult", lambda: plat.review(pa, "A", "v2", "ROLLBACK", "again"),
         {"decision": "ROLLBACK", "note": "again"}, 200, dict(P, model_version="v2"))
    rq = {"reason_code": "RIGHTS_WITHDRAWN"}
    call("dataset revocation (simulated)", "POST", T + "/datasets/{dataset_id}/revocation", "RevocationResult", lambda: plat.revoke_dataset(a, "A", "b3", "RIGHTS_WITHDRAWN"), rq, 200, dict(P, dataset_id="b3"))
    call("model availability after revoking v2's data (v1 unaffected)", "GET", T + "/model", "ModelAvailability", lambda: plat.model_availability(a, "A"), None, 200, P)
    rt = {"max_age_ticks": 250, "purge_revoked": True, "current_tick": 700, "dry_run": True}
    call("retention dry run", "POST", T + "/retention", "RetentionResult", lambda: plat.apply_retention(pa, "A", {"max_age_ticks": 250, "purge_revoked": True}, 700, dry_run=True), rt, 200, P)
    call("lifecycle events", "GET", T + "/lifecycle-events", "LifecycleEvents", lambda: plat.lifecycle_events(a, "A"), None, 200, P)
    call("tenant mismatch is denied (A authenticated, B requested)", "GET", T + "/model", "ModelAvailability", lambda: plat.model_availability(a, "B"), None, 200, {"tenant_id": "B"})
    return {"label": sim.LABEL, "note": "Every response below was produced by the synthetic QALE prototype; approvals are SIMULATED; no endpoint is deployed.", "calls": calls}


if __name__ == "__main__":
    work = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
    out = build(work)
    (HERE / "examples" / "walkthrough.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print("calls:", len(out["calls"]))
