"""S2-BL-006 recommendation rule catalog and deterministic drafts.

Rules are versioned, independently approved (approver != drafter),
immutable after approval, and never reference demographic fields or
causal/certification/predictive wording. Generation is deterministic:
the same current run and approved rule versions always produce the
same draft (same id and draft_sha256), or a coded abstention.
Drafts carry complete evidence (links, denominator, coverage,
instrument and rule versions, period, limitations, claim type);
incomplete evidence abstains instead of producing a reviewable
draft. C-04 uses a separately bound durable command with current
authority and history-aware disclosure proof.
The in-memory reference rolls back local mutation and receipt on audit
failure. Production requires a durable transaction and M12 binding.
"""
import copy
import hashlib
import json
import re
import threading
import uuid
from dataclasses import dataclass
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
RUN_KEYS = frozenset({"run_id", "tenant_id", "program_id", "cohort_id",
                      "manifest_sha256", "temporal_status",
                      "privacy_level", "metrics", "denominator",
                      "coverage_pct", "instrument_version", "period",
                      "limitations", "claim_type"})
BANNED_WORDING = ("caus", "because", "certif", "qualif", "predict",
                  "guarantee",
                  "will improve", "will achieve", "female", "male",
                  "gender", "age group", "nationality", "blame", "punish", "sanction",
                  "discriminat", "penaliz",
                  "بسبب", "يسبب", "يتنبأ", "سيتحسن", "مؤهل", "معتمد",
                  "إناث", "ذكور", "جنس", "يلام", "عقوبة", "يعاقب")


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
    program_id: str
    rule_id: str
    run_id: str
    draft_sha256: str
    evidence: dict
    version: int = 1
    state: str = "draft"


class InMemoryRecommendationStore:
    """In-memory store for synthetic reference execution."""

    def __init__(self):
        self.rules = {}
        self.recommendations = {}
        self.idempotency = {}
        self.lock = threading.RLock()


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _sha(value):
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _exact(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) \
            or len(str(value)) > 32 \
            or re.fullmatch(r"-?[0-9]+(?:[.][0-9]+|/[1-9][0-9]*)?", str(value)) is None:
        raise RecommendationError(422, "invalid_request")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        raise RecommendationError(422, "invalid_request") from None


def _check_wording(content):
    text = (content["template_en"] + " " + content["template_ar"]).casefold()
    if any(word in text for word in BANNED_WORDING):
        raise RecommendationError(422, "wording_not_permitted")


class RecommendationService:
    def __init__(self, store, *, permit, record_event, run_loader=None,
                 feedback_command=None):
        self._store = store
        self._permit = permit
        self._record = record_event
        self._run_loader = run_loader
        self._feedback_command = feedback_command

    @staticmethod
    def _principal(principal):
        if not isinstance(principal, dict) or not all(
                isinstance(principal.get(key), str) and principal[key]
                for key in ("tenant_id", "user_id", "role")):
            raise RecommendationError(403, "forbidden")
        return principal

    def _require(self, principal, resource, action, **scope):
        scope = {"tenant_id": principal["tenant_id"], **scope}
        if self._permit(principal, resource, action, scope) is not True:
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
        _check_wording(body)
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise RecommendationError(428, "idempotency_key_required")
        with self._store.lock:
            key = (principal["tenant_id"], principal["user_id"],
                   "create_rule", idempotency_key)
            replay = self._store.idempotency.get(key)
            if replay is not None:
                if replay[0] != body:
                    raise RecommendationError(409, "idempotency_conflict")
                return copy.deepcopy(replay[1])
            version = 1 + sum(
                1 for rule in self._store.rules.values()
                if rule.tenant_id == principal["tenant_id"]
                and rule.content["rule_code"] == body["rule_code"])
            rule = RuleVersion(id=uuid.uuid4().hex,
                               tenant_id=principal["tenant_id"],
                               version=version, content=copy.deepcopy(body),
                               drafter_id=principal["user_id"])
            self._store.rules[rule.id] = rule
            receipt = self._rule_project(rule)
            self._store.idempotency[key] = (copy.deepcopy(body), receipt)

            def rollback():
                del self._store.rules[rule.id]
                del self._store.idempotency[key]
            self._audit({"action": "definition.drafted",
                         "actor_id": principal["user_id"],
                         "rule_id": rule.id}, rollback)
            return copy.deepcopy(receipt)

    def approve_rule(self, principal, rule_id, *, reason, if_match):
        principal = self._principal(principal)
        if not isinstance(reason, str) or not reason.strip():
            raise RecommendationError(422, "invalid_request")
        if not isinstance(if_match, str) or not if_match:
            raise RecommendationError(428, "if_match_required")
        with self._store.lock:
            self._require(principal, "R09", "A", rule_id=rule_id,
                          step_up_required=True)
            rule = self._store.rules.get(rule_id)
            if rule is None or rule.tenant_id != principal["tenant_id"]:
                raise RecommendationError(404, "not_found")
            if if_match not in (str(rule.version), f'"{rule.version}"'):
                raise RecommendationError(412, "version_conflict")
            if rule.state != "draft":
                raise RecommendationError(409, "state_conflict")
            if rule.drafter_id == principal["user_id"]:
                raise RecommendationError(422, "sod_violation")
            _check_wording(rule.content)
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
               "generate", idempotency_key)
        if self._run_loader is None:
            raise RecommendationError(503, "run_unavailable")
        with self._store.lock:
            replay = self._store.idempotency.get(key)
            if replay is not None and replay[0] != request:
                raise RecommendationError(409, "idempotency_conflict")
            run = self._run_loader(principal, request["run_id"])
            if not isinstance(run, dict) or run.get("run_id") != request["run_id"] \
                    or run.get("tenant_id") != principal["tenant_id"]:
                raise RecommendationError(404, "not_found")
            if not all(isinstance(run.get(k), str) and run[k]
                       for k in ("program_id", "cohort_id")):
                raise RecommendationError(404, "not_found")
            self._require(principal, "R16", "R", program_id=run["program_id"],
                          cohort_id=run["cohort_id"])
            if run.get("temporal_status") != "current":
                raise RecommendationError(409, "run_not_current")
            if set(run) != RUN_KEYS or run["privacy_level"] != "L2" \
                    or run["claim_type"] != "descriptive":
                raise RecommendationError(422, "evidence_incomplete")
            manifest = run["manifest_sha256"]
            if not isinstance(manifest, str) or len(manifest) != 64 \
                    or any(c not in "0123456789abcdef" for c in manifest):
                raise RecommendationError(422, "evidence_incomplete")
            if replay is not None:
                if replay[1] != (run["program_id"], run["cohort_id"], manifest):
                    raise RecommendationError(409, "run_changed")
                return copy.deepcopy(replay[2])
            rules = {}
            for rule in sorted(self._store.rules.values(), key=lambda r: r.version):
                if rule.tenant_id == principal["tenant_id"] and rule.state == "approved":
                    rules[rule.content["rule_code"]] = rule
            drafts, abstentions, created = [], [], {}
            try:
                coverage = _exact(run["coverage_pct"])
            except RecommendationError:
                coverage = -1
            evidence_complete = (
                type(run["denominator"]) is int and run["denominator"] > 0
                and isinstance(run["metrics"], dict)
                and 0 <= coverage <= 100
                and all(isinstance(run[k], str) and run[k].strip()
                        for k in ("instrument_version", "period", "limitations"))
            )
            if not rules:
                abstentions.append({"reason_code": "no_approved_rule"})
            for code, rule in sorted(rules.items()):
                content = rule.content
                _check_wording(content)
                if rule.content_sha256 != _sha({"content": content, "version": rule.version}):
                    raise RecommendationError(409, "rule_snapshot_invalid")
                if not evidence_complete:
                    abstentions.append({"rule_code": code, "reason_code": "evidence_incomplete"})
                    continue
                if coverage < _exact(content["coverage_threshold"]):
                    abstentions.append(
                        {"rule_code": content["rule_code"],
                         "reason_code": "insufficient_coverage"})
                    continue
                value = run["metrics"].get(content["metric"])
                if value is None:
                    abstentions.append(
                        {"rule_code": content["rule_code"],
                         "reason_code": "evidence_unavailable"})
                    continue
                try:
                    observed = _exact(value)
                except RecommendationError:
                    abstentions.append({"rule_code": code, "reason_code": "evidence_incomplete"})
                    continue
                threshold = _exact(content["threshold"])
                matched = {"lt": observed < threshold,
                           "lte": observed <= threshold,
                           "gt": observed > threshold,
                           "gte": observed >= threshold}[
                               content["operator"]]
                if not matched:
                    abstentions.append(
                        {"rule_code": content["rule_code"],
                         "reason_code": "no_match"})
                    continue
                if f"exclude_cohort:{run['cohort_id']}" in \
                        content["exceptions"]:
                    abstentions.append(
                        {"rule_code": content["rule_code"],
                         "reason_code": "exception_applies"})
                    continue
                if content["output_type"] != "training_action":
                    abstentions.append(
                        {"rule_code": content["rule_code"],
                         "reason_code": "rule_abstain"
                         if content["output_type"] == "abstain"
                         else "evidence_requested"})
                    continue
                evidence = {
                    "metric": content["metric"],
                    "observed": str(value),
                    "threshold": content["threshold"],
                    "denominator": run["denominator"],
                    "coverage_pct": run["coverage_pct"],
                    "instrument_version": run["instrument_version"],
                    "rule_version_id": rule.id,
                    "rule_version": rule.version,
                    "rule_content_sha256": rule.content_sha256,
                    "period": run["period"],
                    "limitations": run["limitations"],
                    "claim_type": run["claim_type"],
                    "run_id": run["run_id"],
                    "manifest_sha256": manifest,
                    "template_en": content["template_en"],
                    "template_ar": content["template_ar"],
                    "output_type": content["output_type"],
                }
                digest = _sha({"tenant": principal["tenant_id"],
                               "program": run["program_id"],
                               "cohort": run["cohort_id"],
                               "evidence": evidence})
                draft_id = digest[:32]
                existing = self._store.recommendations.get(draft_id)
                if existing is None:
                    existing = Recommendation(
                        id=draft_id, tenant_id=principal["tenant_id"],
                        cohort_id=run["cohort_id"], program_id=run["program_id"],
                        rule_id=rule.id,
                        run_id=run["run_id"], draft_sha256=digest,
                        evidence=evidence)
                    created[draft_id] = existing
                drafts.append(self._project(existing))
            result = {"drafts": drafts, "abstentions": abstentions}
            self._store.recommendations.update(created)
            self._store.idempotency[key] = (
                dict(request), (run["program_id"], run["cohort_id"], manifest),
                copy.deepcopy(result),
            )

            def rollback():
                for draft_id in created:
                    del self._store.recommendations[draft_id]
                del self._store.idempotency[key]
            self._audit(
                {"action": "rec.generated" if drafts
                 else "rec.abstained",
                 "actor_id": principal["user_id"],
                 "run_id": run["run_id"],
                 "draft_ids": [d["id"] for d in drafts],
                 "abstentions": abstentions}, rollback)
            return result

    def list_recommendations(self, principal, *, cohort_id=None,
                             state=None):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        with self._store.lock:
            return [self._project(rec) for rec in self._store.recommendations.values()
                    if (cohort_id is None or rec.cohort_id == cohort_id)
                    and (state is None or rec.state == state)
                    and self._can_read(principal, rec)]

    def get(self, principal, recommendation_id):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        with self._store.lock:
            rec = self._store.recommendations.get(recommendation_id)
            if rec is None or not self._can_read(principal, rec):
                raise RecommendationError(404, "not_found")
            return self._project(rec)

    def _can_read(self, principal, rec):
        if rec.tenant_id != principal["tenant_id"]:
            return False
        own = principal.get("cohort_ids")
        if principal["role"] == "Trainer" and not (
                isinstance(own, (list, tuple)) and rec.cohort_id in own):
            return False
        return self._permit(principal, "R16", "R", {
            "tenant_id": rec.tenant_id, "program_id": rec.program_id,
            "cohort_id": rec.cohort_id,
        }) is True

    @staticmethod
    def _project(rec):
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
                "feedback_evidence": "no_feedback_evidence"}

    # -- feedback evidence (API-C-04) -------------------------------
    def link_feedback(self, principal, recommendation_id, body, *,
                      if_match, idempotency_key=None):
        principal = self._principal(principal)
        if principal["role"] != "MEOfficer" or self._feedback_command is None:
            raise RecommendationError(403, "forbidden")
        return self._feedback_command.link_feedback(
            principal, recommendation_id, body, if_match=if_match,
            idempotency_key=idempotency_key,
        )
