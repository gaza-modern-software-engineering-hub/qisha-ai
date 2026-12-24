"""Roster scope and eligibility shared by M03 and the measurement engine."""

from collections.abc import Mapping
from uuid import UUID


ROSTER_SCOPE_FIELDS = ("tenant_id", "program_id", "cohort_id", "group_id", "roster_version_id")


def canonical_id(value):
    try:
        parsed = str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None
    return parsed if parsed == value else None


def roster_scope_key(scope):
    if not isinstance(scope, Mapping) or set(scope) != set(ROSTER_SCOPE_FIELDS):
        return None
    key = tuple(scope[field] for field in ROSTER_SCOPE_FIELDS)
    return key if all(canonical_id(value) for value in key) else None


def count_eligible_memberships(memberships):
    """Count distinct eligible trainee-in-program IDs, rejecting contradictory rows."""
    eligibility = {}
    for member in memberships:
        trainee = canonical_id(member["trainee_in_program_id"])
        eligible = member["eligible"]
        if trainee is None or type(eligible) is not bool:
            raise ValueError("Invalid roster membership")
        if eligibility.setdefault(trainee, eligible) != eligible:
            raise ValueError("Conflicting roster eligibility")
    return sum(eligibility.values())
