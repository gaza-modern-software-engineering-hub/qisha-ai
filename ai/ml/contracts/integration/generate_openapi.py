"""Generates ml-api.openapi.json (PROPOSED v1.11 contract for the Full-Stack integration; nothing is deployed). Run: python -I -B generate_openapi.py"""
import json
from pathlib import Path

STATES = ["MODEL_UNAVAILABLE", "DATA_RECEIVED", "VALIDATING", "VALIDATION_FAILED", "READY_FOR_TRAINING", "CANDIDATE_TRAINED", "PENDING_REVIEW", "ACTIVE", "REJECTED",
          "RETIRED", "ROLLED_BACK", "REVOKED_DATA", "REVOKED"]
S = {"type": "string"}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
VERSION = {"type": "string", "pattern": "^v[0-9]+$"}


def obj(props, required=None, **kw):
    return dict({"type": "object", "properties": props, "required": list(required if required is not None else props), "additionalProperties": False}, **kw)


def ref(n):
    return {"$ref": "#/components/schemas/" + n}


INT = {"type": "integer"}
FEATURES_OBJ = {"type": "object"}
SCHEMAS = {
    "LifecycleState": {"type": "string", "enum": STATES},
    "Error": obj({"code": S, "message": S}),
    "DatasetSubmission": obj({"dataset_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"}, "source_schema": obj({"schema_id": S, "schema_version": INT}), "rows": {"type": "array", "items": {"type": "object"}}}),
    "SourceMappingRequest": obj({"mapping": {"type": "object"}}),
    "SourceMappingResult": obj({"schema": S, "mapping_sha256": HASH, "mapped": {"type": "array", "items": S},
                                "unmapped": {"type": "array", "items": obj({"source_field": S, "canonical": S, "reason": {"type": "string", "enum": ["incompatible_definition", "incompatible_unit"]}})}}),
    "DatasetAccepted": obj({"dataset_id": S, "state": ref("LifecycleState"), "accepted": INT, "rejected": {"type": "object"}, "received": INT, "duplicate_identical": INT,
                            "dataset_manifest_sha256": HASH, "unmapped_features": {"type": "array", "items": {"type": "object"}}},
                           required=["dataset_id", "state", "accepted", "rejected", "received", "duplicate_identical", "dataset_manifest_sha256"]),
    "DatasetReadiness": obj({"dataset_id": S, "ready": {"type": "boolean"}, "scope": {"type": "string", "enum": ["BATCH", "TENANT"]}, "records": INT, "dataset_manifest_sha256": HASH,
                             "checks": {"type": "array", "items": obj({"check": S, "status": {"type": "string", "enum": ["PASS", "FAIL", "NOT_ASSESSED"]}})}, "blocking_reasons": {"type": "array", "items": S}}),
    "ModelAvailability": obj({"state": ref("LifecycleState"), "model_version": {"type": "string", "nullable": True, "pattern": "^v[0-9]+$"}, "reason": {"type": "string", "nullable": True}}),
    "TrainingRequest": obj({"dataset_ids": {"type": "array", "items": S}, "kind": {"type": "string", "enum": ["initial", "retraining"]}, "reason": S,
                            "partition": obj({"dev_cutoff": INT, "eval_from": INT, "eval_to": INT})}),
    "TrainingRequestStatus": obj({"request_id": S, "kind": {"type": "string", "enum": ["initial", "retraining"]},
                                  "status": {"type": "string", "enum": ["REFUSED_NOT_ELIGIBLE", "REFUSED_EVALUATION_REUSE", "DEFERRED_INSUFFICIENT_EVALUATION_DATA", "QUEUED", "CANDIDATE_TRAINED", "PENDING_REVIEW", "COMPLETED", "REJECTED", "REVOKED_DATA"]},
                                  "eligibility": obj({"eligible": {"type": "boolean"}, "reasons": {"type": "array", "items": S}}), "candidate_version": {"type": "string", "nullable": True},
                                  "candidate_state": {"type": "string", "nullable": True, "description": "Registry state of the candidate; the request status follows it (v1.12 A-05)."}},
                                  required=["request_id", "kind", "status", "eligibility", "candidate_version"]),
    "ModelVersion": obj({"model_version": VERSION, "state": ref("LifecycleState"), "dataset_id": S, "previous_version": {"type": "string", "nullable": True}, "provenance_sha256": HASH,
                         "train_manifest_sha256": HASH, "eval_manifest_sha256": HASH, "training_config_sha256": HASH, "lineage_batches": {"type": "array", "items": S},
                         "evaluation": obj({"metric": S, "value": {"type": "number"}, "baseline_value": {"type": "number"}, "scope": S}),
                         "comparison_to_active": obj({"compared_version": VERSION, "metric": S, "value": {"type": "number"}, "interval": {"type": "array", "items": {"type": "number"}, "nullable": True}, "method": S})},
                        required=["model_version", "state", "dataset_id", "previous_version", "provenance_sha256", "train_manifest_sha256", "eval_manifest_sha256", "training_config_sha256", "lineage_batches", "evaluation"]),
    "ProvenanceVerification": obj({"model_version": VERSION, "verified": {"type": "boolean"}, "findings": {"type": "array", "items": S}, "eligible_for_use": {"type": "boolean"}}),
    "PredictionRequest": obj({"records": {"type": "array", "items": {"type": "object"}}}),
    "PredictionResult": obj({"available": {"type": "boolean"}, "state": ref("LifecycleState"), "model_version": {"type": "string", "nullable": True}, "reason": {"type": "string", "nullable": True},
                             "predictions": {"type": "array", "items": obj({"record_index": INT, "score": {"type": "number", "nullable": True}, "status": {"type": "string", "enum": ["SCORED", "UNKNOWN_INPUT"]}})}},
                            required=["available", "state", "model_version", "predictions"]),
    "ReviewEvent": obj({"decision": {"type": "string", "enum": ["APPROVE", "REJECT", "ROLLBACK"]}, "note": S}),
    "ReviewResult": obj({"model_version": VERSION, "state": ref("LifecycleState"), "event_seq": INT, "simulated": {"type": "boolean"}}),
    "RevocationRequest": obj({"reason_code": {"type": "string", "enum": ["RIGHTS_WITHDRAWN", "CONSENT_WITHDRAWN", "DATA_QUALITY_RECALL"]}}),
    "RevocationResult": obj({"dataset_id": S, "state": ref("LifecycleState"), "affected_models": {"type": "array", "items": obj({"model_version": VERSION, "state": ref("LifecycleState")})}, "simulated": {"type": "boolean"}}),
    "RetentionRequest": obj({"max_age_ticks": INT, "purge_revoked": {"type": "boolean"}, "current_tick": INT, "dry_run": {"type": "boolean"}}),
    "RetentionResult": obj({"dry_run": {"type": "boolean"}, "would_purge": {"type": "object"}, "purged": {"type": "object"}, "simulated": {"type": "boolean"}}, required=["dry_run", "simulated"]),
    "LifecycleEvents": obj({"events": {"type": "array", "items": obj({"seq": INT, "type": {"type": "string", "enum": [
        "DATASET_RECEIVED", "DATASET_VALIDATED", "TRAINING_REQUESTED", "CANDIDATE_FROZEN", "CANDIDATE_TRAINED", "EVALUATION_RECORDED", "EVALUATION_REUSE_REFUSED", "PROMOTION_DEFERRED",
        "REVIEW_APPROVED", "REVIEW_REJECTED", "ACTIVATED", "ROLLED_BACK", "DRIFT_FLAGGED", "DATASET_REVOKED", "MODEL_REVOKED", "RETENTION_PURGE", "OUTCOMES_RECEIVED", "STRATEGY_COMPARISON_RECORDED", "EVALUATION_INTERRUPTED_CONSUMED"]},
                                                           "model_version": {"type": "string", "nullable": True}, "actor_role": S})}}),
}


def op(summary, desc, code="200", req=None, req_ex=None, resp=None, resp_ex=None, extra=None):
    o = {"summary": summary, "description": desc, "parameters": [{"name": "tenant_id", "in": "path", "required": True, "schema": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"}}] + (extra or []),
         "security": [{"bearerAuth": []}],
         "responses": {code: {"description": "OK", "content": {"application/json": {"schema": ref(resp), "example": resp_ex}}} if resp else {"description": "OK"},
                       "401": {"description": "unauthenticated"}, "403": {"description": "authenticated tenant differs from the path tenant: denied and audited (TI-08)",
                                                                           "content": {"application/json": {"schema": ref("Error"), "example": {"code": "TENANT_MISMATCH", "message": "denied"}}}},
                       "409": {"description": "not allowed in the current lifecycle state", "content": {"application/json": {"schema": ref("Error"), "example": {"code": "STATE_CONFLICT", "message": "not allowed"}}}}}}
    if req:
        o["requestBody"] = {"required": True, "content": {"application/json": {"schema": ref(req), "example": req_ex}}}
    return o


P = lambda n: {"name": n, "in": "path", "required": True, "schema": {"type": "string"}}  # noqa: E731
Q = {"F-T01-ACT-DAYS": 12, "F-T01-SUBMITTED": 0}
PART = {"dev_cutoff": 390, "eval_from": 400, "eval_to": 490}
paths = {
    "/tenants/{tenant_id}/source-mappings": {"post": op("Register a source-schema mapping", "Versioned and immutable per (schema_id, schema_version). Source fields map to canonical features only when definition and unit are compatible; "
                                                         "incompatible fields stay UNMAPPED and the canonical feature is unknown.", "200", "SourceMappingRequest", {"mapping": {"schema_id": "inst-a-sis", "schema_version": 1}}, "SourceMappingResult",
                                                         {"schema": "inst-a-sis@1", "mapping_sha256": "c" * 64, "mapped": ["F-T01-ACT-DAYS", "F-T01-SUBMITTED"], "unmapped": []})},
    "/tenants/{tenant_id}/datasets": {"post": op("Submit an institutional dataset batch", "Rows in the institution's own schema are mapped, validated and stored under one dataset id; no training starts.", "202", "DatasetSubmission",
                                                  {"dataset_id": "b1", "source_schema": {"schema_id": "inst-a-sis", "schema_version": 1},
                                                   "rows": [{"student_id": "L1-0", "term": 1, "snapshot_tick": 110, "active_days": 8, "n_submitted": 2, "withdrew": 0, "outcome_tick": 190, "outcome_final": True}]}, "DatasetAccepted",
                                                  {"dataset_id": "b1", "state": "DATA_RECEIVED", "accepted": 450, "rejected": {"label_not_mature": 3}, "received": 454, "duplicate_identical": 1, "dataset_manifest_sha256": "d" * 64})},
    "/tenants/{tenant_id}/datasets/{dataset_id}/readiness": {"get": op("Batch validation and readiness", "Computed for THIS dataset (batch) only: schema, feature/target compatibility, authorization, mature labels, class support, unknown rate.", resp="DatasetReadiness",
                                                                         resp_ex={"dataset_id": "b1", "ready": False, "scope": "BATCH", "records": 40, "dataset_manifest_sha256": "d" * 64,
                                                                                  "checks": [{"check": "schema", "status": "PASS"}, {"check": "mature_label_count", "status": "FAIL"}], "blocking_reasons": ["insufficient_mature_labels"]},
                                                                         extra=[P("dataset_id")])},
    "/tenants/{tenant_id}/datasets/{dataset_id}/revocation": {"post": op("Revoke a dataset's authorization", "SIMULATED in the prototype. The dataset becomes unavailable for training; models whose lineage includes it are identified and withdrawn.", "200",
                                                                          "RevocationRequest", {"reason_code": "RIGHTS_WITHDRAWN"}, "RevocationResult",
                                                                          {"dataset_id": "b3", "state": "REVOKED", "affected_models": [{"model_version": "v2", "state": "REVOKED_DATA"}], "simulated": True}, extra=[P("dataset_id")])},
    "/tenants/{tenant_id}/readiness": {"get": op("Tenant-level readiness", "Explicitly tenant level: every non-revoked record of the tenant. Never a substitute for a batch result.", resp="DatasetReadiness",
                                                  resp_ex={"dataset_id": "TENANT", "ready": True, "scope": "TENANT", "records": 900, "dataset_manifest_sha256": "e" * 64,
                                                           "checks": [{"check": "schema", "status": "PASS"}], "blocking_reasons": []})},
    "/tenants/{tenant_id}/retention": {"post": op("Retention enforcement", "SIMULATED. Policy values are supplied by the caller (production values are owner decisions); dry_run reports what would be purged. Purged records leave a content-hash tombstone.",
                                                   "200", "RetentionRequest", {"max_age_ticks": 250, "purge_revoked": True, "current_tick": 700, "dry_run": True}, "RetentionResult",
                                                   {"dry_run": True, "would_purge": {"revoked_batch": 600, "expired": 1000}, "simulated": True})},
    "/tenants/{tenant_id}/model": {"get": op("Model availability", "The single ACTIVE model for this tenant, or MODEL_UNAVAILABLE (cold start or revoked; deterministic measurement stays available).",
                                              resp="ModelAvailability", resp_ex={"state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "insufficient_mature_labels"})},
    "/tenants/{tenant_id}/training-requests": {"post": op("Training or retraining request", "Eligibility, temporal partition and a fresh single-use evaluation window are checked; a candidate still needs human review before activation. "
                                                           "Too little fresh evaluation data defers promotion; a consumed evaluation window is refused.", "202",
                                                           "TrainingRequest", {"dataset_ids": ["b3", "b4"], "kind": "retraining", "reason": "new mature labels", "partition": PART}, "TrainingRequestStatus",
                                                           {"request_id": "tr-002", "kind": "retraining", "status": "PENDING_REVIEW", "eligibility": {"eligible": True, "reasons": []}, "candidate_version": "v2"})},
    "/tenants/{tenant_id}/training-requests/{request_id}": {"get": op("Retraining status", "Status of one request.", resp="TrainingRequestStatus",
                                                                       resp_ex={"request_id": "tr-002", "kind": "retraining", "status": "DEFERRED_INSUFFICIENT_EVALUATION_DATA",
                                                                                "eligibility": {"eligible": False, "reasons": ["insufficient_evaluation_labels"]}, "candidate_version": None}, extra=[P("request_id")])},
    "/tenants/{tenant_id}/models/{model_version}": {"get": op("Model version lookup", "Tenant-scoped version record with manifests, lineage and evaluation against the tenant's own baseline on its independent cohort.", resp="ModelVersion",
                                                               resp_ex={"model_version": "v2", "state": "PENDING_REVIEW", "dataset_id": "dataset-version:0123456789abcdef", "previous_version": "v1", "provenance_sha256": "b" * 64,
                                                                        "train_manifest_sha256": "1" * 64, "eval_manifest_sha256": "2" * 64, "training_config_sha256": "3" * 64, "lineage_batches": ["b3", "b4"],
                                                                        "evaluation": {"metric": "average_precision", "value": 0.61, "baseline_value": 0.4, "scope": "SYNTHETIC_NOT_PRODUCTION_VALIDATED"}}, extra=[P("model_version")])},
    "/tenants/{tenant_id}/models/{model_version}/provenance": {"get": op("Verify model provenance", "Recomputes both manifests against the stored record content (or tombstone hashes).", resp="ProvenanceVerification",
                                                                          resp_ex={"model_version": "v2", "verified": True, "findings": [], "eligible_for_use": True}, extra=[P("model_version")])},
    "/tenants/{tenant_id}/models/{model_version}/review": {"post": op("Review event", "Human review decision on a candidate (approve, reject) or a rollback request. A rollback can never reactivate a model whose data was revoked.", "200", "ReviewEvent",
                                                                       {"decision": "APPROVE", "note": "metrics acceptable"}, "ReviewResult",
                                                                       {"model_version": "v2", "state": "ACTIVE", "event_seq": 12, "simulated": True}, extra=[P("model_version")])},
    "/tenants/{tenant_id}/predictions": {"post": op("Prediction availability and scores", "NOT scored when no valid model exists or the model's data was revoked; unknown inputs are never imputed as zero.", "200", "PredictionRequest",
                                                    {"records": [Q]}, "PredictionResult",
                                                    {"available": True, "state": "ACTIVE", "model_version": "v2", "predictions": [{"record_index": 0, "score": 0.42, "status": "SCORED"}]})},
    "/tenants/{tenant_id}/lifecycle-events": {"get": op("Lifecycle events", "Audit-ordered lifecycle events; no learner identifiers.", resp="LifecycleEvents",
                                                         resp_ex={"events": [{"seq": 11, "type": "CANDIDATE_TRAINED", "model_version": "v2", "actor_role": "system"},
                                                                             {"seq": 12, "type": "REVIEW_APPROVED", "model_version": "v2", "actor_role": "institution_reviewer"}]})},
}
spec = {"openapi": "3.0.3", "info": {"title": "QISHA ML service - Full-Stack integration contract", "version": "1.14.0-PROPOSED",
        "description": "PROPOSED contract only; no endpoint is deployed and the Full-Stack repository is untouched. Tenant, principal and ROLES come only from the authenticated credential (TI-08, QA-20-02): a request body never carries a role; a path tenant that differs is denied and audited; review/revoke/retention need a reviewer role, ingestion and training requests need the requester role. "
                       "Cold start = MODEL_UNAVAILABLE. No cross-tenant learning (TI-10). All examples are synthetic."},
        "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}, "schemas": SCHEMAS}, "paths": paths}
if __name__ == "__main__":
    Path(__file__).with_name("ml-api.openapi.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("written", len(paths), "paths")
