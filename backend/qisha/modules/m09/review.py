"""S2-BL-008 independent review, COI, escalation and re-review.

Reviewer assignment enforces separation of duties: the rule
drafter, generation requester and cohort trainer are parties and
can never review, whatever roles they also hold (multi-role and
role-switching included, identity is the person). No eligible
reviewer means pending_reviewer plus a recorded escalation; no
state ever transitions on a timeout or without a recorded human
act. Decisions bind the exact draft_sha256 reviewed, require a
mandatory reason and step-up, and audit only a reason reference
(hash), never free text or raw values. Material evidence
correction marks needs_re_review while preserving the prior
human decision unchanged. Per W04-03 P10 every mutation and its
M12 event commit atomically; audit failure rolls back with 503.
"""
import hashlib
import re
import uuid


class ReviewError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


DECISIONS = frozenset({"accept", "modify", "reject"})
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ESCALATION_REASONS = frozenset(
    {"reviewer_disagreement", "limited_evidence_publication",
     "no_eligible_reviewer"})


class ReviewService:
    def __init__(self, store, *, permit, record_event, clock,
                 cohort_trainer=None, eligible_reviewers=None):
        self._store = store
        self._permit = permit
        self._record = record_event
        self._clock = clock
        self._cohort_trainer = cohort_trainer
        self._eligible = eligible_reviewers

    @staticmethod
    def _principal(principal):
        if not isinstance(principal, dict) or not all(
                isinstance(principal.get(k), str) and principal[k]
                for k in ("tenant_id", "user_id", "role")):
            raise ReviewError(403, "forbidden")
        return principal

    def _require(self, principal, resource, action, cohort_id=None):
        if not self._permit(principal, resource, action,
                            {"tenant_id": principal["tenant_id"],
                             "cohort_id": cohort_id}):
            raise ReviewError(403, "forbidden")

    def _rec(self, principal, recommendation_id):
        rec = self._store.recommendations.get(recommendation_id)
        if rec is None or rec.tenant_id != principal["tenant_id"]:
            raise ReviewError(404, "not_found")
        return rec

    def _parties(self, rec, cohort_trainer_id=None):
        rule = self._store.rules.get(rec.rule_id)
        trainer = self._cohort_trainer(rec.cohort_id) \
            if self._cohort_trainer else None
        return {rec.generated_by, trainer,
                rule.drafter_id if rule else None}

    def _audit(self, event, rollback):
        try:
            self._record(event)
        except Exception:
            rollback()
            raise ReviewError(503, "audit_unavailable") from None

    def _coi_blocked(self, principal, rec, reviewer_id,
                     result="party"):
        """Record a COI refusal; audit failure fails closed (503).

        Only a genuine party with a safe identifier is recorded by
        ID.  Ineligible or malformed supplied values are never
        stored verbatim in the audit trail (hash reference only),
        and are not falsely labelled as conflict parties.
        """
        safe = isinstance(reviewer_id, str) and bool(
            _SAFE_ID.match(reviewer_id))
        event = {
            "action": "review.coi_blocked",
            "actor_id": principal["user_id"],
            "tenant_id": rec.tenant_id,
            "cohort_id": rec.cohort_id,
            "recommendation_id": rec.id,
            "reviewer_id": reviewer_id if safe and result == "party"
            else None,
            "reason_code": "alternate_reviewer_required",
            "coi_result": result,
            "occurred_at": self._clock().isoformat()}
        if isinstance(reviewer_id, str) and result != "party":
            try:
                event["reviewer_ref"] = hashlib.sha256(
                    reviewer_id.encode()).hexdigest()
            except UnicodeEncodeError:
                event["reviewer_ref"] = None
        try:
            self._record(event)
        except Exception:
            raise ReviewError(503, "audit_unavailable") from None
        raise ReviewError(
            422, "invalid_request" if result == "invalid"
            else "coi_violation")

    def _check_reviewer(self, principal, rec, reviewer_id):
        if not isinstance(reviewer_id, str) or not _SAFE_ID.match(
                reviewer_id):
            self._coi_blocked(principal, rec, reviewer_id, "invalid")
        if reviewer_id == principal["user_id"] \
                or reviewer_id in self._parties(rec):
            self._coi_blocked(principal, rec, reviewer_id, "party")
        if reviewer_id not in self._eligible(rec):
            self._coi_blocked(principal, rec, reviewer_id,
                              "ineligible")

    @staticmethod
    def _check_if_match(rec, if_match):
        if not isinstance(if_match, str) or not if_match:
            raise ReviewError(428, "if_match_required")
        if if_match.strip('"') not in (str(rec.version),
                                       rec.draft_sha256):
            raise ReviewError(412, "version_conflict")

    def assign(self, principal, recommendation_id, body, *,
               if_match):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        if principal["role"] not in ("TrainingManager", "OrgAdmin"):
            raise ReviewError(403, "forbidden")
        rec = self._rec(principal, recommendation_id)
        self._require(principal, "R16", "R",
                      cohort_id=rec.cohort_id)
        self._check_if_match(rec, if_match)
        if rec.state not in ("draft", "pending_reviewer",
                             "needs_re_review"):
            raise ReviewError(409, "state_conflict")
        if not isinstance(body, dict) or not set(body) <= {
                "reviewer_id", "reviewer_role", "cohort_trainer_id"}:
            raise ReviewError(422, "invalid_request")
        reviewer_id = body.get("reviewer_id")
        with self._store.lock:
            self._check_if_match(rec, if_match)
            if rec.state not in ("draft", "pending_reviewer",
                                 "needs_re_review"):
                raise ReviewError(409, "state_conflict")
            if reviewer_id is None:
                escalation_id = uuid.uuid4().hex
                previous = (rec.state, rec.version)
                rec.state = "pending_reviewer"
                rec.version += 1
                self._store.escalations[escalation_id] = {
                    "id": escalation_id,
                    "recommendation_id": rec.id,
                    "tenant_id": rec.tenant_id,
                    "reason_code": "no_eligible_reviewer",
                    "state": "pending_reviewer",
                    "raised_by": principal["user_id"]}

                def rollback():
                    rec.state, rec.version = previous
                    del self._store.escalations[escalation_id]
                self._audit(
                    {"action": "review.pending_reviewer",
                     "actor_id": principal["user_id"],
                     "recommendation_id": rec.id}, rollback)
                return {"id": rec.id, "state": rec.state,
                        "version": rec.version,
                        "escalation_id": escalation_id}
            if not isinstance(reviewer_id, str) or not reviewer_id \
                    or body.get("reviewer_role") not in (
                        "TrainingManager", "MEOfficer",
                        "ExpertApprover", "OrgAdmin"):
                raise ReviewError(422, "invalid_request")
            if self._cohort_trainer is None or self._eligible is None:
                raise ReviewError(503, "audit_unavailable")
            self._check_reviewer(principal, rec, reviewer_id)
            previous = (rec.state, rec.version,
                        rec.assigned_reviewer_id)
            rec.state = "pending_review"
            rec.assigned_reviewer_id = reviewer_id
            rec.version += 1
            self._store.status_events.append(
                {"recommendation_id": rec.id,
                 "from_state": previous[0],
                 "to_state": "pending_review",
                 "reason_code": None})

            def rollback():
                rec.state, rec.version, \
                    rec.assigned_reviewer_id = previous
                self._store.status_events.pop()
            self._audit({"action": "review.assigned",
                         "actor_id": principal["user_id"],
                         "recommendation_id": rec.id,
                         "reviewer_id": reviewer_id}, rollback)
            return {"id": rec.id, "state": rec.state,
                    "version": rec.version,
                    "assigned_reviewer_id": reviewer_id}

    def decide(self, principal, recommendation_id, body, *,
               if_match):
        principal = self._principal(principal)
        if self._cohort_trainer is None or self._eligible is None:
            raise ReviewError(503, "audit_unavailable")
        self._require(principal, "R17", "A")
        rec = self._rec(principal, recommendation_id)
        self._require(principal, "R17", "A",
                      cohort_id=rec.cohort_id)
        self._check_if_match(rec, if_match)
        if rec.state != "pending_review" \
                or rec.assigned_reviewer_id != principal["user_id"]:
            raise ReviewError(409, "state_conflict")
        if not isinstance(body, dict) or not set(body) <= {
                "decision", "reason", "draft_sha256", "step_up",
                "modified_text", "cohort_trainer_id"}:
            raise ReviewError(422, "invalid_request")
        if body.get("decision") not in DECISIONS \
                or not isinstance(body.get("reason"), str) \
                or not body["reason"].strip() \
                or principal.get("step_up") is not True:
            raise ReviewError(422, "invalid_request")
        if body["decision"] == "modify" and not (
                isinstance(body.get("modified_text"), str)
                and body["modified_text"].strip()):
            raise ReviewError(422, "invalid_request")
        if body.get("draft_sha256") != rec.draft_sha256:
            raise ReviewError(412, "version_conflict")
        if principal["role"] in ("TrainingManager", "MEOfficer") \
                and "DELEGATED_REVIEW" not in principal.get(
                    "grants", []):
            raise ReviewError(403, "forbidden")
        if principal["user_id"] in self._parties(rec):
            self._coi_blocked(principal, rec, principal["user_id"])
        with self._store.lock:
            self._check_if_match(rec, if_match)
            if rec.state != "pending_review" \
                    or rec.assigned_reviewer_id != principal["user_id"]:
                raise ReviewError(409, "state_conflict")
            if principal["user_id"] in self._parties(rec):
                self._coi_blocked(principal, rec,
                                  principal["user_id"])
            review_id = uuid.uuid4().hex
            previous = (rec.state, rec.version)
            rec.state = {"accept": "accepted", "modify": "modified",
                         "reject": "rejected"}[body["decision"]]
            rec.version += 1
            reason_ref = hashlib.sha256(
                body["reason"].encode()).hexdigest()
            decided_at = self._clock().isoformat()
            self._store.reviews[review_id] = {
                "id": review_id, "recommendation_id": rec.id,
                "tenant_id": rec.tenant_id,
                "reviewer_id": principal["user_id"],
                "decision": body["decision"],
                "reason_ref": reason_ref,
                "draft_sha256": rec.draft_sha256,
                "coi_result": "clear",
                "review_cycle": rec.review_cycle,
                "reason_text": body["reason"],
                "modified_text": body.get("modified_text"),
                "decided_at": decided_at}

            def rollback():
                rec.state, rec.version = previous
                del self._store.reviews[review_id]
            self._audit({"action": "review.decided",
                         "actor_id": principal["user_id"],
                         "tenant_id": rec.tenant_id,
                         "cohort_id": rec.cohort_id,
                         "recommendation_id": rec.id,
                         "review_id": review_id,
                         "decision": body["decision"],
                         "reason_code": body["decision"],
                         "draft_sha256": rec.draft_sha256,
                         "reason_ref": reason_ref,
                         "coi_result": "clear",
                         "review_cycle": rec.review_cycle,
                         "version": rec.version,
                         "occurred_at": decided_at}, rollback)
            return {"id": rec.id, "state": rec.state,
                    "version": rec.version, "review_id": review_id}

    def escalate(self, principal, recommendation_id, body, *,
                 idempotency_key):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        if principal["role"] not in ("TrainingManager", "MEOfficer",
                                     "ExpertApprover"):
            raise ReviewError(403, "forbidden")
        rec = self._rec(principal, recommendation_id)
        self._require(principal, "R16", "R",
                      cohort_id=rec.cohort_id)
        if principal["user_id"] not in self._parties(rec) \
                and principal["user_id"] != rec.assigned_reviewer_id:
            raise ReviewError(403, "forbidden")
        if rec.state not in ("draft", "pending_review",
                             "pending_reviewer", "needs_re_review"):
            raise ReviewError(409, "state_conflict")
        if not isinstance(body, dict) or set(body) != {"reason_code"} \
                or body["reason_code"] not in ESCALATION_REASONS:
            raise ReviewError(422, "invalid_request")
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise ReviewError(428, "idempotency_key_required")
        with self._store.lock:
            if rec.state not in ("draft", "pending_review",
                                 "pending_reviewer",
                                 "needs_re_review"):
                raise ReviewError(409, "state_conflict")
            key = (principal["tenant_id"], principal["user_id"],
                   "esc:" + idempotency_key)
            replay = self._store.idempotency.get(key)
            if replay is not None:
                if replay[0] != (recommendation_id, body):
                    raise ReviewError(409, "idempotency_conflict")
                return dict(replay[1])
            escalation_id = uuid.uuid4().hex
            record = {"id": escalation_id,
                      "recommendation_id": rec.id,
                      "tenant_id": rec.tenant_id,
                      "reason_code": body["reason_code"],
                      "state": "open",
                      "raised_by": principal["user_id"]}
            self._store.escalations[escalation_id] = record
            self._store.idempotency[key] = (
                (recommendation_id, dict(body)), dict(record))

            def rollback():
                del self._store.escalations[escalation_id]
                del self._store.idempotency[key]
            self._audit({"action": "escalation.raised",
                         "actor_id": principal["user_id"],
                         "recommendation_id": rec.id,
                         "reason_code": body["reason_code"]}, rollback)
            return dict(record)

    def list_escalations(self, principal):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        if principal["role"] not in ("ExpertApprover", "OrgAdmin"):
            raise ReviewError(403, "forbidden")
        out = []
        for e in self._store.escalations.values():
            if e["tenant_id"] != principal["tenant_id"]:
                continue
            rec = self._store.recommendations.get(
                e["recommendation_id"])
            if principal["role"] == "ExpertApprover" and (
                    rec is None or not self._permit(
                        principal, "R16", "R",
                        {"tenant_id": principal["tenant_id"],
                         "cohort_id": rec.cohort_id})):
                continue
            out.append(dict(e))
        return out

    def assign_escalation(self, principal, escalation_id, body, *,
                          if_match):
        principal = self._principal(principal)
        self._require(principal, "R17", "A")
        if principal["role"] not in ("ExpertApprover", "OrgAdmin"):
            raise ReviewError(403, "forbidden")
        record = self._store.escalations.get(escalation_id)
        if record is None or record["tenant_id"] != \
                principal["tenant_id"]:
            raise ReviewError(404, "not_found")
        rec = self._rec(principal, record["recommendation_id"])
        self._require(principal, "R17", "A",
                      cohort_id=rec.cohort_id)
        self._check_if_match(rec, if_match)
        if record["state"] not in ("open", "pending_reviewer") \
                or rec.state not in ("draft", "pending_reviewer",
                                     "needs_re_review"):
            raise ReviewError(409, "state_conflict")
        reviewer_id = body.get("reviewer_id") \
            if isinstance(body, dict) else None
        if self._cohort_trainer is None or self._eligible is None:
            raise ReviewError(503, "audit_unavailable")
        self._check_reviewer(principal, rec, reviewer_id)
        if principal["user_id"] in self._parties(rec):
            raise ReviewError(403, "forbidden")
        with self._store.lock:
            self._check_if_match(rec, if_match)
            if record["state"] not in ("open", "pending_reviewer") \
                    or rec.state not in ("draft", "pending_reviewer",
                                         "needs_re_review"):
                raise ReviewError(409, "state_conflict")
            self._check_reviewer(principal, rec, reviewer_id)
            previous = (rec.state, rec.version,
                        rec.assigned_reviewer_id, record["state"])
            rec.state = "pending_review"
            rec.assigned_reviewer_id = reviewer_id
            rec.version += 1
            record["state"] = "assigned"

            def rollback():
                rec.state, rec.version, rec.assigned_reviewer_id, \
                    record["state"] = previous
            self._audit({"action": "escalation.assigned",
                         "actor_id": principal["user_id"],
                         "recommendation_id": rec.id,
                         "reviewer_id": reviewer_id}, rollback)
            return dict(record)

    def mark_needs_re_review(self, principal, recommendation_id,
                             body):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        rec = self._rec(principal, recommendation_id)
        if principal["role"] not in ("TrainingManager", "MEOfficer",
                                     "ExpertApprover"):
            raise ReviewError(403, "forbidden")
        if rec.state not in ("accepted", "modified", "rejected"):
            raise ReviewError(409, "state_conflict")
        if not isinstance(body, dict) \
                or set(body) != {"correction_ref"} \
                or not isinstance(body["correction_ref"], str) \
                or not body["correction_ref"]:
            raise ReviewError(422, "invalid_request")
        self._require(principal, "R16", "R",
                      cohort_id=rec.cohort_id)
        if principal["user_id"] not in self._parties(rec) \
                and principal["user_id"] != rec.assigned_reviewer_id:
            raise ReviewError(403, "forbidden")
        with self._store.lock:
            if rec.state not in ("accepted", "modified",
                                 "rejected"):
                raise ReviewError(409, "state_conflict")
            previous = (rec.state, rec.version, rec.review_cycle)
            rec.state = "needs_re_review"
            rec.review_cycle += 1
            rec.version += 1
            self._store.status_events.append(
                {"recommendation_id": rec.id,
                 "from_state": previous[0],
                 "to_state": "needs_re_review",
                 "reason_code": None})

            def rollback():
                rec.state, rec.version, rec.review_cycle = previous
                self._store.status_events.pop()
            self._audit({"action": "review.needs_re_review",
                         "actor_id": principal["user_id"],
                         "recommendation_id": rec.id,
                         "correction_ref": body["correction_ref"]},
                        rollback)
            return {"id": rec.id, "state": rec.state,
                    "version": rec.version}
