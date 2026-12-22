"""S2-BL-012 private program-scoped Skill Evidence Passport.

Derived projection only: seven independent dimensions, attendance and
completion always unassessed until an approved source exists, no
certificate, no download/share/public link, no cross-program linking.
"""
import copy
import re

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")
DIMENSIONS = (
    "attendance", "completion", "learning_improvement",
    "threshold_attainment", "evidence_sufficiency",
    "reviewed_practical_competency", "institutional_certification")
_STATES = {
    "attendance": {"unassessed"},
    "completion": {"unassessed"},
    "learning_improvement": {"available", "unavailable"},
    "threshold_attainment": {"attained", "not_attained", "unavailable"},
    "evidence_sufficiency": {
        "sufficient", "partial", "self_reported", "insufficient",
        "unassessed"},
    "reviewed_practical_competency": {
        "reviewed_met", "reviewed_not_met", "pending_review",
        "unassessed"},
    "institutional_certification": {"external_not_recorded"},
}
_NOTICE = {
    "en": "This record is not a certificate; certificates are issued "
          "by the institution outside QISHA.",
    "ar": "هذا السجل ليس شهادة؛ الشهادات تصدرها المؤسسة خارج QISHA.",
}
_ROLES = {"OrgAdmin", "TrainingManager", "Trainer", "MEOfficer",
          "ExpertApprover", "Trainee"}


class PassportError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _safe(value):
    return isinstance(value, str) and bool(_SAFE.match(value)) \
        and not _SHA.match(value)


class PassportService:
    def __init__(self, source, *, permit=None, record_event=None):
        self.source = source
        self.permit = permit
        self.record_event = record_event

    def _principal(self, principal):
        if not isinstance(principal, dict) \
                or not _safe(principal.get("user_id")) \
                or not _safe(principal.get("tenant_id")) \
                or not isinstance(principal.get("role"), str) \
                or principal["role"] not in _ROLES:
            raise PassportError(401, "unauthenticated")
        return copy.deepcopy(principal)

    def _permit(self, principal, scope):
        try:
            allowed = callable(self.permit) and self.permit(
                copy.deepcopy(principal),
                {"resource": "R20", "action": "READ",
                 "scope": copy.deepcopy(scope)}) is True
        except Exception:
            allowed = False
        if not allowed:
            raise PassportError(403, "forbidden")

    def _project(self, principal, raw, language, summary=False):
        if not isinstance(raw, dict) \
                or raw.get("tenant_id") != principal["tenant_id"] \
                or not _safe(raw.get("program_id")) \
                or not _safe(raw.get("trainee_in_program_id")) \
                or not _safe(raw.get("pseudonym")) \
                or not isinstance(raw.get("skills"), list) \
                or not raw["skills"]:
            raise PassportError(404, "not_found")
        skills = []
        seen = set()
        for skill in raw["skills"]:
            if not isinstance(skill, dict) \
                    or not _safe(skill.get("skill_code")) \
                    or not _safe(skill.get("skill_version")) \
                    or skill["skill_code"] in seen \
                    or not isinstance(skill.get("dimensions"), dict) \
                    or set(skill["dimensions"]) != set(DIMENSIONS):
                raise PassportError(422, "validation_failed")
            seen.add(skill["skill_code"])
            dims = {}
            for name in DIMENSIONS:
                cell = skill["dimensions"][name]
                if not isinstance(cell, dict) \
                        or (name not in {"attendance", "completion",
                                          "institutional_certification"}
                            and cell.get("state") not in _STATES[name]) \
                        or set(cell) - {"state", "value", "unit",
                                         "reason", "source_ref",
                                         "instrument_type",
                                         "instrument_version",
                                         "needs_re_review"}:
                    raise PassportError(422, "validation_failed")
                if name in {"attendance", "completion"}:
                    cell = {"state": "unassessed",
                            "reason": "no_approved_source"}
                if name == "institutional_certification":
                    cell = {"state": "external_not_recorded"}
                for field in ("reason", "source_ref",
                              "instrument_type", "instrument_version"):
                    if field in cell and not _safe(cell[field]):
                        raise PassportError(422, "validation_failed")
                if "value" in cell and not (
                        isinstance(cell["value"], str)
                        and re.fullmatch(
                            r"-?[0-9]+(/[0-9]+)?", cell["value"])):
                    raise PassportError(422, "validation_failed")
                if "unit" in cell and cell["unit"] not in {
                        "pp", "raw"}:
                    raise PassportError(422, "validation_failed")
                if "needs_re_review" in cell and not isinstance(
                        cell["needs_re_review"], bool):
                    raise PassportError(422, "validation_failed")
                if name == "reviewed_practical_competency" \
                        and cell["state"] in {
                            "reviewed_met", "reviewed_not_met"} \
                        and not _safe(cell.get("source_ref")):
                    raise PassportError(422, "validation_failed")
                if name == "evidence_sufficiency" \
                        and cell["state"] == "sufficient" \
                        and cell.get("instrument_type") == "self_report":
                    raise PassportError(422, "validation_failed")
                allowed = {"state", "source_ref", "needs_re_review", "reason"}
                if name == "learning_improvement":
                    allowed = {"state", "value", "unit", "reason",
                               "source_ref", "needs_re_review"}
                    if cell["state"] == "available" and not (
                            "value" in cell and "unit" in cell):
                        raise PassportError(422, "validation_failed")
                    if cell["state"] == "unavailable" and (
                            "value" in cell or "unit" in cell
                            or not _safe(cell.get("reason"))):
                        raise PassportError(422, "validation_failed")
                    if "value" in cell and "/" in cell["value"] \
                            and int(cell["value"].split("/")[1]) == 0:
                        raise PassportError(422, "validation_failed")
                    if cell.get("unit") == "pp" and "value" in cell:
                        from fractions import Fraction
                        if not -100 <= Fraction(cell["value"]) <= 100:
                            raise PassportError(
                                422, "validation_failed")
                elif name == "evidence_sufficiency":
                    allowed = {"state", "instrument_type",
                               "instrument_version", "source_ref"}
                    if "instrument_type" in cell and \
                            cell["instrument_type"] not in {
                                "knowledge", "observed_performance",
                                "self_report"}:
                        raise PassportError(422, "validation_failed")
                    if cell["state"] == "self_reported" and \
                            cell.get("instrument_type") not in {
                                None, "self_report"}:
                        raise PassportError(422, "validation_failed")
                    if cell["state"] == "sufficient" and (
                            cell.get("instrument_type") not in {
                                "knowledge", "observed_performance"}):
                        raise PassportError(422, "validation_failed")
                if set(cell) - allowed:
                    raise PassportError(422, "validation_failed")
                if summary:
                    cell = {"state": cell["state"]}
                dims[name] = copy.deepcopy(cell)
            skills.append({
                "skill_code": skill["skill_code"],
                "skill_version": skill["skill_version"],
                "dimensions": dims})
        return {
            "trainee_in_program_id": raw["trainee_in_program_id"],
            "program_id": raw["program_id"],
            "pseudonym": raw["pseudonym"],
            "synthetic": raw.get("synthetic") is True,
            "data_label": "SYNTHETIC L2"
            if raw.get("synthetic") is True else None,
            "notice": _NOTICE[language],
            "download_available": False,
            "share_available": False,
            "skills": skills,
        }

    def own(self, principal, language="en"):
        principal = self._principal(principal)
        if language not in _NOTICE:
            raise PassportError(422, "validation_failed")
        if principal["role"] != "Trainee" \
                or not _safe(principal.get("trainee_in_program_id")) \
                or not _safe(principal.get("program_id")):
            raise PassportError(403, "forbidden")
        self._permit(principal, {
            "scope": "own",
            "program_id": principal["program_id"],
            "trainee_in_program_id":
                principal["trainee_in_program_id"]})
        try:
            raw = self.source.load_passport(
                copy.deepcopy(principal),
                principal["trainee_in_program_id"])
        except PassportError:
            raise
        except Exception:
            raise PassportError(404, "not_found") from None
        if not isinstance(raw, dict) \
                or raw.get("trainee_in_program_id") \
                != principal["trainee_in_program_id"] \
                or raw.get("program_id") != principal["program_id"]:
            raise PassportError(404, "not_found")
        return self._project(principal, raw, language)

    def institutional(self, principal, trainee_in_program_id,
                      language="en"):
        principal = self._principal(principal)
        if language not in _NOTICE or not _safe(trainee_in_program_id):
            raise PassportError(404, "not_found")
        if principal["role"] == "Trainee":
            # AC-205: another trainee's passport is indistinguishable
            # from a missing record (no name/count/existence detail).
            raise PassportError(404, "not_found")
        if principal["role"] == "OrgAdmin":
            raise PassportError(403, "forbidden")
        grant = {
            "Trainer": "teaching_minimal",
            "MEOfficer": "individual_quality",
            "ExpertApprover": "approval_review",
            "TrainingManager": "tm_individual_exception"
            if principal.get("tm_individual_grant") is True
            else "tm_summary",
        }[principal["role"]]
        if not _safe(principal.get("program_id")):
            raise PassportError(403, "forbidden")
        self._permit(principal, {
            "scope": "assigned", "grant": grant,
            "program_id": principal["program_id"],
            "trainee_in_program_id": trainee_in_program_id})
        try:
            raw = self.source.load_passport(
                copy.deepcopy(principal), trainee_in_program_id)
        except PassportError:
            raise
        except Exception:
            raise PassportError(404, "not_found") from None
        if not isinstance(raw, dict) \
                or raw.get("trainee_in_program_id") \
                != trainee_in_program_id \
                or raw.get("program_id") != principal["program_id"]:
            raise PassportError(404, "not_found")
        result = self._project(
            principal, raw, language,
            summary=principal["role"] == "Trainer" or (
                principal["role"] == "TrainingManager"
                and principal.get("tm_individual_grant") is not True))
        # Non-owner view is audited atomically before release.
        try:
            if not callable(self.record_event):
                raise PassportError(503, "unavailable")
            self.record_event({
                "action": "passport.viewed_by_non_owner",
                "tenant_id": principal["tenant_id"],
                "actor_id": principal["user_id"],
                "actor_role": principal["role"],
                "program_id": result["program_id"],
                "trainee_in_program_id": trainee_in_program_id})
        except PassportError:
            raise
        except Exception:
            raise PassportError(503, "unavailable") from None
        return result

    def own_results(self, principal, language="en"):
        passport = self.own(principal, language)
        return {"items": [{
            "skill_code": skill["skill_code"],
            "learning_improvement":
                skill["dimensions"]["learning_improvement"],
            "threshold_attainment":
                skill["dimensions"]["threshold_attainment"],
        } for skill in passport["skills"]]}

    def own_activity(self, principal):
        principal = self._principal(principal)
        if principal["role"] != "Trainee" \
                or not _safe(principal.get("trainee_in_program_id")):
            raise PassportError(403, "forbidden")
        if not _safe(principal.get("program_id")):
            raise PassportError(403, "forbidden")
        self._permit(principal, {
            "scope": "own",
            "program_id": principal["program_id"],
            "trainee_in_program_id":
                principal["trainee_in_program_id"]})
        try:
            rows = self.source.load_activity(copy.deepcopy(principal))
        except Exception:
            raise PassportError(404, "not_found") from None
        if not isinstance(rows, list):
            raise PassportError(404, "not_found")
        items = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict) \
                    or not _safe(row.get("activity_id")) \
                    or not _safe(row.get("kind")) \
                    or not _safe(row.get("state")) \
                    or row.get("tenant_id") != principal["tenant_id"] \
                    or row.get("program_id") != principal["program_id"] \
                    or row.get("trainee_in_program_id") \
                        != principal["trainee_in_program_id"] \
                    or row.get("kind") not in {
                        "appeal", "passport_change", "correction"} \
                    or row.get("state") not in {
                        "pending", "accepted", "rejected",
                        "escalated", "completed"} \
                    or row.get("handler_role") not in {
                        "MEOfficer", "ExpertApprover"}:
                raise PassportError(422, "validation_failed")
            if row["activity_id"] in seen:
                raise PassportError(422, "validation_failed")
            seen.add(row["activity_id"])
            items.append({key: row[key] for key in (
                "activity_id", "kind", "state", "handler_role")})
        return {"items": items}
