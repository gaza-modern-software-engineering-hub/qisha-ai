"""S2-BL-014 correction/appeal with separation of duties."""
import copy
import hashlib
import json
import re
from uuid import UUID

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")
_ROLES = {"Trainee", "MEOfficer", "TrainingManager", "ExpertApprover",
          "Trainer"}


class AppealError(Exception):
    def __init__(self, status, code):
        super().__init__(code); self.status = status; self.code = code


def _safe(v):
    return isinstance(v, str) and bool(_SAFE.match(v)) \
        and not _SHA.match(v)


def _encodable(v):
    if not isinstance(v, str):
        return False
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _identity(v):
    if isinstance(v, UUID):
        return str(v)
    if isinstance(v, str) and v.strip():
        try:
            return str(UUID(v.strip()))
        except ValueError:
            return v.strip()
    return None


class AppealService:
    def __init__(self, source, permit=None, record_event=None,
                 commit_accept=None):
        self.source = source
        self.permit = permit
        self.record_event = record_event
        self.commit_accept = commit_accept
        self._appeals = {}
        self._corrections = {}
        self._idem = {}

    def _principal(self, p):
        if not isinstance(p, dict) or not _safe(p.get("user_id")) \
                or not _safe(p.get("tenant_id")) \
                or not isinstance(p.get("role"), str) \
                or p.get("role") not in _ROLES:
            raise AppealError(401, "unauthenticated")
        return copy.deepcopy(p)

    def _permit(self, p, action, scope):
        if self.permit is None:
            raise AppealError(403, "forbidden")
        try:
            ok = self.permit(copy.deepcopy(p), {
                "resource": "R24", "action": action,
                "scope": copy.deepcopy(scope)})
        except Exception:
            ok = False
        if ok is not True:
            raise AppealError(403, "forbidden")

    def _audit(self, event):
        if self.record_event is None:
            raise AppealError(503, "unavailable")
        try:
            self.record_event(event)
        except Exception:
            raise AppealError(503, "unavailable") from None

    def _idem_replay(self, p, key, payload):
        if not _safe(key):
            raise AppealError(422, "validation_failed")
        fp = hashlib.sha256(json.dumps(
            payload, sort_keys=True, default=str).encode()).hexdigest()
        slot = (p["tenant_id"], p["user_id"], key)
        if slot in self._idem:
            if self._idem[slot][0] != fp:
                raise AppealError(409, "conflict")
            return copy.deepcopy(self._idem[slot][1]), slot, fp
        return None, slot, fp

    # --- Appeals (API-PP-05..10) ---
    def submit_appeal(self, principal, payload, idempotency_key):
        p = self._principal(principal)
        if p["role"] != "Trainee" or not _safe(p.get("program_id")) \
                or not _safe(p.get("trainee_in_program_id")):
            raise AppealError(403, "forbidden")
        if not isinstance(payload, dict) or set(payload) not in (
                {"evidence_item_ref", "reason_code"},
                {"evidence_item_ref", "reason_code", "note"}) \
                or not _safe(payload.get("evidence_item_ref")) \
                or not _safe(payload.get("reason_code")) \
                or ("note" in payload and (
                    not _encodable(payload["note"])
                    or len(payload["note"]) > 500)):
            raise AppealError(422, "validation_failed")
        replay, slot, fp = self._idem_replay(p, idempotency_key, payload)
        if replay:
            if replay.get("program_id") != p["program_id"] or \
                    replay.get("trainee_in_program_id") != \
                    p["trainee_in_program_id"]:
                raise AppealError(404, "not_found")
            self._permit(p, "CREATE", {"program_id": p["program_id"],
                         "trainee_in_program_id":
                         p["trainee_in_program_id"]})
            return self._appeal_view(p, replay)
        try:
            evidence = self.source.load_evidence(
                p["tenant_id"], p["program_id"],
                p["trainee_in_program_id"], payload["evidence_item_ref"])
        except Exception:
            evidence = None
        if not isinstance(evidence, dict) \
                or evidence.get("tenant_id") != p["tenant_id"] \
                or evidence.get("program_id") != p["program_id"] \
                or evidence.get("trainee_in_program_id") != \
                p["trainee_in_program_id"]:
            raise AppealError(404, "not_found")
        for field in ("original_decision_maker_id", "assessor_id"):
            if not _safe(evidence.get(field)):
                raise AppealError(422, "validation_failed")
        if not isinstance(evidence.get("competency_impact"), bool):
            raise AppealError(422, "validation_failed")
        self._permit(p, "CREATE", {"program_id": p["program_id"],
                     "trainee_in_program_id":
                     p["trainee_in_program_id"]})
        appeal_id = "ap-" + hashlib.sha256(json.dumps(
            [p["tenant_id"], p["user_id"], idempotency_key, fp]
        ).encode()).hexdigest()[:24]
        record = {
            "id": appeal_id, "tenant_id": p["tenant_id"],
            "program_id": p["program_id"],
            "trainee_in_program_id": p["trainee_in_program_id"],
            "requester_id": p["user_id"],
            "evidence_item_ref": payload["evidence_item_ref"],
            "reason_code": payload["reason_code"],
            "state": "submitted", "version": 1,
            "competency_impact": evidence.get("competency_impact") is True,
            "original_decision_maker_id":
                evidence.get("original_decision_maker_id"),
            "assessor_id": evidence.get("assessor_id"),
            "handler_role": None,
            "note": payload.get("note"),
            "assigned_to": evidence.get("assigned_to") if _safe(evidence.get("assigned_to")) else None,
            "notification": None,
            "history": [{"state": "submitted", "handler_role": None}],
        }
        for existing in self._appeals.values():
            if existing["tenant_id"] == p["tenant_id"] \
                    and existing["evidence_item_ref"] == \
                    payload["evidence_item_ref"] \
                    and existing["trainee_in_program_id"] == \
                    p["trainee_in_program_id"] \
                    and existing["state"] in {"submitted", "escalated"}:
                raise AppealError(409, "conflict")
        self._audit({"event_type": "appeal.submitted",
                     "tenant_id": p["tenant_id"],
                     "actor_id": p["user_id"], "resource_ref": appeal_id})
        self._appeals[appeal_id] = record
        self._idem[slot] = (fp, record)
        return self._appeal_view(p, record)

    def _appeal_view(self, p, record):
        view = copy.deepcopy(record)
        if p["role"] == "Trainee":
            for field in ("requester_id", "original_decision_maker_id",
                          "assessor_id", "handler_id", "assigned_to",
                          "decision_reason", "decision_reason_code",
                          "decision_reason_ref", "escalation_reason"):
                view.pop(field, None)
        return view

    def list_own_appeals(self, principal):
        p = self._principal(principal)
        if p["role"] != "Trainee":
            raise AppealError(403, "forbidden")
        return {"items": [self._appeal_view(p, r) for r in
                          self._appeals.values()
                          if r["tenant_id"] == p["tenant_id"]
                          and r["requester_id"] == p["user_id"]
                          and r["program_id"] == p.get("program_id")
                          and r["trainee_in_program_id"] ==
                          p.get("trainee_in_program_id")]}

    def list_appeals(self, principal, state=None, assigned_to=None):
        p = self._principal(principal)
        if p["role"] not in {"MEOfficer", "TrainingManager",
                             "ExpertApprover"}:
            raise AppealError(403, "forbidden")
        if assigned_to is not None and assigned_to != "me":
            raise AppealError(422, "validation_failed")
        items = []
        for r in self._appeals.values():
            if r["tenant_id"] != p["tenant_id"]:
                continue
            if state is not None and r["state"] != state:
                continue
            if assigned_to == "me" and r.get("assigned_to") != p["user_id"]:
                continue
            try:
                self._permit(p, "READ", {"program_id": r["program_id"]})
            except AppealError:
                continue
            items.append(self._appeal_view(p, r))
        return {"items": items}

    def _get_appeal(self, p, appeal_id):
        if not isinstance(appeal_id, str):
            raise AppealError(404, "not_found")
        record = self._appeals.get(appeal_id)
        if record is None or record["tenant_id"] != p["tenant_id"]:
            raise AppealError(404, "not_found")
        if p["role"] == "Trainee":
            if record["requester_id"] != p["user_id"] or \
                    record["program_id"] != p.get("program_id") or \
                    record["trainee_in_program_id"] != \
                    p.get("trainee_in_program_id"):
                raise AppealError(404, "not_found")
        elif p["role"] in {"MEOfficer", "TrainingManager",
                           "ExpertApprover"}:
            try:
                self._permit(p, "READ",
                             {"program_id": record["program_id"]})
            except AppealError:
                raise AppealError(404, "not_found") from None
        else:
            raise AppealError(404, "not_found")
        return record

    def get_appeal(self, principal, appeal_id):
        p = self._principal(principal)
        return self._appeal_view(p, self._get_appeal(p, appeal_id))

    def decide_appeal(self, principal, appeal_id, payload, if_match):
        p = self._principal(principal)
        record = self._get_appeal(p, appeal_id)
        if if_match is None:
            raise AppealError(428, "validation_failed")
        if if_match != record["version"]:
            raise AppealError(412, "conflict")
        if p["role"] not in {"MEOfficer", "ExpertApprover"} \
                or p.get("step_up") is not True:
            raise AppealError(403, "forbidden")
        if not isinstance(payload, dict) \
                or set(payload) != {"decision", "reason"} \
                or not isinstance(payload.get("decision"), str) \
                or payload.get("decision") not in {"accepted", "rejected"} \
                or not _encodable(payload.get("reason")) \
                or not payload["reason"].strip() \
                or len(payload["reason"]) > 500:
            raise AppealError(422, "validation_failed")
        if record["state"] not in {"submitted", "escalated"}:
            raise AppealError(409, "conflict")
        actor = _identity(p["user_id"])
        if actor in {_identity(record["requester_id"]),
                     _identity(record["original_decision_maker_id"]),
                     _identity(record["assessor_id"])}:
            raise AppealError(403, "forbidden")
        if record["state"] == "escalated" \
                and p["role"] != "ExpertApprover":
            raise AppealError(403, "forbidden")
        if record["competency_impact"] and p["role"] != "ExpertApprover":
            raise AppealError(409, "escalation_required")
        if not record["competency_impact"] \
                and record["state"] != "escalated" \
                and p["role"] != "MEOfficer":
            raise AppealError(403, "forbidden")
        self._permit(p, "APPROVE", {"program_id": record["program_id"]})
        updated = copy.deepcopy(record)
        updated["state"] = payload["decision"]
        updated["version"] += 1
        updated["handler_role"] = p["role"]
        updated["handler_id"] = p["user_id"]
        updated["decision_reason"] = payload["reason"]
        updated["decision_reason_code"] = "decision_recorded"
        updated["decision_reason_ref"] = hashlib.sha256(
            payload["reason"].encode()).hexdigest()[:24]
        updated["history"] = record["history"] + [
            {"state": payload["decision"], "handler_role": p["role"]}]
        # AC-036 notification is the trainee-visible in-app outcome record.
        # It is created with the decision, names the handler by role only,
        # and carries the reason only for a rejection. No external channel
        # is introduced without an approved contract.
        updated["notification"] = {
            "channel": "in_app",
            "state": "available",
            "outcome": payload["decision"],
            "handler_role": p["role"],
            "reason": payload["reason"]
            if payload["decision"] == "rejected" else None,
        }
        notification_event = {
            "notification_channel": "in_app",
            "notification_outcome": payload["decision"],
        }
        if payload["decision"] == "accepted":
            # Correction + stale + recompute + needs_re_review are one
            # atomic binder commit; original preserved by contract.
            if self.commit_accept is None:
                raise AppealError(503, "unavailable")
            try:
                self.commit_accept(copy.deepcopy(updated), {
                    "event_type": "appeal.decided",
                    "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                    "resource_ref": appeal_id,
                    **notification_event,
                    "propagation": ["correction", "stale", "recompute",
                                    "needs_re_review"]})
            except AppealError:
                raise
            except Exception:
                raise AppealError(503, "unavailable") from None
        else:
            self._audit({"event_type": "appeal.decided",
                         "tenant_id": p["tenant_id"],
                         "actor_id": p["user_id"],
                         "resource_ref": appeal_id,
                         **notification_event})
        self._appeals[appeal_id] = updated
        return self._appeal_view(p, updated)

    def escalate_appeal(self, principal, appeal_id, payload, if_match):
        p = self._principal(principal)
        record = self._get_appeal(p, appeal_id)
        if if_match is None:
            raise AppealError(428, "validation_failed")
        if if_match != record["version"]:
            raise AppealError(412, "conflict")
        if p["role"] != "MEOfficer":
            raise AppealError(403, "forbidden")
        if not isinstance(payload, dict) or set(payload) != {"reason"} \
                or not _encodable(payload.get("reason")) \
                or not payload["reason"].strip() \
                or len(payload["reason"]) > 500:
            raise AppealError(422, "validation_failed")
        if record["state"] != "submitted":
            raise AppealError(409, "conflict")
        actor = _identity(p["user_id"])
        if actor in {_identity(record["requester_id"]),
                     _identity(record["original_decision_maker_id"]),
                     _identity(record["assessor_id"])}:
            raise AppealError(403, "forbidden")
        self._permit(p, "UPDATE", {"program_id": record["program_id"]})
        updated = copy.deepcopy(record)
        updated["escalation_reason"] = payload["reason"]
        updated["state"] = "escalated"
        updated["version"] += 1
        updated["handler_role"] = p["role"]
        updated["handler_id"] = p["user_id"]
        updated["history"] = record["history"] + [
            {"state": "escalated", "handler_role": p["role"]}]
        self._audit({"event_type": "appeal.escalated",
                     "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                     "resource_ref": appeal_id})
        self._appeals[appeal_id] = updated
        return self._appeal_view(p, updated)

    # --- Corrections (API-I-14/17/18) ---
    def request_correction(self, principal, payload, idempotency_key):
        p = self._principal(principal)
        if p["role"] not in {"Trainer", "MEOfficer"}:
            raise AppealError(403, "forbidden")
        if not isinstance(payload, dict) or set(payload) != {
                "record_ref", "field", "new_value", "reason"} \
                or not _safe(payload.get("record_ref")) \
                or not _safe(payload.get("field")) \
                or not _encodable(payload.get("reason")) \
                or not payload["reason"].strip() \
                or len(payload["reason"]) > 500:
            raise AppealError(422, "validation_failed")
        replay, slot, fp = self._idem_replay(p, idempotency_key, payload)
        try:
            source_record = self.source.load_record(
                p["tenant_id"], payload["record_ref"])
        except Exception:
            source_record = None
        if not isinstance(source_record, dict) \
                or source_record.get("tenant_id") != p["tenant_id"] \
                or source_record.get("state") != "committed":
            raise AppealError(404, "not_found")
        if not _safe(source_record.get("program_id")) \
                or not _safe(source_record.get("performer_id")) \
                or not isinstance(source_record.get("competency_impact"),
                                  bool):
            raise AppealError(422, "validation_failed")
        try:
            self._permit(p, "CREATE",
                         {"program_id": source_record.get("program_id")})
        except AppealError:
            raise AppealError(404, "not_found") from None
        permitted = source_record.get("permitted_fields")
        if not isinstance(permitted, dict) \
                or payload["field"] not in permitted:
            raise AppealError(422, "validation_failed")
        declared = permitted[payload["field"]]
        value = payload["new_value"]
        import math
        ok = (declared == "number" and isinstance(value, (int, float))
              and not isinstance(value, bool)
              and math.isfinite(value)) or \
            (declared == "string" and _encodable(value)
             and len(value) <= 500) or \
            (declared == "boolean" and isinstance(value, bool))
        if not ok:
            raise AppealError(422, "validation_failed")
        self._permit(p, "CREATE",
                     {"program_id": source_record.get("program_id")})
        if replay:
            return replay
        correction_id = "cor-" + hashlib.sha256(json.dumps(
            [p["tenant_id"], p["user_id"], idempotency_key, fp]
        ).encode()).hexdigest()[:24]
        record = {
            "id": correction_id, "tenant_id": p["tenant_id"],
            "program_id": source_record.get("program_id"),
            "record_ref": payload["record_ref"],
            "field": payload["field"], "new_value": value,
            "requester_id": p["user_id"],
            "performer_id": source_record.get("performer_id"),
            "competency_impact":
                source_record.get("competency_impact") is True,
            "state": "submitted", "version": 1,
            "original_preserved": True,
            "request_reason": payload["reason"],
        }
        for existing in self._corrections.values():
            if existing["tenant_id"] == p["tenant_id"] \
                    and existing["record_ref"] == payload["record_ref"] \
                    and existing["field"] == payload["field"] \
                    and existing["state"] == "submitted":
                raise AppealError(409, "conflict")
        self._audit({"event_type": "correction.requested",
                     "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                     "resource_ref": correction_id})
        self._corrections[correction_id] = record
        self._idem[slot] = (fp, record)
        return copy.deepcopy(record)

    def _decide_correction(self, principal, correction_id, payload,
                           if_match, approve):
        p = self._principal(principal)
        if not isinstance(correction_id, str):
            raise AppealError(404, "not_found")
        record = self._corrections.get(correction_id)
        if record is None or record["tenant_id"] != p["tenant_id"]:
            raise AppealError(404, "not_found")
        try:
            self._permit(p, "APPROVE",
                         {"program_id": record["program_id"]})
        except AppealError:
            raise AppealError(404, "not_found") from None
        if if_match is None:
            raise AppealError(428, "validation_failed")
        if if_match != record["version"]:
            raise AppealError(412, "conflict")
        if p["role"] not in {"MEOfficer", "ExpertApprover"} \
                or (not approve and p["role"] != "MEOfficer") \
                or (approve and p.get("step_up") is not True):
            raise AppealError(403, "forbidden")
        if not isinstance(payload, dict) or set(payload) != {"reason"} \
                or not _encodable(payload.get("reason")) \
                or not payload["reason"].strip() \
                or len(payload["reason"]) > 500:
            raise AppealError(422, "validation_failed")
        if record["state"] != "submitted":
            raise AppealError(409, "conflict")
        actor = _identity(p["user_id"])
        if actor in {_identity(record["requester_id"]),
                     _identity(record["performer_id"])}:
            raise AppealError(403, "forbidden")
        if approve and record["competency_impact"] \
                and p["role"] != "ExpertApprover":
            raise AppealError(409, "escalation_required")
        if approve and not record["competency_impact"] \
                and p["role"] != "MEOfficer":
            raise AppealError(403, "forbidden")
        self._permit(p, "APPROVE", {"program_id": record["program_id"]})
        updated = copy.deepcopy(record)
        updated["state"] = "approved" if approve else "rejected"
        updated["version"] += 1
        updated["approver_id"] = p["user_id"]
        updated["approver_role"] = p["role"]
        updated["decision_reason"] = payload["reason"]
        updated["decision_reason_ref"] = hashlib.sha256(
            payload["reason"].encode()).hexdigest()[:24]
        if approve:
            if self.commit_accept is None:
                raise AppealError(503, "unavailable")
            try:
                self.commit_accept(copy.deepcopy(updated), {
                    "event_type": "correction.approved",
                    "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                    "resource_ref": correction_id,
                    "propagation": ["new_observation_version", "corrected",
                                    "stale", "recompute",
                                    "needs_re_review"]})
            except AppealError:
                raise
            except Exception:
                raise AppealError(503, "unavailable") from None
        else:
            self._audit({"event_type": "correction.rejected",
                         "tenant_id": p["tenant_id"],
                         "actor_id": p["user_id"],
                         "resource_ref": correction_id})
        self._corrections[correction_id] = updated
        return copy.deepcopy(updated)

    def approve_correction(self, principal, correction_id, payload,
                           if_match):
        return self._decide_correction(
            principal, correction_id, payload, if_match, True)

    def reject_correction(self, principal, correction_id, payload,
                          if_match):
        return self._decide_correction(
            principal, correction_id, payload, if_match, False)
