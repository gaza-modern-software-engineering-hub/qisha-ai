"""S2-COMPLETE-BL-026 coverages, attainment, raw-only, compatibility."""
from fractions import Fraction


class MeasurementError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def coverage(eligible, measured):
    if isinstance(eligible, bool) or isinstance(measured, bool) \
            or not isinstance(eligible, int) \
            or not isinstance(measured, int) \
            or eligible < 0 or measured < 0 or measured > eligible:
        raise MeasurementError(422, "validation_failed")
    if eligible == 0:
        return {"state": "unavailable"}
    return {"state": "available",
            "value": Fraction(measured, eligible)}


def attainment(score, target):
    if isinstance(score, (float, bool, str)) \
            or isinstance(target, (float, bool, str)):
        raise MeasurementError(422, "validation_failed")
    try:
        target = Fraction(target)
        score = None if score is None else Fraction(score)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        raise MeasurementError(422, "validation_failed")
    if target < 0 or target > 100 \
            or (score is not None and score < 0):
        raise MeasurementError(422, "validation_failed")
    if score is None:
        return {"state": "unavailable"}
    return {"state": "available", "met": score >= target,
            "gap": target - score if score < target else Fraction(0)}


def aggregate_groups(groups, *, disclosure_proof=None):
    """Weighted aggregation; incompatible versions refused."""
    try:
        return _aggregate(groups, disclosure_proof)
    except MeasurementError:
        raise
    except (TypeError, ValueError, OverflowError):
        raise MeasurementError(422, "validation_failed")


def _aggregate(groups, disclosure_proof):
    if not isinstance(groups, list):
        raise MeasurementError(422, "validation_failed")
    for g in groups:
        if not isinstance(g, dict) or "value" not in g \
                or "weight" not in g \
                or isinstance(g["value"], (float, bool, str, list, dict, complex)) \
                or isinstance(g["weight"], (float, bool, str, list, dict, complex)) \
                or g["value"] is None or g["weight"] is None \
                or Fraction(g["weight"]) <= 0:
            raise MeasurementError(422, "validation_failed")
    if not groups:
        return {"state": "unavailable"}
    scopes = {(g.get("tenant_id"), g.get("cohort_id"),
               g.get("skill_version"), g.get("target_version"),
               g.get("skill_code"), g.get("unit"),
               g.get("value_kind"))
              for g in groups}
    ids = [g.get("group_id") for g in groups]
    if any(not isinstance(i, str) or not i for i in ids):
        raise MeasurementError(409, "incompatible_versions")
    if len(ids) != len(set(ids)):
        raise MeasurementError(409, "incompatible_versions")
    if len(scopes) != 1 or None in next(iter(scopes)):
        raise MeasurementError(409, "incompatible_versions")
    versions = {g.get("instrument_version") for g in groups}
    if len(versions) != 1 or None in versions:
        raise MeasurementError(409, "incompatible_versions")
    # AC-302: identical version labels do not make different full
    # tool/skill/scale/target identities comparable.  Optional
    # identity fields, when supplied on any group, must match on
    # every group (absence on one side is a mismatch).
    for field in ("program_id", "instrument_id", "skill_id",
                  "scale_id", "target_id", "target_value", "bounds"):
        values = []
        for g in groups:
            value = g.get(field)
            if isinstance(value, (list, tuple)):
                value = tuple(str(Fraction(item)) for item in value)
            elif value is not None and field == "target_value":
                value = str(Fraction(value))
            values.append(value)
        if len(set(values)) != 1:
            raise MeasurementError(409, "incompatible_versions")
    composition = tuple(sorted(
        (str(g["group_id"]), str(Fraction(g["weight"])),
         str(Fraction(g["value"]))) for g in groups))
    total_w = sum(Fraction(g["weight"]) for g in groups)
    exact = sum(Fraction(g["value"]) * Fraction(g["weight"])
                for g in groups) / total_w if total_w else None
    import hashlib as _h
    digest = _h.sha256(repr((composition, str(exact))).encode()
                       ).hexdigest()
    scope = next(iter(scopes)) + (
        groups[0].get("instrument_version"), digest)
    try:
        proved = disclosure_proof is not None \
            and disclosure_proof(scope) is True
    except Exception:
        proved = False
    if not proved:
        return {"state": "withheld"}
    if exact is None:
        return {"state": "unavailable"}
    return {"state": "available", "value": exact}


def raw_only_completion(records):
    """Completion from raw records only; derived excluded."""
    if not isinstance(records, list) or any(
            not isinstance(r, dict) for r in records):
        raise MeasurementError(422, "validation_failed")
    raw = [r for r in records if r.get("kind") == "raw"]
    done = [r for r in raw if r.get("completed") is True]
    return coverage(len(raw), len(done))
