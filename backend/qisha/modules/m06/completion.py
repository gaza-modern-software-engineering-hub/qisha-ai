"""Exact completion helpers for trusted, scoped measurement evidence.

These helpers do not authorize requests. Released production data must pass
canonical authorization and M11 joint disclosure; callbacks are internal seams.
"""
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from json import dumps


class MeasurementError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _exact(value):
    if type(value) not in (int, Fraction):
        raise MeasurementError(422, "validation_failed")
    return Fraction(value)


def coverage(eligible, measured):
    if (type(eligible) is not int or type(measured) is not int
            or not 0 <= measured <= eligible):
        raise MeasurementError(422, "validation_failed")
    if eligible == 0:
        return {"state": "unavailable"}
    return {"state": "available", "value": Fraction(measured, eligible)}


def attainment(score, target):
    score, target = _exact(score), _exact(target)
    if not 0 <= score <= 100 or not 0 <= target <= 100:
        raise MeasurementError(422, "validation_failed")
    return {"state": "available", "met": score >= target,
            "gap": max(Fraction(0), target - score)}


# IDs and content digests both participate: a coincident version label is not
# evidence that instrument, scale, target or skill definitions are compatible.
_IDENTITY_FIELDS = (
    "tenant_id", "program_id", "cohort_id", "skill_namespace", "skill_code",
    "skill_version", "target_version", "instrument_namespace",
    "instrument_code", "instrument_version", "measurement_type", "unit",
    "value_kind", "metric_code",
)
_DEFINITION_KINDS = {"skills", "skill-maps", "instruments", "targets", "attempt-policies"}


def _identifier(value):
    return type(value) is str and bool(value) and value == value.strip()


def _definitions(value):
    if type(value) is not dict or set(value) != _DEFINITION_KINDS:
        raise MeasurementError(409, "incompatible_versions")
    refs = []
    for kind, ref in sorted(value.items()):
        if (type(ref) is not dict or set(ref) != {"id", "sha256"}
                or not _identifier(ref["id"]) or type(ref["sha256"]) is not str
                or len(ref["sha256"]) != 64
                or any(char not in "0123456789abcdef" for char in ref["sha256"])):
            raise MeasurementError(409, "incompatible_versions")
        refs.append((kind, ref["id"], ref["sha256"]))
    return tuple(refs)


def _group(group):
    if type(group) is not dict or any(not _identifier(group.get(key))
                                      for key in _IDENTITY_FIELDS):
        raise MeasurementError(409, "incompatible_versions")
    if (not _identifier(group.get("group_id"))
            or not _identifier(group.get("roster_version_id"))
            or group.get("roster_state") != "frozen"):
        raise MeasurementError(409, "frozen_roster_required")
    members = group.get("denominator_members")
    if (type(members) not in (list, tuple) or not members
            or any(not _identifier(member) for member in members)
            or len(set(members)) != len(members)):
        raise MeasurementError(409, "invalid_denominator_membership")
    value, weight = _exact(group.get("value")), group.get("weight")
    if type(weight) is not int or weight != len(members):
        raise MeasurementError(422, "validation_failed")
    bounds = group.get("bounds")
    if group["value_kind"] == "normalized":
        if (group["measurement_type"] not in ("knowledge", "observed_performance")
                or group["unit"] not in ("pct", "pp")
                or type(bounds) not in (list, tuple) or len(bounds) != 2
                or not _exact(bounds[0]) < _exact(bounds[1])):
            raise MeasurementError(409, "incompatible_versions")
        bounds = tuple(map(_exact, bounds))
        target = _exact(group.get("target"))
        if not 0 <= target <= 100:
            raise MeasurementError(422, "validation_failed")
        if group["unit"] == "pct" and not 0 <= value <= 100:
            raise MeasurementError(422, "validation_failed")
    elif group["value_kind"] == "raw":
        if bounds is not None or group["unit"] != "raw" or group.get("target") is not None:
            raise MeasurementError(409, "incompatible_versions")
        target = None
    else:
        raise MeasurementError(409, "incompatible_versions")
    identity = tuple(group[key] for key in _IDENTITY_FIELDS)
    return (identity + (_definitions(group.get("definitions")), bounds, target),
            tuple(sorted(members)), value, weight)


def aggregate_groups(groups, *, disclosure_proof=None):
    """Form one detached weighted candidate from disjoint denominator members.

    The internal proof seam receives a scope and exact composition commitment.
    Production adapters must independently authorize every source and use M11;
    accepting a callback here never creates a principal or a grant.
    """
    if type(groups) is not list:
        raise MeasurementError(422, "validation_failed")
    if not groups:
        return {"state": "unavailable"}
    try:
        snapshot = deepcopy(groups)
        resolved = [_group(group) for group in snapshot]
        identities = {row[0] for row in resolved}
        ids = [group["group_id"] for group in snapshot]
        if len(identities) != 1 or len(ids) != len(set(ids)):
            raise MeasurementError(409, "incompatible_versions")
        seen = set()
        for _, members, _, _ in resolved:
            if not seen.isdisjoint(members):
                raise MeasurementError(409, "EX-OVERLAPPING-GROUPS")
            seen.update(members)
        total = sum(row[3] for row in resolved)
        exact = sum((value * weight for _, _, value, weight in resolved), Fraction(0)) / total
        composition = sorted((group["group_id"], group["roster_version_id"], members,
                              str(value), weight)
                             for group, (_, members, value, weight) in zip(snapshot, resolved))
        encoded = dumps(composition, separators=(",", ":"), ensure_ascii=True)
        scope = resolved[0][0] + (sha256(encoded.encode()).hexdigest(),)
    except MeasurementError:
        raise
    except (ArithmeticError, KeyError, TypeError, ValueError):
        raise MeasurementError(422, "validation_failed") from None
    try:
        proved = disclosure_proof is not None and disclosure_proof(scope) is True
    except Exception:
        proved = False
    return {"state": "available", "value": exact} if proved else {"state": "withheld"}


def raw_only_completion(records):
    """Count explicitly supplied raw completion flags, never a Passport source.

    This legacy helper does not establish an approved attendance/completion
    producer and cannot turn raw measurement units into attainment evidence.
    """
    if type(records) is not list or any(type(record) is not dict for record in records):
        raise MeasurementError(422, "validation_failed")
    raw = [record for record in records if record.get("kind") == "raw"]
    if any(type(record.get("completed")) is not bool for record in raw):
        raise MeasurementError(422, "validation_failed")
    return coverage(len(raw), sum(record["completed"] for record in raw))
