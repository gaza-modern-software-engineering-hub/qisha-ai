"""S2-COMPLETE-BL-003 quarantine resolution/escalation (AC-109).

Independent authorized decision: resolver is neither uploader nor
requester, step-up required, competency-affecting cases must
escalate to Expert. Decisions append; originals never erased.
"""
import hashlib
import threading
import uuid


class QuarantineError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


class QuarantineService:
    def __init__(self, cases, *, permit, record_event, clock,
                 dependent_runs=None, dependents=None, mark_stale=None):
        self._cases = cases
        self._permit = permit
        self._record = record_event
        self._clock = clock
        self.lock = threading.RLock()
        self.decisions = []
        self.status_events = []
        self._dependent_runs = dependent_runs or []
        self._dependents = dependents or []
        self._mark_stale = mark_stale

    def _principal(self, principal):
        if not isinstance(principal, dict) or not all(
                isinstance(principal.get(k), str) and principal[k]
                for k in ("tenant_id", "user_id", "role")):
            raise QuarantineError(403, "forbidden")
        return principal

    def _case(self, principal, case_id):
        case = self._cases.get(case_id)
        if case is None or case["tenant_id"] != principal["tenant_id"]:
            raise QuarantineError(404, "not_found")
        return case

    @staticmethod
    def _check_if_match(case, if_match):
        if not isinstance(if_match, str) or not if_match:
            raise QuarantineError(428, "if_match_required")
        if if_match.strip('"') != str(case["version"]):
            raise QuarantineError(412, "version_conflict")

    def _audit(self, event, rollback):
        try:
            self._record(event)
        except Exception:
            rollback()
            raise QuarantineError(503, "audit_unavailable") from None

    def resolve(self, principal, case_id, body, *, if_match):
        principal = self._principal(principal)
        case = self._case(principal, case_id)
        if principal["role"] not in ("MEOfficer", "ExpertApprover") \
                or not self._permit(
                    principal, "R11", "A",
                    {"tenant_id": principal["tenant_id"],
                     "cohort_id": case["cohort_id"]}):
            raise QuarantineError(403, "forbidden")
        self._check_if_match(case, if_match)
        if principal["user_id"] in (case["uploader_id"],
                                    case["requester_id"]):
            raise QuarantineError(403, "forbidden")
        if principal.get("step_up") is not True:
            raise QuarantineError(403, "forbidden")
        if not isinstance(body, dict) or set(body) - {
                "decision", "reason", "accepted_record_id"} \
                or body.get("decision") not in (
                    "accept_record", "reject_all") \
                or not isinstance(body.get("reason"), str) \
                or not body["reason"].strip():
            raise QuarantineError(422, "invalid_request")
        if case.get("competency_affecting") and (
                principal["role"] != "ExpertApprover"
                or case["state"] != "escalated"):
            raise QuarantineError(409, "escalation_required")
        if body["decision"] == "accept_record" and \
                body.get("accepted_record_id") not in case["record_ids"]:
            raise QuarantineError(422, "invalid_request")
        if body["decision"] == "reject_all" and \
                body.get("accepted_record_id") is not None:
            raise QuarantineError(422, "invalid_request")
        with self.lock:
            self._check_if_match(case, if_match)
            if case["state"] not in ("open", "escalated"):
                raise QuarantineError(409, "state_conflict")
            previous = (case["state"], case["version"],
                        case.get("decision"))
            decision = {
                "id": uuid.uuid4().hex, "case_id": case_id,
                "decision": body["decision"],
                "accepted_record_id": body.get("accepted_record_id"),
                "decided_by": principal["user_id"],
                "reason_ref": hashlib.sha256(
                    body["reason"].encode()).hexdigest(),
                "reason_text": body["reason"],
                "decided_at": self._clock().isoformat()}
            events = []
            for record_id in case["record_ids"]:
                accepted = body["decision"] == "accept_record" \
                    and record_id == body.get("accepted_record_id")
                events.append({
                    "record_id": record_id,
                    "status": "accepted" if accepted else "rejected",
                    "reason_code": "EX-CONFLICT-QUARANTINE",
                    "provenance": "quarantine"})
            case["state"] = "resolved"
            case["decision"] = body["decision"]
            case["version"] += 1
            self.decisions.append(decision)
            self.status_events.extend(events)

            def rollback():
                case["state"], case["version"], case["decision"] = \
                    previous
                self.decisions.pop()
                del self.status_events[-len(events):]
            run_snapshot = [(r, r.state,
                             getattr(r, "stale_reason", None))
                            for r in self._dependent_runs]
            dep_snapshot = [dict(d) for d in self._dependents]
            if case.get("batch_state") == "committed":
                if self._mark_stale is None:
                    rollback()
                    raise QuarantineError(503, "audit_unavailable")
                try:
                    self._mark_stale(
                        self._dependent_runs, self._dependents,
                        reason="quarantine_resolved")
                except Exception:
                    for run, state, reason in run_snapshot:
                        run.state = state
                        run.stale_reason = reason
                    for dep, saved in zip(self._dependents,
                                          dep_snapshot):
                        dep.clear()
                        dep.update(saved)
                    rollback()
                    raise QuarantineError(
                        503, "audit_unavailable") from None
            base_rollback = rollback
            def rollback():
                base_rollback()
                for run, state, reason in run_snapshot:
                    run.state = state
                    run.stale_reason = reason
                for dep, saved in zip(self._dependents,
                                      dep_snapshot):
                    dep.clear()
                    dep.update(saved)
            self._audit(
                {"action": "quarantine.resolved",
                 "actor_id": principal["user_id"],
                 "case_id": case_id,
                 "decision": body["decision"],
                 "calc_marked_stale":
                     case.get("batch_state") == "committed",
                 "reason_ref": decision["reason_ref"]}, rollback)
            return {"id": case_id, "state": "resolved",
                    "decision": body["decision"],
                    "version": case["version"]}

    def escalate(self, principal, case_id, body, *, if_match):
        principal = self._principal(principal)
        case = self._case(principal, case_id)
        if not self._permit(
                principal, "R11", "U",
                {"tenant_id": principal["tenant_id"],
                 "cohort_id": case["cohort_id"]}):
            raise QuarantineError(403, "forbidden")
        self._check_if_match(case, if_match)
        if principal["role"] != "MEOfficer":
            raise QuarantineError(403, "forbidden")
        if not isinstance(body, dict) or set(body) != {"reason"} \
                or not isinstance(body.get("reason"), str) \
                or not body["reason"].strip():
            raise QuarantineError(422, "invalid_request")
        with self.lock:
            self._check_if_match(case, if_match)
            if case["state"] != "open":
                raise QuarantineError(409, "state_conflict")
            previous = (case["state"], case["version"])
            case["state"] = "escalated"
            case["version"] += 1
            decision = {
                "id": uuid.uuid4().hex, "case_id": case_id,
                "decision": "escalated",
                "decided_by": principal["user_id"],
                "reason_ref": hashlib.sha256(
                    body["reason"].encode()).hexdigest(),
                "decided_at": self._clock().isoformat()}
            self.decisions.append(decision)

            def rollback():
                case["state"], case["version"] = previous
                self.decisions.pop()
            self._audit(
                {"action": "quarantine.escalated",
                 "actor_id": principal["user_id"],
                 "case_id": case_id,
                 "reason_ref": decision["reason_ref"]}, rollback)
            return {"id": case_id, "state": "escalated",
                    "version": case["version"]}
