"""API-M-02/03/04 read-only calculation-run surface.

The binder supplies the current-session principal resolver, an R13
READ permit, a tenant/cohort-scoped run service, a secret proof key
and the M11 history-aware disclosure proof. Authorization is checked
against an explicit resource/action/scope object, and no run
existence, count or metadata is released before affirmative proof
bound to the exact projected payload. Unproved, cross-scope and
nonexistent detail/metrics requests receive the same denial.
"""

import copy
import hashlib
import hmac
import json
import re
from urllib.parse import parse_qs, unquote

from .dashboard import completeness_dashboard


_ROLES = {"OrgAdmin", "TrainingManager", "Trainer", "MEOfficer",
          "ExpertApprover"}
_RUN_STATES = {"current", "stale", "superseded"}
_VERSION_KEYS = {"roster", "definitions", "instrument", "target",
                 "skill"}
_EXCLUSION_CODES = {
    "EX-AMBIGUOUS-DECIMAL", "EX-APPLICABILITY-INVALID",
    "EX-APPLICABILITY-MISSING", "EX-ATTEMPT-TIE-SUSPENDED",
    "EX-CONFLICT-QUARANTINE", "EX-DUP-IDENTICAL",
    "EX-INVALID-RANGE", "EX-INVALID-VALUE", "EX-MISSING-POST",
    "EX-MISSING-PRE", "EX-NO-POLICY-MULTI-ATTEMPT",
    "EX-NOT-ELIGIBLE", "EX-OVERLAPPING-GROUPS",
    "EX-POST-VERSION-MISMATCH", "EX-PRE-INCOMPATIBLE",
    "EX-SKILL-COVERAGE",
}
_RESULT_STATUSES = {
    "OK", "NO_APPROVED_TARGET", "RAW_UNITS_ONLY",
    "BLOCKED_UNSUPPORTED_CLAIM", "INSUFFICIENT_EVIDENCE",
    "REJECTED", "DENIED", "INCOMPATIBLE_GROUPS",
}
_MESSAGES = {
    "unauthenticated": ("Unauthenticated", "غير مصادق"),
    "forbidden": ("Forbidden", "ممنوع"),
    "not_found": ("Not found", "غير موجود"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
}
_SAFE_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")


def _is_text(value):
    return isinstance(value, str) and bool(value) \
        and value == value.strip() and value.isprintable()


def _language(environ, query):
    values = query.get("language")
    if values is not None:
        if len(values) != 1 or values[0] not in ("ar", "en"):
            return None
        return values[0]
    header = environ.get("HTTP_ACCEPT_LANGUAGE", "")
    if not isinstance(header, str):
        return "en"
    for part in header.split(","):
        tag = part.split(";", 1)[0].strip().lower()
        if tag == "ar" or tag.startswith("ar-"):
            return "ar"
        if tag == "en" or tag.startswith("en-"):
            return "en"
    return "en"


def _valid_proof_key(proof_key):
    if not proof_key or not isinstance(proof_key, (str, bytes)):
        return False
    if isinstance(proof_key, str):
        try:
            proof_key.encode("utf-8")
        except UnicodeEncodeError:
            return False
    return True


def _digest(proof_key, payload):
    return hmac.new(
        str(proof_key).encode(),
        json.dumps(payload, sort_keys=True, ensure_ascii=False,
                   separators=(",", ":")).encode(),
        hashlib.sha256).hexdigest()


def _proved(disclosure_proof, proof_key, scope):
    if disclosure_proof is None \
            or not _valid_proof_key(proof_key):
        return False
    try:
        return disclosure_proof(scope) is True
    except Exception:
        return False


def _safe_reference(value):
    return _is_text(value) and _SAFE_REFERENCE.fullmatch(value) \
        and not _SHA256.fullmatch(value)


def _detail_projection(run):
    """Closed API-M-03 projection; None for a malformed run record."""
    if not isinstance(run, dict):
        return None
    detail = {key: copy.deepcopy(run.get(key))
              for key in ("id", "cohort_id", "skill_code", "state",
                          "result_status", "period")}
    if not _is_text(detail["id"]) \
            or not _is_text(detail["cohort_id"]) \
            or not _safe_reference(detail["skill_code"]) \
            or not isinstance(detail["state"], str) \
            or detail["state"] not in _RUN_STATES \
            or not isinstance(detail["result_status"], str) \
            or detail["result_status"] not in _RESULT_STATUSES \
            or not _is_text(detail["period"]):
        return None

    versions = run.get("versions")
    if not isinstance(versions, dict) \
            or not {"roster", "definitions", "instrument"} <= set(versions) \
            or not set(versions) <= _VERSION_KEYS \
            or not all(_safe_reference(value)
                       for value in versions.values()):
        return None
    detail["versions"] = copy.deepcopy(versions)

    source_refs = run.get("source_refs")
    if not isinstance(source_refs, (list, tuple)) \
            or not source_refs or len(source_refs) > 32 \
            or not all(_safe_reference(value) for value in source_refs):
        return None
    detail["source_refs"] = list(source_refs)

    exclusions = run.get("exclusions")
    if not isinstance(exclusions, dict) \
            or not set(exclusions) <= _EXCLUSION_CODES:
        return None
    projected_exclusions = {}
    for code, cell in exclusions.items():
        if cell == {"state": "withheld"}:
            projected_exclusions[code] = {"state": "withheld"}
        elif isinstance(cell, dict) and set(cell) == {"n", "state"} \
                and cell.get("state") == "available" \
                and isinstance(cell.get("n"), int) \
                and not isinstance(cell.get("n"), bool) \
                and cell["n"] >= 5:
            projected_exclusions[code] = {
                "n": cell["n"], "state": "available"}
        else:
            return None
    detail["exclusions"] = projected_exclusions
    return detail


def create_metrics_app(service, *, resolve_principal, permit,
                       proof_key=None, disclosure_proof=None):
    def respond(sr, status, payload, language="en"):
        sr(status, [("content-type", "application/json"),
                    ("cache-control", "no-store"),
                    ("content-language", language),
                    ("vary", "Accept-Language")])
        return [json.dumps(payload, ensure_ascii=False).encode()]

    def error(sr, status, code, language):
        en, ar = _MESSAGES[code]
        return respond(sr, status, {"error": {
            "code": code,
            "message": ar if language == "ar" else en}}, language)

    def permitted(principal, scope):
        try:
            return permit(copy.deepcopy(principal), "R13", "READ",
                          copy.deepcopy(scope)) is True
        except Exception:
            return False

    def list_withheld(sr, language):
        # Cursor validity, filter membership and malformed-record
        # presence are themselves protected metadata. Approval of a
        # generic withheld payload does not prove any of them, so
        # these paths never return a distinguishing error.
        return respond(
            sr, "200 OK",
            {"items": [], "next_cursor": None, "state": "withheld"},
            language)

    def app(environ, sr):
        if not isinstance(environ, dict):
            environ = {}
        query = parse_qs(environ.get("QUERY_STRING", ""),
                         keep_blank_values=True) \
            if isinstance(environ.get("QUERY_STRING", ""), str) else {}
        language = _language(environ, query)
        if language is None:
            return error(sr, "422 Unprocessable Entity",
                         "validation_failed", "en")
        if environ.get("REQUEST_METHOD") != "GET":
            return error(sr, "405 Method Not Allowed",
                         "method_not_allowed", language)
        try:
            principal = resolve_principal(environ)
        except Exception:
            principal = None
        if not isinstance(principal, dict) \
                or not _is_text(principal.get("user_id")) \
                or not _is_text(principal.get("tenant_id")) \
                or not isinstance(principal.get("role"), str) \
                or principal.get("role") not in _ROLES \
                or (principal.get("role") != "OrgAdmin"
                    and not _is_text(principal.get("cohort_id"))) \
                or (principal.get("cohort_id") is not None
                    and not _is_text(principal.get("cohort_id"))):
            return error(sr, "401 Unauthorized",
                         "unauthenticated", language)
        principal = copy.deepcopy(principal)

        path = environ.get("PATH_INFO", "")
        if not isinstance(path, str):
            path = ""

        if path == "/api/v1/calculation-runs":
            if not set(query) <= {"language", "state", "period",
                                  "limit", "cursor"}:
                return error(sr, "422 Unprocessable Entity",
                             "validation_failed", language)
            scope = {"tenant_id": principal["tenant_id"],
                     "cohort_id": principal.get("cohort_id"),
                     "run_id": None, "route": "API-M-02"}
            if not permitted(principal, scope):
                return error(sr, "403 Forbidden", "forbidden", language)

            state_filter = query.get("state", [None])[0]
            period_filter = query.get("period", [None])[0]
            if (state_filter is not None
                    and state_filter not in _RUN_STATES) \
                    or (period_filter is not None
                        and not _is_text(period_filter)) \
                    or any(len(query[key]) != 1 for key in query):
                return error(sr, "422 Unprocessable Entity",
                             "validation_failed", language)
            try:
                limit = int(query.get("limit", ["50"])[0])
            except (TypeError, ValueError):
                limit = 0
            if limit < 1 or limit > 100:
                return error(sr, "422 Unprocessable Entity",
                             "validation_failed", language)
            cursor = query.get("cursor", [None])[0]
            if cursor is not None and not _is_text(cursor):
                return error(sr, "422 Unprocessable Entity",
                             "validation_failed", language)

            try:
                runs = service.list_runs(copy.deepcopy(principal))
            except Exception:
                return list_withheld(sr, language)
            if not isinstance(runs, (list, tuple)):
                return list_withheld(sr, language)

            items = []
            seen_ids = set()
            for run in runs:
                if not isinstance(run, dict) \
                        or not _is_text(run.get("tenant_id")) \
                        or not _is_text(run.get("cohort_id")):
                    return list_withheld(sr, language)
                if run["tenant_id"] != principal["tenant_id"] \
                        or (principal.get("cohort_id")
                            and run["cohort_id"]
                            != principal["cohort_id"]):
                    continue
                detail = _detail_projection(run)
                if detail is None or detail["id"] in seen_ids:
                    return list_withheld(sr, language)
                seen_ids.add(detail["id"])
                if state_filter is not None \
                        and detail["state"] != state_filter:
                    continue
                if period_filter is not None \
                        and detail["period"] != period_filter:
                    continue
                items.append({key: detail[key] for key in (
                    "id", "cohort_id", "skill_code", "state",
                    "result_status", "period")})
            items.sort(key=lambda item: item["id"])

            start = 0
            if cursor is not None:
                positions = [index for index, item in enumerate(items)
                             if item["id"] == cursor]
                if len(positions) != 1:
                    return list_withheld(sr, language)
                start = positions[0] + 1
            page = items[start:start + limit]
            next_cursor = page[-1]["id"] \
                if start + limit < len(items) else None
            payload = {"items": page, "next_cursor": next_cursor}
            digest = (_digest(proof_key, payload)
                      if _valid_proof_key(proof_key) else None)
            if not _proved(
                    disclosure_proof, proof_key,
                    (principal["tenant_id"],
                     principal.get("cohort_id"),
                     "run-list", digest)):
                return respond(
                    sr, "200 OK",
                    {"items": [], "next_cursor": None,
                     "state": "withheld"}, language)
            return respond(sr, "200 OK", payload, language)

        match = re.fullmatch(
            r"/api/v1/calculation-runs/([^/]+)(/metrics)?", path)
        if match:
            if not set(query) <= {"language"} \
                    or any(len(query[key]) != 1 for key in query):
                return error(sr, "422 Unprocessable Entity",
                             "validation_failed", language)
            run_id = unquote(match.group(1))
            if not _is_text(run_id) or "/" in run_id \
                    or "\\" in run_id:
                return error(sr, "404 Not Found", "not_found", language)
            route = "API-M-04" if match.group(2) else "API-M-03"
            scope = {"tenant_id": principal["tenant_id"],
                     "cohort_id": principal.get("cohort_id"),
                     "run_id": run_id, "route": route}
            if not permitted(principal, scope):
                return error(sr, "403 Forbidden", "forbidden", language)
            try:
                run = copy.deepcopy(service.get_run(
                    copy.deepcopy(principal), run_id))
            except Exception:
                return error(sr, "404 Not Found", "not_found", language)
            if not isinstance(run, dict) \
                    or run.get("id") != run_id \
                    or run.get("tenant_id") != principal["tenant_id"] \
                    or not _is_text(run.get("cohort_id")) \
                    or (principal.get("cohort_id")
                        and run["cohort_id"] != principal["cohort_id"]):
                return error(sr, "404 Not Found", "not_found", language)
            actual_scope = dict(scope, cohort_id=run["cohort_id"])
            if not permitted(principal, actual_scope):
                return error(sr, "404 Not Found", "not_found", language)

            if match.group(2):
                detail = _detail_projection(run)
                denominators = run.get("denominators")
                if detail is None or not isinstance(denominators, dict):
                    return error(sr, "404 Not Found",
                                 "not_found", language)
                payload = completeness_dashboard(
                    copy.deepcopy(denominators),
                    tenant_id=run["tenant_id"],
                    cohort_id=run["cohort_id"], run_id=run_id,
                    proof_key=proof_key,
                    disclosure_proof=disclosure_proof,
                    language=language,
                    skill_code=detail["skill_code"],
                    period=detail["period"],
                    result_status=detail["result_status"],
                    temporal_state=detail["state"])
                if payload.get("state") == "withheld":
                    return error(sr, "404 Not Found",
                                 "not_found", language)
                return respond(sr, "200 OK", payload, language)

            detail = _detail_projection(run)
            if detail is None:
                return error(sr, "404 Not Found", "not_found", language)
            digest = (_digest(proof_key, detail)
                      if _valid_proof_key(proof_key) else None)
            if not _proved(
                    disclosure_proof, proof_key,
                    (principal["tenant_id"], run["cohort_id"], run_id,
                     "run-detail", digest)):
                return error(sr, "404 Not Found", "not_found", language)
            return respond(sr, "200 OK", detail, language)

        return error(sr, "404 Not Found", "not_found", language)

    return app
