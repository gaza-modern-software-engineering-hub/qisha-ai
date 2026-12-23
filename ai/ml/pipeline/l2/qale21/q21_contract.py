"""v1.21 Full-Stack contract for the QALE layer: the operation table (PROPOSED, nothing is deployed), an OpenAPI 3.0 document built from it, and a replayable synthetic
walkthrough that calls the real prototype and records every request and response. Standard library only. The Full-Stack repository is not touched."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import q21_base as bs  # noqa: E402
import q21_platform as pl  # noqa: E402
import q21_sim as sim  # noqa: E402

CONTRACT_VERSION = "1.21.0-PROPOSED"
BASE = "/v121/tenants/{tenant_id}"
ROLE_REQ, ROLE_REV, ROLE_ANY = "institution_requester", "institution_reviewer", "any authenticated role of the tenant"

# name, method, path suffix, role, platform method, request body fields (never tenant, principal or role: those come from the credential), response summary
OPERATIONS = [
    ("configureInstitution", "PUT", "/config", ROLE_REQ, "configure_institution", ["domains", "objectives", "prediction_offset_days"], "the stored configuration (domains, objectives, offset)"),
    ("getInstitutionConfig", "GET", "/config", ROLE_ANY, "config", [], "the stored configuration"),
    ("ingestRecord", "POST", "/records", ROLE_REQ, "ingest", ["entity", "record"], "INGESTED | DUPLICATE_IGNORED | CONFLICT_QUARANTINED | INVALID_QUARANTINED (a record naming another tenant is denied)"),
    ("ingestOutcome", "POST", "/outcomes", ROLE_REQ, "ingest", ["entity=outcome_event", "record"], "as ingestRecord; outcomes carry outcome_version and maturity, corrections arrive as new versions"),
    ("quarantineSummary", "GET", "/quarantine", ROLE_ANY, "quarantine_summary", [], "counts per entity and reason; never values"),
    ("getFeatureCompatibility", "GET", "/feature-compatibility", ROLE_ANY, "feature_compatibility", ["as_of?"], "per feature: AVAILABLE/UNAVAILABLE with reasons and semantic signature"),
    ("buildDataset", "POST", "/objectives/{objective}/datasets", ROLE_REQ, "build_dataset", ["offset_days?", "label_known_at?"], "dataset manifest (idempotent: UNCHANGED when the fingerprint is the same)"),
    ("listDatasets", "GET", "/objectives/{objective}/datasets", ROLE_ANY, "datasets", [], "dataset manifests, versions, fingerprints"),
    ("getDatasetReadiness", "GET", "/datasets/{dataset_id}/readiness", ROLE_ANY, "dataset_readiness", [], "supports_training with explicit reasons"),
    ("getObjectiveReadiness", "GET", "/objectives/{objective}/readiness", ROLE_ANY, "readiness", [], "one of the eight readiness states plus reasons; no invented predictions"),
    ("getModelAvailability", "GET", "/objectives/{objective}/model-availability", ROLE_ANY, "model_availability", [], "whether a verified active model may serve"),
    ("getRetrainingEligibility", "GET", "/objectives/{objective}/retraining-eligibility", ROLE_ANY, "retraining_eligibility", ["dataset_id"], "eligible, triggers, reasons and nine checks"),
    ("requestTraining", "POST", "/objectives/{objective}/training-requests", ROLE_REQ, "request_training", ["dataset_ids", "strategy", "partition", "reason", "kind", "baseline_ids?"],
     "candidate and evaluation decision; never activates; the same request replays idempotently"),
    ("getTrainingStatus", "GET", "/training-requests/{request_id}", ROLE_ANY, "training_status", [], "status, failure reason, fingerprints"),
    ("compareCandidate", "GET", "/models/{version}/comparison", ROLE_ANY, "candidate_comparison", [], "criteria, metrics, paired differences against the active model on the same cohort"),
    ("getModelVersion", "GET", "/models/{version}", ROLE_ANY, "model_version", [], "the version record with serving_blockers (empty only for a verified model)"),
    ("listModelVersions", "GET", "/objectives/{objective}/models", ROLE_ANY, "versions", [], "versions, states, the single active version"),
    ("reviewModel", "POST", "/models/{version}/review", ROLE_REV, "review", ["decision=APPROVE|REJECT|ACTIVATE|RETIRE|ROLLBACK|REVOKE", "note"],
     "new state; APPROVE and ACTIVATE need a reviewer other than the requester; every approval in this prototype is SIMULATED"),
    ("revokeData", "POST", "/revocations", ROLE_REV, "revoke", ["scope=learners|sources|datasets", "ids", "reason"], "revoked ids and the model versions revoked by lineage"),
    ("getMonitoring", "GET", "/objectives/{objective}/monitoring", ROLE_ANY, "monitor", ["now?"], "distribution findings and performance findings reported separately, plus a recommendation that never acts"),
    ("predict", "POST", "/objectives/{objective}/predictions", ROLE_REQ, "predict", ["learner_id", "course_id", "as_of"],
     "deterministic measurements always; a score and a non-causal explanation only from a verified eligible model, otherwise score null with the readiness state"),
    ("getLifecycleEvents", "GET", "/lifecycle-events", ROLE_ANY, "lifecycle_events", [], "the hash-chained lifecycle log"),
]
NOT_EXPOSED = ["register_tenant", "issue_context", "set_clock", "set_rights", "register_equivalence", "register_public_baseline"]  # operator actions: a tenant credential cannot perform them


def openapi():
    paths = {}
    for name, method, suffix, role, _, fields, resp in OPERATIONS:
        params = [{"name": "tenant_id", "in": "path", "required": True, "schema": {"type": "string"}}]
        for seg in ("objective", "dataset_id", "request_id", "version"):
            if "{%s}" % seg in suffix:
                params.append({"name": seg, "in": "path", "required": True, "schema": {"type": "string"}})
        op = {"operationId": name, "summary": resp, "x-required-role": role, "parameters": params,
              "responses": {"200": {"description": resp}, "403": {"description": "denied: context not authentic, tenant differs from the credential, or role not permitted (audited)"},
                            "409": {"description": "refused: a gate, a policy or a lifecycle rule blocked the operation (the reason is in the body)"}}}
        if method in ("POST", "PUT"):
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {f.split("=")[0].rstrip("?"): {} for f in fields}, "additionalProperties": False,
                                                                                     "description": "fields: " + ", ".join(fields) + ". Tenant, principal and roles are NEVER in a body."}}}}
        paths.setdefault(BASE + suffix, {})[method.lower()] = op
    return {"openapi": "3.0.3", "info": {"title": "QISHA ML service - QALE v1.21 institutional adaptive-learning contract (additive)", "version": CONTRACT_VERSION,
                                         "description": "PROPOSED contract only. Nothing is deployed and the Full-Stack repository is untouched. Additive to ml-api.openapi.json (v1.14.0-PROPOSED); the v1.14 paths are unchanged. "
                                                        "Tenant, principal and roles come only from the authenticated credential. A path tenant that differs from it is denied and audited. No cross-tenant learning. "
                                                        "No automatic training or activation. Operator actions are not exposed: " + ", ".join(NOT_EXPOSED) + ". All examples are SIMULATED synthetic data."},
            "paths": paths}


def _short(x, depth=0):
    """Keep recorded responses readable: long lists are cut and counted (the cut is stated)."""
    if isinstance(x, dict):
        return {k: _short(v, depth + 1) for k, v in x.items()}
    if isinstance(x, list) and len(x) > 6:
        return [_short(v, depth + 1) for v in x[:3]] + ["... %d more items omitted from this example" % (len(x) - 3)]
    if isinstance(x, list):
        return [_short(v, depth + 1) for v in x]
    return x


def walkthrough(root, tenant="T-DEMO", seed=3, sizes=(40, 40, 90)):
    """Runs a small synthetic institution through the contract and records each call as {operation, request, response}. Returns the list."""
    policy = dict(sim.POLICY, min_labelled=40, min_positives=8, min_negatives=8, min_new_mature_labels=30, min_eval_labelled=30, min_eval_positives=6, min_eval_negatives=6,
                  bootstrap_resamples=40, drift_null_repeats=20, min_distinct_periods=1)
    P = pl.Platform(os.path.join(root, "walk"), policy, nonce="WALK")
    P.register_tenant(tenant)
    P.set_rights(tenant, "SYNTHETIC_ONLY")
    req = P.issue_context(tenant, "demo-requester", ["institution_requester"])
    rev = P.issue_context(tenant, "demo-reviewer", ["institution_reviewer"])
    ops = {o[0]: o for o in OPERATIONS}
    out = []

    def call(name, ctx, body, **path):
        o = ops[name]
        fn = getattr(P, o[4])
        args = dict(body)
        try:
            if name in ("getObjectiveReadiness", "getModelAvailability", "listModelVersions", "getMonitoring"):
                resp = fn(ctx, path["objective"], **args)
            elif name in ("buildDataset", "listDatasets"):
                resp = fn(ctx, path["objective"], **args)
            elif name == "getRetrainingEligibility":
                resp = fn(ctx, path["objective"], args["dataset_id"])
            elif name == "requestTraining":
                resp = fn(ctx, path["objective"], args["dataset_ids"], args["strategy"], args["partition"], args["reason"], args.get("kind", "initial"), args.get("baseline_ids", ()))
            elif name == "predict":
                resp = fn(ctx, path["objective"], args["learner_id"], args["course_id"], args["as_of"])
            elif name == "reviewModel":
                resp = fn(ctx, path["version"], args["decision"], args.get("note", ""))
            elif name == "revokeData":
                resp = fn(ctx, args["scope"], args["ids"], args["reason"])
            elif name in ("getDatasetReadiness",):
                resp = fn(ctx, path["dataset_id"])
            elif name in ("getTrainingStatus",):
                resp = fn(ctx, path["request_id"])
            elif name in ("compareCandidate", "getModelVersion"):
                resp = fn(ctx, path["version"])
            elif name == "configureInstitution":
                resp = fn(ctx, args["domains"], args["objectives"], args["prediction_offset_days"])
            elif name == "ingestRecord" or name == "ingestOutcome":
                resp = fn(ctx, args["entity"], args["record"])
            elif name == "getFeatureCompatibility":
                resp = fn(ctx, **args)
            else:
                resp = fn(ctx, **args)
            status = 200
        except (bs.Denied, bs.Refused) as err:
            resp, status = {"error": type(err).__name__, "reason": str(err)}, (403 if isinstance(err, bs.Denied) else 409)
        out.append({"operation": name, "method": o[1], "path": (BASE + o[2]).format(tenant_id=tenant, objective=path.get("objective", "{objective}"), dataset_id=path.get("dataset_id", "{dataset_id}"),
                                                                                    request_id=path.get("request_id", "{request_id}"), version=path.get("version", "{version}")),
                    "as_role": "reviewer" if ctx is rev else "requester", "request": body, "status": status, "response": _short(resp)})
        return resp

    WD = "WITHDRAWAL_RISK"
    call("configureInstitution", req, {"domains": ["ONLINE"], "objectives": [WD], "prediction_offset_days": 14.0})
    call("getObjectiveReadiness", req, {}, objective=WD)
    recs0 = sim.institution_records(tenant, ["ONLINE"])
    for e, r in recs0:
        P.ingest(req, e, r)
    sp = sim.spec(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25)
    ids = {}
    for p, n in zip((1, 2, 3), sizes):
        recs, ids[p] = sim.cohort_records(tenant, p, n, seed, sp)
        P.ingest_many(req, recs)
    # one example of each ingestion outcome (the first record again; an invalid one; a record naming another tenant)
    ent, rec = recs[0]
    call("ingestRecord", req, {"entity": ent, "record": rec})
    call("ingestRecord", req, {"entity": ent, "record": dict(rec, tenant_id="T-OTHER")})
    P.set_clock(395)
    call("getFeatureCompatibility", req, {})
    call("quarantineSummary", req, {})
    ds = call("buildDataset", req, {}, objective=WD)
    dsid = ds["manifest"]["dataset_id"]
    call("getDatasetReadiness", req, {}, dataset_id=dsid)
    call("getObjectiveReadiness", req, {}, objective=WD)
    r1 = call("requestTraining", req, {"dataset_ids": [dsid], "strategy": "B_INSTITUTION_ONLY", "partition": {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}, "reason": "first model", "kind": "initial"},
              objective=WD)
    v1 = r1.get("version")
    call("getTrainingStatus", req, {}, request_id=r1["request_id"])
    call("compareCandidate", req, {}, version=v1)
    call("reviewModel", req, {"decision": "APPROVE", "note": "a requester may not review"}, version=v1)
    call("reviewModel", rev, {"decision": "APPROVE", "note": "SIMULATED approval"}, version=v1)
    call("reviewModel", rev, {"decision": "ACTIVATE", "note": "SIMULATED activation"}, version=v1)
    call("getModelVersion", rev, {}, version=v1)
    call("listModelVersions", rev, {}, objective=WD)
    call("getModelAvailability", req, {}, objective=WD)
    lid = ids[3][0]
    call("predict", req, {"learner_id": lid, "course_id": "C-%s-3" % tenant, "as_of": 320.0}, objective=WD)
    call("getRetrainingEligibility", req, {"dataset_id": dsid}, objective=WD)
    call("getMonitoring", req, {}, objective=WD)
    call("revokeData", rev, {"scope": "learners", "ids": ids[1][:2], "reason": "CONSENT_WITHDRAWN"})
    call("getModelAvailability", req, {}, objective=WD)
    call("predict", req, {"learner_id": lid, "course_id": "C-%s-3" % tenant, "as_of": 320.0}, objective=WD)
    call("getLifecycleEvents", rev, {})
    return out
