"""S2-BL-006 recommendation rule catalog and deterministic drafts.

Rules are versioned, independently approved (approver != drafter),
immutable after approval, and never reference demographic fields or
causal/certification/predictive wording. Generation is deterministic:
the same current run and approved rule versions always produce the
same draft (same id and draft_sha256), or a coded abstention.
Drafts carry complete evidence (links, denominator, coverage,
instrument and rule versions, period, limitations, claim type);
incomplete evidence abstains instead of producing a reviewable
draft. Feedback evidence links only a theme aggregate under an
affirmative M11 history-aware proof (C-SUP-09), or records
no_feedback_evidence; response/label identifiers never enter the
visible projection. Per W04-03 P10, generation and its M12 event
commit atomically; audit failure rolls back with 503.
"""
import copy
import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, field
from fractions import Fraction

METRICS = frozenset({"improvement_pp", "improvement_raw",
                     "pair_coverage_pct", "evidence_coverage_pct",
                     "attainment_pct", "mean_gap_pp"})
OPERATORS = frozenset({"lt", "lte", "gt", "gte"})
OUTPUT_TYPES = frozenset({"training_action", "evidence_request",
                          "abstain"})
RULE_KEYS = frozenset({"rule_code", "metric", "operator", "threshold",
                       "coverage_threshold", "output_type",
                       "template_en", "template_ar", "exceptions",
                       "required_evidence"})
RUN_KEYS = frozenset({"run_id", "cohort_id", "temporal_status",
                      "privacy_level", "metrics", "denominator",
                      "coverage_pct", "instrument_version", "period",
                      "limitations", "claim_type"})
BANNED_WORDING = ("caus", "because", "certif", "qualif", "predict",
                  "guarantee",
                  "will improve", "will achieve", "female", "male",
                  "gender", "age group", "nationality", "blame",
                  "fault", "negligen", "lazy", "failed the",
                  "trainer failed", "trainee failed", "punish",
                  "responsible for", "due to", "incompeten", "hurt",
                  "led to", "discipline",
                  "بسبب", "يسبب", "يتنبأ", "تنبؤ", "تنبأ", "سيتحسن", "مؤهل", "معتمد",
                  "إناث", "ذكور", "جنس", "لوم", "تقصير", "إهمال",
                  "عقاب", "مسؤول", "ضعف", "أدى إلى", "نتيجة ل")


class RecommendationError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass
class RuleVersion:
    id: str
    tenant_id: str
    version: int
    content: dict
    drafter_id: str
    state: str = "draft"
    approver_id: str | None = None
    content_sha256: str | None = None


@dataclass
class Recommendation:
    id: str
    tenant_id: str
    cohort_id: str
    rule_id: str
    run_id: str
    draft_sha256: str
    evidence: dict
    feedback_evidence: str | None = None
    version: int = 1
    state: str = "draft"
    reason_code: str | None = None
    generated_by: str | None = None
    assigned_reviewer_id: str | None = None
    review_cycle: int = 1


class InMemoryRecommendationStore:
    """Reference store; the PostgreSQL schema mirrors these rules."""

    def __init__(self):
        self.rules = {}
        self.recommendations = {}
        self.idempotency = {}
        self.status_events = []
        self.reviews = {}
        self.escalations = {}
        self.lock = threading.RLock()


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _sha(value):
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _exact(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) \
            or len(str(value)) > 32:
        raise RecommendationError(422, "invalid_request")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        raise RecommendationError(422, "invalid_request") from None


class RecommendationService:
    def __init__(self, store, *, permit, record_event, clock,
                 history_proof=None, run_loader=None):
        self._store = store
        self._permit = permit
        self._record = record_event
        self._clock = clock
        self._history_proof = history_proof
        self._run_loader = run_loader

    @staticmethod
    def _principal(principal):
        if not isinstance(principal, dict) or not all(
                isinstance(principal.get(key), str) and principal[key]
                for key in ("tenant_id", "user_id", "role")):
            raise RecommendationError(403, "forbidden")
        return principal

    def _require(self, principal, resource, action, cohort_id=None):
        scope = {"tenant_id": principal["tenant_id"],
                 "cohort_id": cohort_id}
        if not self._permit(principal, resource, action, scope):
            raise RecommendationError(403, "forbidden")

    def _audit(self, event, rollback):
        try:
            self._record(event)
        except Exception:
            rollback()
            raise RecommendationError(503, "audit_unavailable") \
                from None

    # -- rule catalog (API-D-02 / API-D-06, rules kind) -------------
    def create_rule(self, principal, body, *, idempotency_key):
        principal = self._principal(principal)
        self._require(principal, "R09", "C")
        if not isinstance(body, dict) or set(body) != RULE_KEYS \
                or not all(isinstance(body[k], str) and body[k].strip()
                           for k in RULE_KEYS - {"exceptions",
                                                 "required_evidence"}) \
                or not isinstance(body["exceptions"], list) \
                or not all(isinstance(x, str) for x in body["exceptions"]) \
                or not isinstance(body["required_evidence"], list) \
                or not body["required_evidence"] \
                or not all(isinstance(x, str)
                           for x in body["required_evidence"]):
            raise RecommendationError(422, "invalid_request")
        if any(not x.startswith("exclude_cohort:") or len(x) < 16
               for x in body["exceptions"]) \
                or any(x not in {"denominator", "coverage_pct",
                                 "instrument_version", "period",
                                 "limitations", "claim_type",
                                 "metric"}
                       for x in body["required_evidence"]):
            raise RecommendationError(422, "invalid_request")
        if body["metric"] not in METRICS \
                or body["operator"] not in OPERATORS \
                or body["output_type"] not in OUTPUT_TYPES:
            raise RecommendationError(422, "invalid_request")
        _exact(body["threshold"])
        if not 0 <= _exact(body["coverage_threshold"]) <= 100:
            raise RecommendationError(422, "invalid_request")
        text = (body["template_en"] + " " + body["template_ar"]).lower()
        if any(word in text for word in BANNED_WORDING):
            raise RecommendationError(422, "wording_not_permitted")
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise RecommendationError(428, "idempotency_key_required")
        with self._store.lock:
            key = (principal["tenant_id"], principal["user_id"],
                   idempotency_key)
            replay = self._store.idempotency.get(key)
            if replay is not None:
                if replay[0] != body:
                    raise RecommendationError(409, "idempotency_conflict")
                return self._rule_project(replay[1])
            version = 1 + sum(
                1 for rule in self._store.rules.values()
                if rule.tenant_id == principal["tenant_id"]
                and rule.content["rule_code"] == body["rule_code"])
            rule = RuleVersion(id=uuid.uuid4().hex,
                               tenant_id=principal["tenant_id"],
                               version=version, content=copy.deepcopy(body),
                               drafter_id=principal["user_id"])
            self._store.rules[rule.id] = rule
            self._store.idempotency[key] = (copy.deepcopy(body), rule)

            def rollback():
                del self._store.rules[rule.id]
                del self._store.idempotency[key]
            self._audit({"action": "definition.drafted",
                         "actor_id": principal["user_id"],
                         "rule_id": rule.id}, rollback)
            return self._rule_project(rule)

    def approve_rule(self, principal, rule_id, *, reason, if_match):
        principal = self._principal(principal)
        self._require(principal, "R09", "A")
        rule = self._store.rules.get(rule_id)
        if rule is None or rule.tenant_id != principal["tenant_id"]:
            raise RecommendationError(404, "not_found")
        if not isinstance(reason, str) or not reason.strip():
            raise RecommendationError(422, "invalid_request")
        if not isinstance(if_match, str) or not if_match:
            raise RecommendationError(428, "if_match_required")
        if if_match.strip('"') != str(rule.version):
            raise RecommendationError(412, "version_conflict")
        if rule.state != "draft":
            raise RecommendationError(409, "state_conflict")
        if rule.drafter_id == principal["user_id"]:
            raise RecommendationError(422, "sod_violation")
        text = (rule.content["template_en"] + " "
                + rule.content["template_ar"]).lower()
        if any(word in text for word in BANNED_WORDING):
            raise RecommendationError(422, "wording_not_permitted")
        with self._store.lock:
            if rule.state != "draft" or if_match.strip('"') != str(
                    rule.version):
                raise RecommendationError(409, "state_conflict")
            rule.state = "approved"
            rule.approver_id = principal["user_id"]
            rule.content_sha256 = _sha(
                {"content": rule.content, "version": rule.version})

            def rollback():
                rule.state = "draft"
                rule.approver_id = None
                rule.content_sha256 = None
            self._audit({"action": "definition.approved",
                         "actor_id": principal["user_id"],
                         "rule_id": rule.id,
                         "content_sha256": rule.content_sha256},
                        rollback)
            return self._rule_project(rule)

    @staticmethod
    def _rule_project(rule):
        return {"id": rule.id, "rule_code": rule.content["rule_code"],
                "version": rule.version, "state": rule.state,
                "content_sha256": rule.content_sha256,
                "content": copy.deepcopy(rule.content)}

    # -- generation (API-C-01..C-03) --------------------------------
    def generate(self, principal, request, *, idempotency_key):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        if principal["role"] != "MEOfficer":
            raise RecommendationError(403, "forbidden")
        if not isinstance(request, dict) or set(request) != {"run_id"} \
                or not isinstance(request["run_id"], str) \
                or not request["run_id"]:
            raise RecommendationError(422, "invalid_request")
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise RecommendationError(428, "idempotency_key_required")
        key = (principal["tenant_id"], principal["user_id"],
               "gen:" + idempotency_key)
        replay = self._store.idempotency.get(key)
        if replay is not None:
            if replay[0] != request:
                raise RecommendationError(409, "idempotency_conflict")
            return copy.deepcopy(replay[1])
        if self._run_loader is None:
            raise RecommendationError(503, "run_unavailable")
        run = self._run_loader(principal, request["run_id"])
        if not isinstance(run, dict) \
                or not RUN_KEYS <= set(run) <= RUN_KEYS | {
                    "target_status", "evidence_conflict",
                    "instrument_equivalent"} \
                or run.get("run_id") != request["run_id"]:
            raise RecommendationError(404, "not_found")
        if run["temporal_status"] != "current":
            raise RecommendationError(409, "run_not_current")
        if run["privacy_level"] != "L2" \
                or run["claim_type"] != "descriptive" \
                or isinstance(run["denominator"], bool) \
                or not isinstance(run["denominator"], int) \
                or run["denominator"] <= 0 \
                or not isinstance(run["metrics"], dict) \
                or not all(isinstance(run[k], str) and run[k]
                           for k in ("run_id", "cohort_id",
                                     "instrument_version", "period",
                                     "limitations")):
            raise RecommendationError(422, "evidence_incomplete")
        self._require(principal, "R16", "R",
                      cohort_id=run["cohort_id"])
        if run.get("target_status") not in (None, "approved",
                                            "none") \
                or not (run.get("evidence_conflict") is None
                        or type(run.get("evidence_conflict")) is bool) \
                or not (run.get("instrument_equivalent") is None
                        or type(run.get("instrument_equivalent"))
                        is bool):
            raise RecommendationError(422, "evidence_incomplete")
        coverage = _exact(run["coverage_pct"])
        if not 0 <= coverage <= 100:
            raise RecommendationError(422, "evidence_incomplete")
        # Validate every approved rule's metric before any insert,
        # so a malformed later rule leaves no unaudited draft (P10).
        rules = sorted(
            (r for r in self._store.rules.values()
             if r.tenant_id == principal["tenant_id"]
             and r.state == "approved"),
            key=lambda r: (r.content["rule_code"], r.version))
        for rule in rules:
            value = run["metrics"].get(rule.content["metric"])
            if value is not None:
                _exact(value)
        drafts, abstentions, created = [], [], []
        abstention_rules = []
        with self._store.lock:
            replay = self._store.idempotency.get(key)
            if replay is not None:
                if replay[0] != request:
                    raise RecommendationError(409,
                                              "idempotency_conflict")
                return copy.deepcopy(replay[1])
            for rule in rules:
                content = rule.content
                forced = None
                if run.get("target_status") == "none" and \
                        content["metric"] in ("attainment_pct",
                                              "mean_gap_pp"):
                    forced = "no_approved_target"
                elif run.get("evidence_conflict") is True:
                    forced = "conflicting_evidence"
                elif run.get("instrument_equivalent") is False:
                    forced = "non_equivalent_instrument"
                if forced is not None:
                    abstentions.append({"rule_code": content["rule_code"], "reason_code": forced}); abstention_rules.append(rule)
                    self._persist_abstention(
                        principal, run, rule, forced, created)
                    continue
                if coverage < _exact(content["coverage_threshold"]):
                    abstentions.append({"rule_code": content["rule_code"], "reason_code": "insufficient_coverage"}); abstention_rules.append(rule)
                    continue
                value = run["metrics"].get(content["metric"])
                if value is None:
                    abstentions.append({"rule_code": content["rule_code"], "reason_code": "evidence_unavailable"}); abstention_rules.append(rule)
                    continue
                observed, threshold = _exact(value), _exact(
                    content["threshold"])
                matched = {"lt": observed < threshold,
                           "lte": observed <= threshold,
                           "gt": observed > threshold,
                           "gte": observed >= threshold}[
                               content["operator"]]
                if not matched:
                    abstentions.append({"rule_code": content["rule_code"], "reason_code": "no_match"}); abstention_rules.append(rule)
                    continue
                if f"exclude_cohort:{run['cohort_id']}" in \
                        content["exceptions"]:
                    abstentions.append({"rule_code": content["rule_code"], "reason_code": "exception_applies"}); abstention_rules.append(rule)
                    continue
                if content["output_type"] != "training_action":
                    abstentions.append({"rule_code": content["rule_code"], "reason_code": "rule_abstain"
                         if content["output_type"] == "abstain"
                         else "evidence_requested"}); abstention_rules.append(rule)
                    continue
                evidence = {
                    "metric": content["metric"],
                    "observed": str(value),
                    "threshold": content["threshold"],
                    "denominator": run["denominator"],
                    "coverage_pct": run["coverage_pct"],
                    "instrument_version": run["instrument_version"],
                    "rule_version": rule.version,
                    "rule_content_sha256": rule.content_sha256,
                    "period": run["period"],
                    "limitations": run["limitations"],
                    "claim_type": run["claim_type"],
                    "run_id": run["run_id"],
                    "template_en": content["template_en"],
                    "template_ar": content["template_ar"],
                    "output_type": content["output_type"],
                }
                digest = _sha({"tenant": principal["tenant_id"],
                               "cohort": run["cohort_id"],
                               "evidence": evidence})
                draft_id = digest[:32]
                existing = self._store.recommendations.get(draft_id)
                if existing is None:
                    existing = Recommendation(
                        id=draft_id, tenant_id=principal["tenant_id"],
                        cohort_id=run["cohort_id"], rule_id=rule.id,
                        run_id=run["run_id"], draft_sha256=digest,
                        evidence=evidence,
                        generated_by=principal["user_id"])
                    self._store.recommendations[draft_id] = existing
                    created.append(draft_id)
                drafts.append(self._project(existing))
            for item, rule in zip(abstentions, abstention_rules):
                self._persist_abstention(
                    principal, run, rule, item["reason_code"], created)
            result = {"drafts": drafts, "abstentions": abstentions}
            self._store.idempotency[key] = (dict(request),
                                        copy.deepcopy(result))

            def rollback():
                for draft_id in created:
                    del self._store.recommendations[draft_id]
                self._store.status_events = [
                    event for event in self._store.status_events
                    if event["recommendation_id"] not in created]
                del self._store.idempotency[key]
            self._audit(
                {"action": "rec.generated" if drafts
                 else "rec.abstained",
                 "actor_id": principal["user_id"],
                 "run_id": run["run_id"],
                 "draft_ids": [d["id"] for d in drafts],
                 "abstentions": abstentions}, rollback)
            return result

    def _persist_abstention(self, principal, run, rule, reason,
                            created):
        digest = _sha({"tenant": principal["tenant_id"],
                       "cohort": run["cohort_id"],
                       "run_id": run["run_id"],
                       "rule_id": rule.id, "reason": reason})
        abstention_id = digest[:32]
        if abstention_id not in self._store.recommendations:
            self._store.recommendations[abstention_id] = \
                Recommendation(
                    id=abstention_id,
                    tenant_id=principal["tenant_id"],
                    cohort_id=run["cohort_id"], rule_id=rule.id,
                    run_id=run["run_id"], draft_sha256=digest,
                    evidence={"claim_type": "descriptive",
                              "run_id": run["run_id"],
                              "rule_version": rule.version},
                    state="abstained", reason_code=reason)
            created.append(abstention_id)
            self._store.status_events.append(
                {"recommendation_id": abstention_id,
                 "from_state": None, "to_state": "abstained",
                 "reason_code": reason})

    def list_recommendations(self, principal, *, cohort_id=None,
                             state=None, assigned_to=None):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        own = principal.get("cohort_ids")
        return [self._project(rec) for rec in
                self._store.recommendations.values()
                if rec.tenant_id == principal["tenant_id"]
                and (principal["role"] != "Trainer"
                     or (isinstance(own, (list, tuple))
                         and rec.cohort_id in own))
                and (cohort_id is None or rec.cohort_id == cohort_id)
                and (state is None or rec.state == state)
                and (assigned_to is None
                     or (assigned_to == "me"
                         and rec.assigned_reviewer_id
                         == principal["user_id"]))]

    def get(self, principal, recommendation_id):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        rec = self._store.recommendations.get(recommendation_id)
        own = principal.get("cohort_ids")
        if rec is None or rec.tenant_id != principal["tenant_id"] \
                or (principal["role"] == "Trainer"
                    and not (isinstance(own, (list, tuple))
                             and rec.cohort_id in own)):
            raise RecommendationError(404, "not_found")
        return self._project(rec)

    @staticmethod
    def _project(rec):
        if rec.state == "abstained":
            return {"id": rec.id, "cohort_id": rec.cohort_id,
                    "state": "abstained", "version": rec.version,
                    "draft_sha256": rec.draft_sha256,
                    "reason_code": rec.reason_code,
                    "claim_type": "descriptive",
                    "feedback_evidence": rec.feedback_evidence}
        evidence = rec.evidence
        return {"id": rec.id, "cohort_id": rec.cohort_id,
                "state": rec.state, "version": rec.version,
                "draft_sha256": rec.draft_sha256,
                "evidence": dict(evidence),
                "denominator": evidence["denominator"],
                "coverage_pct": evidence["coverage_pct"],
                "instrument_version": evidence["instrument_version"],
                "rule_version": evidence["rule_version"],
                "period": evidence["period"],
                "limitations": evidence["limitations"],
                "claim_type": evidence["claim_type"],
                "feedback_evidence": rec.feedback_evidence,
                "assigned_reviewer_id": rec.assigned_reviewer_id}

    # -- feedback evidence (API-C-04) -------------------------------
    def link_feedback(self, principal, recommendation_id, body, *,
                      if_match):
        principal = self._principal(principal)
        # API-C-04 grants ME C:S; R16 is READ-only in the canonical
        # matrix. Documented conflict: require R16 READ plus the
        # API-C-04 ME actor; no policy cell is invented or widened.
        self._require(principal, "R16", "R")
        if principal["role"] != "MEOfficer":
            raise RecommendationError(403, "forbidden")
        rec = self._store.recommendations.get(recommendation_id)
        if rec is None or rec.tenant_id != principal["tenant_id"]:
            raise RecommendationError(404, "not_found")
        if not isinstance(if_match, str) or not if_match:
            raise RecommendationError(428, "if_match_required")
        if if_match.strip('"') not in (str(rec.version),
                                       rec.draft_sha256):
            raise RecommendationError(412, "version_conflict")
        if rec.feedback_evidence is not None or rec.state != "draft":
            raise RecommendationError(409, "state_conflict")
        if not isinstance(body, dict):
            raise RecommendationError(422, "invalid_request")
        kind = body.get("kind")
        if kind == "no_feedback_evidence" and set(body) == {"kind"}:
            value = "no_feedback_evidence"
        elif kind == "theme_aggregate" and set(body) == {
                "kind", "theme_code", "taxonomy_version"} \
                and all(isinstance(body[k], str) and body[k]
                        for k in ("theme_code", "taxonomy_version")):
            proved = False
            if self._history_proof is not None:
                try:
                    proved = self._history_proof(
                        principal, rec.cohort_id,
                        body["taxonomy_version"],
                        body["theme_code"]) is True
                except Exception:
                    proved = False
            if not proved:
                raise RecommendationError(422, "evidence_not_proved")
            value = "linked"
        else:
            raise RecommendationError(422, "invalid_request")
        with self._store.lock:
            if rec.feedback_evidence is not None:
                raise RecommendationError(409, "state_conflict")
            previous, previous_version = rec.feedback_evidence, \
                rec.version
            rec.feedback_evidence = value
            rec.version += 1

            def rollback():
                rec.feedback_evidence = previous
                rec.version = previous_version
            self._audit({"action": "rec.evidence_linked",
                         "actor_id": principal["user_id"],
                         "recommendation_id": rec.id,
                         "kind": kind}, rollback)
            return self._project(rec)
