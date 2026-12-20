"""S2-BL-013 reviewed practical competency decisions."""
import copy
import hashlib
import json
import re
from uuid import UUID

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")


class CompetencyError(Exception):
    def __init__(self, status, code):
        super().__init__(code); self.status = status; self.code = code


def _safe(value):
    return isinstance(value, str) and bool(_SAFE.match(value)) \
        and not _SHA.match(value)


def _identity(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str) and value.strip():
        try:
            return str(UUID(value.strip()))
        except ValueError:
            return value.strip()
    return None


class CompetencyService:
    def __init__(self, source, permit=None, record_event=None):
        self.source = source
        self.permit = permit
        self.record_event = record_event
        self._decisions = {}
        self._idem = {}

    def _principal(self, principal):
        if not isinstance(principal, dict) or \
                not _safe(principal.get("user_id")) or \
                not _safe(principal.get("tenant_id")) or \
                not isinstance(principal.get("role"), str) or \
                principal.get("role") not in {
                    "ExpertApprover", "MEOfficer", "Trainee"}:
            raise CompetencyError(401, "unauthenticated")
        return copy.deepcopy(principal)

    def _permit(self, principal, action, scope):
        if self.permit is None:
            raise CompetencyError(403, "forbidden")
        try:
            ok = self.permit(copy.deepcopy(principal), {
                "resource": "R20", "action": action,
                "scope": copy.deepcopy(scope)})
        except Exception:
            ok = False
        if ok is not True:
            raise CompetencyError(403, "forbidden")

    def decide(self, principal, payload, idempotency_key):
        principal = self._principal(principal)
        if principal["role"] != "ExpertApprover" or \
                principal.get("step_up") is not True:
            raise CompetencyError(403, "forbidden")
        if not _safe(idempotency_key) or not isinstance(payload, dict) or \
                set(payload) != {
                    "trainee_in_program_id", "program_id", "skill_code",
                    "skill_version", "rubric_version_id",
                    "instrument_type", "assessor_scores",
                    "agreement_plan_ref", "cohort_trainer_id",
                    "decision", "reason"}:
            raise CompetencyError(422, "validation_failed")
        for field in ("trainee_in_program_id", "program_id", "skill_code",
                      "skill_version", "rubric_version_id",
                      "agreement_plan_ref"):
            if not _safe(payload[field]):
                raise CompetencyError(422, "validation_failed")
        if payload["instrument_type"] != "observed_performance" or \
                not isinstance(payload["decision"], str) or \
                payload["decision"] not in {"reviewed_met", "reviewed_not_met"} \
                or not isinstance(payload["reason"], str) \
                or not payload["reason"].strip() \
                or len(payload["reason"]) > 500:
            raise CompetencyError(422, "validation_failed")
        scores = payload["assessor_scores"]
        if not isinstance(scores, list) or not scores:
            raise CompetencyError(422, "validation_failed")
        assessors = set()
        for score in scores:
            if not isinstance(score, dict) or set(score) != {
                    "assessor_id", "indicator_ref", "score_ref"} or \
                    not all(_safe(score[k]) for k in score):
                raise CompetencyError(422, "validation_failed")
            assessor = _identity(score["assessor_id"])
            grain = (assessor, score["indicator_ref"])
            if grain in assessors:
                raise CompetencyError(422, "validation_failed")
            assessors.add(grain)
        reviewer = _identity(principal["user_id"])
        if reviewer in {g[0] for g in assessors} or \
                reviewer == _identity(payload["cohort_trainer_id"]):
            raise CompetencyError(403, "forbidden")
        # Approved rubric + agreement plan verified server-side.
        try:
            rubric = self.source.load_rubric(
                principal["tenant_id"], payload["rubric_version_id"])
        except Exception:
            rubric = None
        if not isinstance(rubric, dict) or \
                rubric.get("status") != "approved" or \
                rubric.get("tenant_id") != principal["tenant_id"] or \
                rubric.get("program_id") != payload["program_id"] or \
                rubric.get("skill_code") != payload["skill_code"] or \
                rubric.get("skill_version") != payload["skill_version"] or \
                rubric.get("agreement_plan_ref") != \
                payload["agreement_plan_ref"]:
            raise CompetencyError(422, "validation_failed")
        try:
            context = self.source.load_context(
                principal["tenant_id"], payload["program_id"],
                payload["trainee_in_program_id"], payload["skill_code"])
        except Exception:
            context = None
        if not isinstance(context, dict) or \
                not _identity(context.get("cohort_trainer_id")) or \
                not _safe(payload["cohort_trainer_id"]) or \
                _identity(context.get("cohort_trainer_id")) != \
                _identity(payload["cohort_trainer_id"]) or \
                context.get("rubric_version_id") != \
                payload["rubric_version_id"] or \
                context.get("assessor_scores") != scores:
            raise CompetencyError(422, "validation_failed")
        self._permit(principal, "APPROVE", {
            "program_id": payload["program_id"],
            "trainee_in_program_id": payload["trainee_in_program_id"]})
        fingerprint = hashlib.sha256(repr(sorted(
            payload.items())).encode()).hexdigest()
        idem = (principal["tenant_id"], principal["user_id"],
                idempotency_key)
        if idem in self._idem:
            if self._idem[idem][0] != fingerprint:
                raise CompetencyError(409, "conflict")
            return copy.deepcopy(self._idem[idem][1])
        decision_id = "cd-" + hashlib.sha256(json.dumps(
            [principal["tenant_id"], principal["user_id"],
             idempotency_key, fingerprint]).encode()
        ).hexdigest()[:24]
        if decision_id in self._decisions:
            raise CompetencyError(409, "conflict")
        for existing in self._decisions.values():
            if (existing["tenant_id"], existing["program_id"],
                    existing["trainee_in_program_id"],
                    existing["skill_code"], existing["skill_version"]) == (
                    principal["tenant_id"], payload["program_id"],
                    payload["trainee_in_program_id"],
                    payload["skill_code"], payload["skill_version"]):
                raise CompetencyError(409, "conflict")
        record = {
            "id": decision_id,
            "tenant_id": principal["tenant_id"],
            "program_id": payload["program_id"],
            "trainee_in_program_id": payload["trainee_in_program_id"],
            "skill_code": payload["skill_code"],
            "skill_version": payload["skill_version"],
            "rubric_version_id": payload["rubric_version_id"],
            "state": payload["decision"],
            "reviewer_role": "ExpertApprover",
            "reviewer_id": principal["user_id"],
            "instrument_type": payload["instrument_type"],
            "agreement_plan_ref": payload["agreement_plan_ref"],
            "reason_ref": hashlib.sha256(
                payload["reason"].encode()).hexdigest()[:24],
        }
        if self.record_event is None:
            raise CompetencyError(503, "unavailable")
        try:
            self.record_event({
                "event_type": "competency.decided",
                "tenant_id": principal["tenant_id"],
                "actor_id": principal["user_id"],
                "resource_ref": decision_id,
                "reason_ref": record["reason_ref"]})
        except Exception:
            raise CompetencyError(503, "unavailable") from None
        self._decisions[decision_id] = record
        self._idem[idem] = (fingerprint, record)
        return copy.deepcopy(record)
    def get(self, principal, decision_id):
        principal = self._principal(principal)
        if not isinstance(decision_id, str):
            raise CompetencyError(404, "not_found")
        record = self._decisions.get(decision_id)
        if record is None or record["tenant_id"] != principal["tenant_id"]:
            raise CompetencyError(404, "not_found")
        if principal["role"] == "Trainee":
            if principal.get("trainee_in_program_id") != \
                    record["trainee_in_program_id"] or \
                    principal.get("program_id") != record["program_id"]:
                raise CompetencyError(404, "not_found")
        else:
            self._permit(principal, "READ", {
                "program_id": record["program_id"],
                "trainee_in_program_id": record["trainee_in_program_id"]})
        result = copy.deepcopy(record)
        if principal["role"] == "Trainee":
            result.pop("reviewer_id", None)
            result.pop("reason_ref", None)
        return result
