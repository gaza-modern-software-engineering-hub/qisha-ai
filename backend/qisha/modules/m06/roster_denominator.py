"""BR-020 eligible denominator from a trusted M03 roster snapshot."""

from collections.abc import Mapping

from qisha.modules.m03.contracts import count_eligible_memberships, roster_scope_key


def calculate_roster_denominator(*, roster, observations):
    """Resolve E before considering any measurement observations."""
    if (not isinstance(roster, Mapping) or roster.get("status") != "frozen"
            or roster_scope_key(roster.get("scope")) is None):
        return {"code": "calculation_rejected"}
    try:
        eligible = count_eligible_memberships(roster["memberships"])
    except (KeyError, TypeError, ValueError):
        return {"code": "calculation_rejected"}
    return {"E": eligible}
