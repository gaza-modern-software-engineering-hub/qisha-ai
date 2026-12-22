"""S2-BL-011 decision-loop/cohort report projection.

The binder supplies the frozen run/loop source, R22 permit, M11
history-aware disclosure proof, audit recorder and released-cell
ledger recorder.  Every person-derived field in the candidate report
is bound into an HMAC digest for the history proof; unproved traces
and rows are omitted, known tiny rows are exactly withheld, and no
raw hash, source path or export surface is produced in S2.
"""

import copy
import hashlib
import hmac
import json
import re
import secrets
import uuid

from qisha.modules.m06.ports import completeness_dashboard


_ROLES = {"OrgAdmin", "TrainingManager", "Trainer", "MEOfficer",
          "ExpertApprover"}
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SHA = re.compile(r"[0-9a-fA-F]{64}\Z")
# AC-274/NFR-021: secret-shaped values must not appear in report
# projections or rendered exports.  The pattern lives in m11
# because module boundaries forbid importing m14's scanner here;
# matched values are never echoed in errors or audit events.
SECRET_PATTERN = re.compile(
    r"(?i)(password|passwd|secret|api[_-]?key|access[_-]?token|"
    r"token\s*[:=]|bearer\s|-----BEGIN|eyJ[A-Za-z0-9_-]{8,}\.|"
    r"AKIA[0-9A-Z]{16}|(?:postgres|mysql)://[^\s]+:[^\s]+@|"
    r"ghp_[A-Za-z0-9]{20,}|authorization:\s*basic\s|"
    r"private[_-]?key\s*[:=])")
_EXCLUSIONS = {
    "EX-AMBIGUOUS-DECIMAL", "EX-APPLICABILITY-INVALID",
    "EX-APPLICABILITY-MISSING", "EX-ATTEMPT-TIE-SUSPENDED",
    "EX-CONFLICT-QUARANTINE", "EX-DUP-IDENTICAL",
    "EX-INVALID-RANGE", "EX-INVALID-VALUE", "EX-MISSING-POST",
    "EX-MISSING-PRE", "EX-NO-POLICY-MULTI-ATTEMPT",
    "EX-NOT-ELIGIBLE", "EX-OVERLAPPING-GROUPS",
    "EX-POST-VERSION-MISMATCH", "EX-PRE-INCOMPATIBLE",
    "EX-SKILL-COVERAGE",
}


class ReportError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _text(value):
    return isinstance(value, str) and bool(value) \
        and value == value.strip() and value.isprintable()


def _safe(value):
    return _text(value) and _SAFE.fullmatch(value) \
        and not _SHA.fullmatch(value)


def contains_secret(value):
    if isinstance(value, str):
        return bool(SECRET_PATTERN.search(value))
    if isinstance(value, dict):
        return any(contains_secret(key) or contains_secret(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(contains_secret(item) for item in value)
    return False


def _valid_key(key):
    if not key or not isinstance(key, (str, bytes)):
        return False
    if isinstance(key, str):
        try:
            key.encode()
        except UnicodeEncodeError:
            return False
    return True


def _digest(key, payload):
    return hmac.new(
        str(key).encode(),
        json.dumps(payload, sort_keys=True, ensure_ascii=False,
                   separators=(",", ":")).encode(),
        hashlib.sha256).hexdigest()


class ReportService:
    def __init__(self, source, *, permit=None, proof_key=None,
                 disclosure_proof=None, commit_report=None,
                 commit_reproduction=None):
        self.source = source
        self.permit = permit
        self.proof_key = proof_key
        self.disclosure_proof = disclosure_proof
        self.commit_report = commit_report
        self.commit_reproduction = commit_reproduction
        self.reports = {}
        self.idempotency = {}
        self.reproductions = {}

    def _permit(self, principal, resource, action, scope):
        try:
            return self.permit(copy.deepcopy(principal), resource,
                               action, copy.deepcopy(scope)) is True
        except Exception:
            return False

    def _proved(self, scope):
        if not _valid_key(self.proof_key) \
                or not callable(self.disclosure_proof):
            return False
        try:
            return self.disclosure_proof(scope) is True
        except Exception:
            return False

    def _principal(self, principal, *, create=False):
        if not isinstance(principal, dict) \
                or not _text(principal.get("user_id")) \
                or not _text(principal.get("tenant_id")) \
                or not isinstance(principal.get("role"), str) \
                or principal.get("role") not in _ROLES \
                or (principal["role"] != "OrgAdmin"
                    and not _text(principal.get("cohort_id"))):
            raise ReportError(401, "unauthenticated")
        if create and principal["role"] not in {
                "TrainingManager", "MEOfficer"}:
            raise ReportError(403, "forbidden")
        return copy.deepcopy(principal)

    def _trace(self, raw, *, tenant_id, cohort_id, loop_id):
        if not isinstance(raw, dict) \
                or raw.get("tenant_id") != tenant_id \
                or raw.get("cohort_id") != cohort_id \
                or raw.get("loop_id") != loop_id:
            raise ReportError(422, "validation_failed")
        try:
            draft_id = str(uuid.UUID(str(raw.get("draft_id"))))
        except (ValueError, AttributeError, TypeError):
            raise ReportError(422, "validation_failed") from None
        state = raw.get("state")
        if state not in {"pending_review", "pending_reviewer",
                         "accepted", "modified",
                         "rejected", "needs_re_review", "closed"}:
            raise ReportError(422, "validation_failed")
        trace = {"draft_id": draft_id, "state": state}
        if state in {"pending_review", "pending_reviewer"}:
            if any(raw.get(key) is not None for key in (
                    "decision_id", "action_id", "follow_up_id",
                    "follow_up_label")):
                raise ReportError(422, "validation_failed")
            return trace
        decision = raw.get("decision_id")
        try:
            decision_id = str(uuid.UUID(str(decision)))
        except (ValueError, AttributeError, TypeError):
            raise ReportError(422, "validation_failed") from None
        trace["decision_id"] = decision_id
        if state == "rejected":
            if raw.get("action_id") is not None \
                    or raw.get("follow_up_id") is not None \
                    or raw.get("follow_up_label") is not None:
                raise ReportError(422, "validation_failed")
            return trace
        if state in {"accepted", "modified", "closed"}:
            action = raw.get("action_id")
            if action is not None:
                if not _safe(action):
                    raise ReportError(422, "validation_failed")
                trace["action_id"] = action
                follow = raw.get("follow_up_id")
                label = raw.get("follow_up_label")
                if follow is not None or label is not None:
                    if not _safe(follow) or label not in {
                            "descriptive", "inconclusive", "no_data"}:
                        raise ReportError(422, "validation_failed")
                    trace["follow_up_id"] = follow
                    trace["follow_up_label"] = label
            elif raw.get("follow_up_id") is not None \
                    or raw.get("follow_up_label") is not None:
                raise ReportError(422, "validation_failed")
        return trace

    def _candidate(self, principal, request, source):
        if not isinstance(source, dict) \
                or source.get("tenant_id") != principal["tenant_id"] \
                or not _text(source.get("cohort_id")) \
                or (principal.get("cohort_id")
                    and source["cohort_id"] != principal["cohort_id"]) \
                or source.get("calculation_run_id") \
                != request["calculation_run_id"]:
            raise ReportError(404, "not_found")
        if source.get("temporal_state") != "current":
            raise ReportError(409, "conflict")
        versions = source.get("versions")
        source_refs = source.get("source_refs")
        exclusions = source.get("exclusions")
        if not _safe(source.get("skill_code")) \
                or not _safe(source.get("period")) \
                or not _safe(source.get("history_epoch")) \
                or source.get("result_status") not in {
                    "OK", "NO_APPROVED_TARGET", "RAW_UNITS_ONLY"} \
                or not isinstance(versions, dict) \
                or not {"roster", "definitions", "instrument"} \
                <= set(versions) \
                or not set(versions) <= {
                    "roster", "definitions", "instrument",
                    "target", "skill"} \
                or not all(_safe(value) for value in versions.values()) \
                or not isinstance(source_refs, (list, tuple)) \
                or not source_refs or len(source_refs) > 32 \
                or not all(_safe(value) for value in source_refs) \
                or not isinstance(exclusions, dict) \
                or not set(exclusions) <= _EXCLUSIONS:
            raise ReportError(422, "validation_failed")
        projected_exclusions = {}
        for code, cell in exclusions.items():
            if cell == {"state": "withheld"}:
                projected_exclusions[code] = {"state": "withheld"}
            elif isinstance(cell, dict) \
                    and set(cell) == {"n", "state"} \
                    and cell.get("state") == "available" \
                    and type(cell.get("n")) is int and cell["n"] >= 5:
                projected_exclusions[code] = {
                    "n": cell["n"], "state": "available"}
            else:
                raise ReportError(422, "validation_failed")

        dashboard = completeness_dashboard(
            copy.deepcopy(source.get("denominators")),
            tenant_id=principal["tenant_id"],
            cohort_id=source["cohort_id"],
            run_id=request["calculation_run_id"],
            proof_key=self.proof_key,
            disclosure_proof=lambda scope: True,
            language=request["language"],
            skill_code=source["skill_code"], period=source["period"],
            result_status=source["result_status"],
            temporal_state="current")
        if dashboard.get("state") == "withheld":
            return {"state": "withheld"}

        rows = []
        raw_rows = source.get("rows", [])
        if not isinstance(raw_rows, (list, tuple)):
            raise ReportError(422, "validation_failed")
        seen_rows = set()
        for raw in raw_rows:
            if not isinstance(raw, dict) or not _safe(raw.get("row_id")) \
                    or raw["row_id"] in seen_rows \
                    or raw.get("tenant_id") != principal["tenant_id"] \
                    or raw.get("cohort_id") != source["cohort_id"]:
                raise ReportError(422, "validation_failed")
            seen_rows.add(raw["row_id"])
            row_dash = completeness_dashboard(
                copy.deepcopy(raw.get("denominators")),
                tenant_id=principal["tenant_id"],
                cohort_id=source["cohort_id"],
                run_id=request["calculation_run_id"],
                proof_key=self.proof_key,
                disclosure_proof=lambda scope: True,
                language=request["language"],
                skill_code=source["skill_code"],
                period=source["period"],
                result_status=raw.get("result_status", "OK"),
                temporal_state="current")
            if row_dash.get("state") == "withheld":
                if raw.get("known_slot") is True:
                    rows.append({"state": "withheld"})
                continue
            row = {"row_id": raw["row_id"],
                   "denominators": row_dash["denominators"],
                   "metrics": row_dash["metrics"]}
            digest = _digest(self.proof_key, row) \
                if _valid_key(self.proof_key) else None
            if self._proved((
                    principal["tenant_id"], source["cohort_id"],
                    request["calculation_run_id"], "report-row",
                    digest)):
                rows.append(row)
            elif raw.get("known_slot") is True:
                rows.append({"state": "withheld"})

        candidate = {
            "state": dashboard["state"],
            "data_label": "SYNTHETIC L2",
            "report_type": request["report_type"],
            "context": dashboard["context"],
            "versions": copy.deepcopy(versions),
            "source_refs": list(source_refs),
            "denominators": dashboard["denominators"],
            "metrics": dashboard["metrics"],
            "exclusions": projected_exclusions
            if dashboard["state"] != "unavailable" else {
                code: {"state": "withheld"}
                for code in projected_exclusions},
            "labels": dashboard["labels"],
            "rows": rows if dashboard["state"] != "unavailable"
            else [],
        }
        if request["report_type"] == "decision_loop":
            raw_traces = source.get("decision_traces")
            if not isinstance(raw_traces, (list, tuple)):
                raise ReportError(422, "validation_failed")
            by_draft = {}
            decision_owner = {}
            for raw in raw_traces:
                trace = self._trace(
                    raw, tenant_id=principal["tenant_id"],
                    cohort_id=source["cohort_id"],
                    loop_id=request["loop_id"])
                previous = by_draft.get(trace["draft_id"])
                if previous is not None and previous != trace:
                    raise ReportError(409, "conflict")
                by_draft[trace["draft_id"]] = trace
                decision = trace.get("decision_id")
                if decision is not None:
                    owner = decision_owner.get(decision)
                    if owner is not None and owner != trace["draft_id"]:
                        raise ReportError(409, "conflict")
                    decision_owner[decision] = trace["draft_id"]
            traces = []
            for draft_id in sorted(by_draft):
                trace = by_draft[draft_id]
                digest = _digest(self.proof_key, trace) \
                    if _valid_key(self.proof_key) else None
                if self._proved((
                        principal["tenant_id"], source["cohort_id"],
                        request["loop_id"], "decision-trace", digest)):
                    traces.append(trace)
            if traces and dashboard["state"] != "unavailable":
                candidate["decision_traces"] = traces
        elif source.get("decision_traces"):
            raise ReportError(422, "validation_failed")
        if contains_secret(candidate):
            raise ReportError(422, "validation_failed")
        return candidate

    def create(self, principal, request, *, idempotency_key=None):
        principal = self._principal(principal, create=True)
        if not isinstance(request, dict) \
                or set(request) not in (
                    {"report_type", "calculation_run_id", "language"},
                    {"report_type", "calculation_run_id", "loop_id",
                     "language"}) \
                or request.get("report_type") not in {
                    "decision_loop", "cohort"} \
                or not _safe(request.get("calculation_run_id")) \
                or request.get("language") not in {"ar", "en"} \
                or (request["report_type"] == "decision_loop"
                    and not _safe(request.get("loop_id"))) \
                or (request["report_type"] == "cohort"
                    and "loop_id" in request) \
                or not _text(idempotency_key):
            raise ReportError(422, "validation_failed")
        request = copy.deepcopy(request)
        idem = (principal["tenant_id"], principal["user_id"],
                idempotency_key)
        fingerprint = _digest("idempotency", request)
        if idem in self.idempotency:
            old_fingerprint, report_id = self.idempotency[idem]
            if old_fingerprint != fingerprint:
                raise ReportError(409, "conflict")
            record = self.reports[report_id]
            scope = {"tenant_id": principal["tenant_id"],
                     "cohort_id": record["cohort_id"],
                     "calculation_run_id":
                         request["calculation_run_id"],
                     "loop_id": request.get("loop_id"),
                     "route": "API-RP-01"}
            if not self._permit(principal, "R22", "CREATE", scope):
                raise ReportError(403, "forbidden")
            visible = self._visible(principal, record)
            if visible is None:
                return {"id": report_id, "state": "withheld"}
            return visible
        scope = {"tenant_id": principal["tenant_id"],
                 "cohort_id": principal.get("cohort_id"),
                 "calculation_run_id": request["calculation_run_id"],
                 "loop_id": request.get("loop_id"),
                 "route": "API-RP-01"}
        if not self._permit(principal, "R22", "CREATE", scope):
            raise ReportError(403, "forbidden")
        try:
            source = copy.deepcopy(self.source.load_report_source(
                copy.deepcopy(principal), copy.deepcopy(request)))
        except ReportError:
            raise
        except Exception:
            raise ReportError(503, "unavailable") from None
        # Actual cohort recheck before candidate/proof.
        if isinstance(source, dict) and _text(source.get("cohort_id")):
            actual = dict(scope, cohort_id=source["cohort_id"])
            if not self._permit(principal, "R22", "CREATE", actual):
                raise ReportError(404, "not_found")
        candidate = self._candidate(principal, request, source)
        report_id = "report-" + secrets.token_hex(16)
        if candidate.get("state") == "withheld":
            projection = {"id": report_id, "state": "withheld"}
        else:
            digest = _digest(self.proof_key, candidate) \
                if _valid_key(self.proof_key) else None
            if not self._proved((
                    principal["tenant_id"], source["cohort_id"],
                    request["calculation_run_id"], "report",
                    source["history_epoch"], digest)):
                projection = {"id": report_id, "state": "withheld"}
            else:
                projection = {"id": report_id, **candidate}
        record = {
            "id": report_id, "tenant_id": principal["tenant_id"],
            "cohort_id": source.get("cohort_id")
            if isinstance(source, dict) else principal.get("cohort_id"),
            "report_type": request["report_type"],
            "program_id": source.get("program_id")
            if isinstance(source, dict)
            and _safe(source.get("program_id")) else None,
            "group_id": source.get("group_id")
            if isinstance(source, dict)
            and _safe(source.get("group_id")) else None,
            "language": request["language"],
            "creator_id": principal["user_id"],
            "calculation_run_id": request["calculation_run_id"],
            "loop_id": request.get("loop_id"),
            "idempotency_key": idempotency_key,
            "request_fingerprint": fingerprint,
            "history_epoch": source.get("history_epoch")
            if isinstance(source, dict) else None,
            "projection_digest": _digest(self.proof_key, projection)
            if _valid_key(self.proof_key) else None,
            "projection": copy.deepcopy(projection),
        }
        # P10: one binder transaction commits audit, ledger,
        # snapshot and idempotency; failure leaves no success event.
        event = {
            "action": "report.generated",
            "tenant_id": principal["tenant_id"],
            "actor_id": principal["user_id"],
            "report_id": report_id,
            "state": projection["state"],
        }
        ledger_entry = None
        if projection["state"] != "withheld":
            ledger_entry = {
                "tenant_id": principal["tenant_id"],
                "cohort_id": record["cohort_id"],
                "report_id": report_id,
                "semantic_cell": "report-projection",
                "history_epoch": source["history_epoch"],
                "projection_digest": _digest(
                    self.proof_key, projection),
            }
        try:
            if not callable(self.commit_report):
                raise ReportError(503, "unavailable")
            self.commit_report(copy.deepcopy(record),
                               copy.deepcopy(event),
                               copy.deepcopy(ledger_entry))
        except ReportError:
            raise
        except Exception:
            raise ReportError(503, "unavailable") from None
        self.reports[report_id] = record
        self.idempotency[idem] = (fingerprint, report_id)
        return copy.deepcopy(projection)

    def _visible(self, principal, record):
        if record["tenant_id"] != principal["tenant_id"] \
                or (principal.get("cohort_id")
                    and record["cohort_id"] != principal["cohort_id"]):
            return None
        scope = {"tenant_id": principal["tenant_id"],
                 "cohort_id": record["cohort_id"],
                 "report_id": record["id"], "route": "API-RP-03"}
        if not self._permit(principal, "R22", "READ", scope):
            return None
        projection = copy.deepcopy(record["projection"])
        if principal["role"] == "OrgAdmin":
            projection.pop("decision_traces", None)
        if contains_secret(projection):
            return None
        if projection.get("state") == "withheld":
            if principal["user_id"] == record.get("creator_id"):
                return projection
            digest = _digest(self.proof_key, projection) \
                if _valid_key(self.proof_key) else None
            if self._proved((
                    principal["tenant_id"], record["cohort_id"],
                    record["id"], "report-existence", digest)):
                return projection
            return None
        digest = _digest(self.proof_key, projection) \
            if _valid_key(self.proof_key) else None
        if not self._proved((
                principal["tenant_id"], record["cohort_id"],
                record["id"], "report-read", digest)):
            return None
        return projection

    def list_reports(self, principal, *, limit=50, cursor=None):
        principal = self._principal(principal)
        scope = {"tenant_id": principal["tenant_id"],
                 "cohort_id": principal.get("cohort_id"),
                 "route": "API-RP-02"}
        if not self._permit(principal, "R22", "READ", scope):
            raise ReportError(403, "forbidden")
        items = []
        for record in self.reports.values():
            projection = self._visible(principal, record)
            if projection is None:
                continue
            if projection.get("state") == "withheld":
                items.append({"id": record["id"],
                              "state": "withheld"})
            else:
                items.append({
                    "id": record["id"], "state": projection["state"],
                    "report_type": projection["report_type"],
                    "period": projection["context"]["period"],
                })
        items.sort(key=lambda item: item["id"])
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ReportError(422, "validation_failed")
        start = 0
        if cursor is not None:
            positions = [index for index, item in enumerate(items)
                         if item["id"] == cursor]
            if len(positions) != 1:
                return {"items": [], "next_cursor": None,
                        "state": "withheld"}
            start = positions[0] + 1
        page = items[start:start + limit]
        next_cursor = page[-1]["id"] \
            if start + limit < len(items) else None
        return {"items": page, "next_cursor": next_cursor}

    def validate_principal(self, principal):
        return self._principal(principal)

    def permit_decision(self, principal, resource, action, scope):
        return self._permit(principal, resource, action, scope)

    def visible_snapshot(self, principal, report_id):
        """(record, projection) copies iff currently visible/proved."""
        record = self.reports.get(report_id)
        if record is None:
            return None
        projection = self._visible(principal, record)
        if projection is None:
            return None
        return copy.deepcopy(record), projection

    def get_report(self, principal, report_id):
        principal = self._principal(principal)
        record = self.reports.get(report_id)
        if record is None:
            raise ReportError(404, "not_found")
        projection = self._visible(principal, record)
        if projection is None:
            raise ReportError(404, "not_found")
        return projection

    def reproduce(self, principal, run_id, *, idempotency_key=None):
        principal = self._principal(principal)
        if principal["role"] != "MEOfficer":
            raise ReportError(403, "forbidden")
        if not _safe(run_id) or contains_secret(run_id) \
                or not _text(idempotency_key):
            raise ReportError(422, "validation_failed")
        idem = (principal["tenant_id"], principal["user_id"],
                idempotency_key)
        if idem in self.reproductions:
            old_run, job = self.reproductions[idem]
            if old_run != run_id:
                raise ReportError(409, "conflict")
            scope = {"tenant_id": principal["tenant_id"],
                     "cohort_id": principal.get("cohort_id"),
                     "calculation_run_id": run_id,
                     "route": "API-M-07"}
            if not self._permit(principal, "R13", "READ", scope):
                raise ReportError(403, "forbidden")
            return copy.deepcopy(job)
        scope = {"tenant_id": principal["tenant_id"],
                 "cohort_id": principal.get("cohort_id"),
                 "calculation_run_id": run_id, "route": "API-M-07"}
        if not self._permit(principal, "R13", "READ", scope):
            raise ReportError(403, "forbidden")
        try:
            outcome = copy.deepcopy(self.source.reproduce_run(
                copy.deepcopy(principal), run_id))
        except Exception:
            raise ReportError(503, "unavailable") from None
        if not isinstance(outcome, dict) \
                or outcome.get("tenant_id") != principal["tenant_id"] \
                or outcome.get("cohort_id") != principal.get("cohort_id") \
                or type(outcome.get("match")) is not bool \
                or outcome.get("state") not in {
                    "current", "stale", "superseded", "mismatch"}:
            raise ReportError(409, "conflict")
        reproduced = outcome["match"] \
            and outcome["state"] == "current"
        job = {"id": "job-" + secrets.token_hex(16),
               "calculation_run_id": run_id,
               "match": reproduced,
               "state": "succeeded" if reproduced else "blocked",
               "publication_blocked": not reproduced}
        event = {
            "action": "calc.reproduced",
            "tenant_id": principal["tenant_id"],
            "actor_id": principal["user_id"],
            "calculation_run_id": run_id,
            "match": reproduced,
        }
        try:
            if not callable(self.commit_reproduction):
                raise ReportError(503, "unavailable")
            self.commit_reproduction(
                copy.deepcopy(event), copy.deepcopy(job),
                not reproduced,
                {"tenant_id": principal["tenant_id"],
                 "user_id": principal["user_id"],
                 "calculation_run_id": run_id,
                 "idempotency_key": idempotency_key})
        except ReportError:
            raise
        except Exception:
            raise ReportError(503, "unavailable") from None
        self.reproductions[idem] = (run_id, copy.deepcopy(job))
        return job
