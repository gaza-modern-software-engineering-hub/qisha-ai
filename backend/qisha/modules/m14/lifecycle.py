"""S2-COMPLETE-BL-028 synthetic rights/retention lifecycle.

Allowed synthetic steps only: retention schedules are listed with
period null (not approved, no automatic deletion), schedule proposals
are recorded never effective, deletion jobs are read-only status, and
rights entries require independent Expert approval. No period is
invented, no schedule is approved in-app, and no deletion triggers.
"""
import copy
import hashlib
import json
import re
import threading
import uuid

CATEGORIES = (
    "source_record", "staging_uncommitted", "rejection_receipts",
    "import_diagnostics", "idempotency_keys", "correction", "results",
    "feedback_text", "audit", "grants", "sessions",
    "redaction_review_evidence", "recovery_proof_evidence")
_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")


def _safe(v):
    return isinstance(v, str) and bool(_SAFE.match(v)) \
        and not _SHA.match(v) \
        and v.lower().count("urn:uuid:") <= 1


def _identity(value):
    text = str(value).strip()
    if text.lower().startswith("urn:uuid:"):
        text = text[9:]
    try:
        return str(uuid.UUID(text))
    except Exception:
        return str(value).strip()


class LifecycleError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


class LifecycleService:
    def __init__(self, *, permit=None, record_event=None, jobs=()):
        self.permit, self.record_event = permit, record_event
        self._proposals, self._rights, self._idem = {}, {}, {}
        self._jobs = [dict(j) for j in jobs]
        self._lock = threading.RLock()

    def _principal(self, p):
        if not isinstance(p, dict) or not _safe(p.get("user_id")) \
                or not _safe(p.get("tenant_id")) \
                or p.get("role") not in {
                    "OrgAdmin", "MEOfficer", "ExpertApprover",
                    "TrainingManager", "Trainer", "Trainee"}:
            raise LifecycleError(401, "unauthenticated")
        return copy.deepcopy(p)

    def _permit(self, p, action, scope=None):
        if self.permit is None:
            raise LifecycleError(403, "forbidden")
        try:
            ok = self.permit(copy.deepcopy(p), {
                "resource": "retention", "action": action,
                "scope": {"tenant_id": p["tenant_id"],
                          **(scope or {})}})
        except Exception:
            ok = False
        if ok is not True:
            raise LifecycleError(403, "forbidden")

    def _audit(self, event):
        if self.record_event is None:
            raise LifecycleError(503, "unavailable")
        try:
            self.record_event(event)
        except Exception:
            raise LifecycleError(503, "unavailable") from None

    def list_schedules(self, principal):
        p = self._principal(principal)
        if p["role"] not in {"OrgAdmin", "MEOfficer", "ExpertApprover"}:
            raise LifecycleError(403, "forbidden")
        self._permit(p, "READ")
        items = [{"category": c, "period": None,
                  "state": "not_approved",
                  "automatic_deletion": False} for c in CATEGORIES]
        with self._lock:
            proposals = list(self._proposals.values())
        for prop in proposals:
            if prop["tenant_id"] == p["tenant_id"]:
                items.append({k: prop.get(k) for k in (
                    "category", "period", "state", "version",
                    "automatic_deletion", "justification_ref")})
        return {"items": items}

    def _propose_schedule_impl(self, principal, payload, idempotency_key):
        p = self._principal(principal)
        if p["role"] != "OrgAdmin":
            raise LifecycleError(403, "forbidden")
        if not isinstance(payload, dict) or set(payload) != {
                "category", "period", "justification_ref"} \
                or payload.get("category") not in CATEGORIES \
                or not (payload.get("period") is None or (
                    isinstance(payload.get("period"), str) and
                    payload["period"] not in {"P", "PT"} and
                    re.fullmatch(
                        r"P(?:[1-9]\d{0,3}W|"
                        r"(?:[1-9]\d{0,3}Y)?(?:[1-9]\d{0,3}M)?"
                        r"(?:[1-9]\d{0,4}D)?"
                        r"(?:T(?:[1-9]\d{0,3}H(?:[1-9]\d{0,4}M)?"
                        r"(?:[1-9]\d{0,5}S)?|[1-9]\d{0,4}M"
                        r"(?:[1-9]\d{0,5}S)?|[1-9]\d{0,5}S))?)",
                        payload["period"]))) \
                or not _safe(payload.get("justification_ref")) \
                or not _safe(idempotency_key):
            # Periods are unapproved (OD-11/OD-22): a proposal may not
            # invent or activate one in this release.
            raise LifecycleError(422, "validation_failed")
        self._permit(p, "CREATE", {"category": payload["category"], "period": payload["period"],
             "justification_ref": payload["justification_ref"]})
        fp = hashlib.sha256(json.dumps(
            payload, sort_keys=True).encode()).hexdigest()
        slot = (p["tenant_id"], p["user_id"], idempotency_key)
        if slot in self._idem:
            old_fp, record = self._idem[slot]
            if old_fp != fp:
                raise LifecycleError(409, "conflict")
            return copy.deepcopy(record)
        if (p["tenant_id"], payload["category"],
                idempotency_key) in self._proposals:
            raise LifecycleError(409, "conflict")
        version = 1 + sum(
            1 for prop in self._proposals.values()
            if prop["tenant_id"] == p["tenant_id"]
            and prop["category"] == payload["category"])
        record = {"tenant_id": p["tenant_id"],
                  "category": payload["category"], "period": payload["period"],
                  "state": "proposed", "version": version,
                  "automatic_deletion": False,
                  "justification_ref": payload["justification_ref"],
                  "proposed_by": p["user_id"]}
        self._audit({"event_type": "retention.proposed",
                     "tenant_id": p["tenant_id"],
                     "actor_id": p["user_id"],
                     "resource_ref": payload["category"],
                     "version": version})
        key = (p["tenant_id"], payload["category"], idempotency_key)
        if key in self._proposals:
            raise LifecycleError(409, "conflict")
        self._proposals[key] = record
        self._idem[slot] = (fp, record)
        return copy.deepcopy(record)

    def list_deletion_jobs(self, principal):
        p = self._principal(principal)
        if p["role"] != "OrgAdmin":
            raise LifecycleError(403, "forbidden")
        self._permit(p, "READ")
        return {"items": [
            {k: j.get(k) for k in ("job_id", "category", "state")}
            for j in self._jobs
            if j.get("tenant_id") == p["tenant_id"]
            and _safe(j.get("job_id"))
            and j.get("category") in CATEGORIES
            and j.get("state") in {
                "pending", "running", "completed", "failed",
                "blocked_no_authorization"}]}

    def _draft_rights_impl(self, principal, payload):
        p = self._principal(principal)
        if p["role"] != "MEOfficer":
            raise LifecycleError(403, "forbidden")
        if not isinstance(payload, dict) or set(payload) != {
                "source_ref", "purpose_ref", "data_level"} \
                or not _safe(payload.get("source_ref")) \
                or not _safe(payload.get("purpose_ref")) \
                or payload.get("data_level") not in {"L1", "L2"}:
            raise LifecycleError(422, "validation_failed")
        self._permit(p, "CREATE", {
            "source_ref": payload["source_ref"],
            "purpose_ref": payload["purpose_ref"],
            "data_level": payload["data_level"]})
        entry_id = "rights-" + hashlib.sha256(json.dumps(
            [p["tenant_id"], payload], sort_keys=True).encode()
        ).hexdigest()[:24]
        record = {"id": entry_id, "tenant_id": p["tenant_id"],
                  **payload, "state": "draft",
                  "drafted_by": p["user_id"], "approved_by": None}
        if entry_id in self._rights:
            raise LifecycleError(409, "conflict")
        self._audit({"event_type": "rights.drafted",
                     "tenant_id": p["tenant_id"],
                     "actor_id": p["user_id"], "resource_ref": entry_id})
        self._rights[entry_id] = record
        return copy.deepcopy(record)

    def _approve_rights_impl(self, principal, entry_id):
        p = self._principal(principal)
        record = self._rights.get(entry_id) \
            if isinstance(entry_id, str) else None
        if record is None or record["tenant_id"] != p["tenant_id"]:
            raise LifecycleError(404, "not_found")
        if p["role"] != "ExpertApprover" \
                or p.get("step_up") is not True \
                or _identity(p["user_id"]) == _identity(
                    record["drafted_by"]):
            raise LifecycleError(403, "forbidden")
        if record["state"] != "draft":
            raise LifecycleError(409, "conflict")
        self._permit(p, "APPROVE", {
            "entry_id": entry_id, "source_ref": record["source_ref"],
            "purpose_ref": record["purpose_ref"],
            "drafted_by": record["drafted_by"],
            "data_level": record["data_level"]})
        self._audit({"event_type": "rights.approved",
                     "tenant_id": p["tenant_id"],
                     "actor_id": p["user_id"], "resource_ref": entry_id})
        record["state"] = "approved"
        record["approved_by"] = p["user_id"]
        return copy.deepcopy(record)


def _locked(name):
    impl = getattr(LifecycleService, f"_{name}_impl")
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return impl(self, *args, **kwargs)
    return wrapper


for _name in ("propose_schedule", "draft_rights", "approve_rights"):
    setattr(LifecycleService, _name, _locked(_name))
