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
from uuid import UUID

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
                      "limitations", "claim_type", "measurement_status",
                      "evidence_conflict", "instrument_equivalent"})
# Exact bilingual reference templates inherited from BL-006 fixtures.
# Institutional catalogue content remains gated by OD-20.
REFERENCE_TEMPLATES = frozenset({
    ("Consider additional practice sessions.", "يُنصح بجلسات تدريب إضافية."),
    ('Consider "practice".', "تدريب"),
})
MEASUREMENT_STATES = frozenset({"OK", "NO_APPROVED_TARGET", "RAW_UNITS_ONLY"})
TARGET_METRICS = frozenset({"attainment_pct", "mean_gap_pp", "evidence_coverage_pct"})
RAW_METRICS = frozenset({"improvement_raw", "pair_coverage_pct"})
DISCLOSURE_PROTECTIONS = frozenset({
    "floor_five", "complementary_suppression",
    "denominator_inference", "status_inference",
})


@dataclass(frozen=True)
class RecommendationDisclosureProof:
    """Current, history-aware M11 proof bound to a specific audience and response."""

    release_sha256: str
    history_sha256: str
    protections: frozenset[str]
    current: bool
    withheld: bool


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
    reason_code: str | None = None


@dataclass(frozen=True)
class RecommendationStatusEvent:
    recommendation_id: str
    actor_id: str
    to_state: str
    reason_code: str


class InMemoryRecommendationStore:
    """In-memory store for synthetic reference execution."""

    def __init__(self):
        self.rules = {}
        self.recommendations = {}
        self.idempotency = {}
        self._status_events = []
        self._run_sources = {}
        self.lock = threading.RLock()

    @property
    def status_events(self):
        with self.lock:
            return tuple(self._status_events)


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
    if isinstance(content, dict):
        pair = content.get("template_en"), content.get("template_ar")
        if all(isinstance(item, str) for item in pair) and pair in REFERENCE_TEMPLATES:
            return
    raise RecommendationError(422, "wording_not_permitted")


def recommendation_release_digest(audience, operation, scope, projection):
    return _sha({
        "audience": audience, "operation": operation,
        "scope": scope, "projection": projection,
    })


def _canonical_uuid(value):
    try:
        return str(UUID(value))
    except ValueError:
        # Non-UUID identifiers exist only in the standalone synthetic reference.
        return value


def _abstention_reason(run, content, evidence_complete, coverage):
    metric = content["metric"]
    if run["evidence_conflict"]:
        return "conflicting_evidence"
    if not run["instrument_equivalent"]:
        return "non_equivalent_instrument"
    if run["measurement_status"] == "NO_APPROVED_TARGET" and metric in TARGET_METRICS:
        return "no_approved_target"
    if run["measurement_status"] == "RAW_UNITS_ONLY" and metric not in RAW_METRICS:
        return "evidence_unavailable"
    if run["measurement_status"] != "RAW_UNITS_ONLY" and metric == "improvement_raw":
        return "evidence_unavailable"
    if not evidence_complete:
        return "evidence_incomplete"
    if coverage < _exact(content["coverage_threshold"]):
        return "insufficient_coverage"
    value = run["metrics"].get(metric)
    if value is None:
        return "evidence_unavailable"
    try:
        observed = _exact(value)
    except RecommendationError:
        return "evidence_incomplete"
    threshold = _exact(content["threshold"])
    matched = {"lt": observed < threshold, "lte": observed <= threshold,
               "gt": observed > threshold, "gte": observed >= threshold}
    if not matched[content["operator"]]:
        return "no_match"
    if f"exclude_cohort:{run['cohort_id']}" in content["exceptions"]:
        return "exception_applies"
    return {"abstain": "rule_abstain", "evidence_request": "evidence_requested",
            "training_action": None}[content["output_type"]]


class RecommendationService:
    def __init__(self, store, *, permit, record_event, run_loader=None,
                 feedback_command=None, prove_release=None):
        self._store = store
        self._permit = permit
        self._record = record_event
        self._run_loader = run_loader
        self._feedback_command = feedback_command
        self._prove_release = prove_release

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
                return self._generation_rejection(principal, run, 409, "run_not_current")
            if set(run) != RUN_KEYS or run["privacy_level"] != "L2" \
                    or run["claim_type"] != "descriptive" \
                    or not isinstance(run["measurement_status"], str) \
                    or run["measurement_status"] not in MEASUREMENT_STATES \
                    or type(run["evidence_conflict"]) is not bool \
                    or type(run["instrument_equivalent"]) is not bool:
                return self._generation_rejection(principal, run, 422, "evidence_incomplete")
            manifest = run["manifest_sha256"]
            if not isinstance(manifest, str) or len(manifest) != 64 \
                    or any(c not in "0123456789abcdef" for c in manifest):
                return self._generation_rejection(principal, run, 422, "evidence_incomplete")
            run_scope = (run["program_id"], run["cohort_id"], manifest)
            try:
                run = copy.deepcopy(run)
                source_sha256 = _sha(run)
            except (TypeError, ValueError, RecursionError):
                return self._generation_rejection(principal, run, 422, "evidence_incomplete")
            run_key = (principal["tenant_id"], run["run_id"])
            bound_source = self._store._run_sources.get(run_key)
            if bound_source is not None and bound_source != (run_scope, source_sha256):
                return self._generation_rejection(principal, run, 409, "run_changed")
            if replay is not None:
                if replay[1] != run_scope or replay[2] != source_sha256:
                    return self._generation_rejection(principal, run, 409, "run_changed")
                return self._project_generation(principal, run, replay[3])
            rules = {}
            for rule in sorted(self._store.rules.values(), key=lambda r: r.version):
                if rule.tenant_id == principal["tenant_id"] and rule.state == "approved":
                    rules[rule.content["rule_code"]] = rule
            drafts, abstentions, created, status_events = [], [], {}, []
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
                abstentions.append({"reason_code": "no_match"})
            for code, rule in sorted(rules.items()):
                content = rule.content
                if rule.content_sha256 != _sha({"content": content, "version": rule.version}):
                    raise RecommendationError(409, "rule_snapshot_invalid")
                _check_wording(content)
                reason = _abstention_reason(run, content, evidence_complete, coverage)
                if reason is not None:
                    abstention = self._abstain(run, rule, reason)
                    if abstention.id not in self._store.recommendations:
                        created[abstention.id] = abstention
                        status_events.append(RecommendationStatusEvent(
                            abstention.id, principal["user_id"], "abstained", reason))
                    abstentions.append({"rule_code": code, **self._project(abstention)})
                    continue
                value = run["metrics"][content["metric"]]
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
                if not self._safe_to_project(existing):
                    raise RecommendationError(409, "rule_snapshot_invalid")
                drafts.append(self._project(existing))
            result = {"drafts": drafts, "abstentions": abstentions}
            self._store.recommendations.update(created)
            self._store._status_events.extend(status_events)
            self._store._run_sources[run_key] = (run_scope, source_sha256)
            self._store.idempotency[key] = (
                dict(request), run_scope, source_sha256, copy.deepcopy(result),
            )

            def rollback():
                for recommendation_id in created:
                    del self._store.recommendations[recommendation_id]
                if status_events:
                    del self._store._status_events[-len(status_events):]
                if bound_source is None:
                    del self._store._run_sources[run_key]
                del self._store.idempotency[key]
            self._audit(
                {"action": "rec.generated" if drafts else "rec.abstained",
                 "actor_id": principal["user_id"],
                 "run_id": run["run_id"],
                 "draft_ids": [draft["id"] for draft in drafts],
                 "abstentions": copy.deepcopy(abstentions)}, rollback)
            return self._project_generation(principal, run, result)

    @staticmethod
    def _abstain(run, rule, reason):
        evidence = {
            "run_id": run["run_id"], "manifest_sha256": run["manifest_sha256"],
            "rule_version_id": rule.id, "rule_version": rule.version,
            "rule_content_sha256": rule.content_sha256, "claim_type": "descriptive",
        }
        identity = ":".join((
            "abstention", "v1", _canonical_uuid(run["tenant_id"]),
            _canonical_uuid(run["program_id"]), _canonical_uuid(run["cohort_id"]),
            _canonical_uuid(run["run_id"]), _canonical_uuid(rule.id),
            run["manifest_sha256"], rule.content_sha256, reason,
        ))
        digest = hashlib.sha256(identity.encode()).hexdigest()
        return Recommendation(
            id=digest[:32], tenant_id=run["tenant_id"], program_id=run["program_id"],
            cohort_id=run["cohort_id"], rule_id=rule.id, run_id=run["run_id"],
            draft_sha256=digest, evidence=evidence, state="abstained", reason_code=reason,
        )

    def _generation_rejection(self, principal, run, status, code):
        scope = {key: run[key] for key in ("program_id", "cohort_id", "run_id")}
        if self._can_release(principal, "API-C-01", scope, {"error": code, "status": status}):
            raise RecommendationError(status, code)
        return {"state": "withheld"}

    def _project_generation(self, principal, run, result):
        scope = {key: run[key] for key in ("program_id", "cohort_id", "run_id")}
        if self._can_release(principal, "API-C-01", scope, result):
            return copy.deepcopy(result)
        return {"state": "withheld"}

    def _can_release(self, principal, operation, scope, candidate):
        if self._prove_release is None:
            return False
        audience = {key: principal[key] for key in ("tenant_id", "user_id", "role")}
        try:
            digest = recommendation_release_digest(audience, operation, scope, candidate)
            proof = self._prove_release(
                copy.deepcopy(principal), operation, dict(scope), copy.deepcopy(candidate))
        except Exception:
            return False
        return (
            isinstance(proof, RecommendationDisclosureProof)
            and proof.release_sha256 == digest
            and proof.current is True and proof.withheld is False
            and isinstance(proof.history_sha256, str)
            and re.fullmatch(r"[0-9a-f]{64}", proof.history_sha256) is not None
            and isinstance(proof.protections, frozenset)
            and DISCLOSURE_PROTECTIONS <= proof.protections
        )

    def list_recommendations(self, principal, *, cohort_id=None,
                             state=None, assigned_to=None):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        if assigned_to is not None:
            if assigned_to != "me":
                raise RecommendationError(422, "invalid_request")
            # No authoritative current-assignment reader is composed.
            return []
        with self._store.lock:
            items = [
                self._project(rec) for rec in self._store.recommendations.values()
                if (cohort_id is None or rec.cohort_id == cohort_id)
                and (state is None or rec.state == state)
                and self._can_read(principal, rec) and self._safe_to_project(rec)
            ]
            scope = {"cohort_id": cohort_id, "state": state}
            return items if self._can_release(principal, "API-C-02", scope, items) else []

    def get(self, principal, recommendation_id):
        principal = self._principal(principal)
        self._require(principal, "R16", "R")
        with self._store.lock:
            rec = self._store.recommendations.get(recommendation_id)
            if rec is None or not self._can_read(principal, rec) or not self._safe_to_project(rec):
                raise RecommendationError(404, "not_found")
            item = self._project(rec)
            scope = {"recommendation_id": rec.id, "program_id": rec.program_id,
                     "cohort_id": rec.cohort_id}
            if not self._can_release(principal, "API-C-03", scope, item):
                raise RecommendationError(404, "not_found")
            return item

    @staticmethod
    def _safe_to_project(rec):
        if rec.state == "abstained":
            return True
        try:
            _check_wording(rec.evidence)
        except RecommendationError:
            return False
        return rec.draft_sha256 == _sha({
            "tenant": rec.tenant_id, "program": rec.program_id,
            "cohort": rec.cohort_id, "evidence": rec.evidence,
        })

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
        if rec.state == "abstained":
            return {"id": rec.id, "state": rec.state, "version": rec.version,
                    "draft_sha256": rec.draft_sha256, "reason_code": rec.reason_code,
                    "claim_type": "descriptive"}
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
