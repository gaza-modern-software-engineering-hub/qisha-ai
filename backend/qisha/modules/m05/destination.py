"""Resolve server-authorized T-08 destinations before validation."""
from qisha.modules.m03.contracts import count_eligible_memberships, roster_scope_key


def resolve_destination(actor, scope, definitions, roster_snapshot, headers, target, policy, as_of):
    key = roster_scope_key(scope)
    if key is None or actor is None or actor.tenant_id != key[0]:
        raise PermissionError
    try:
        versions = definitions(headers, target, policy, as_of, destination=key[:4])
        roster = roster_snapshot(dict(scope), actor=actor)
        if (not roster or roster.get("status") != "frozen"
                or roster_scope_key(roster.get("scope")) != key):
            raise PermissionError
        count_eligible_memberships(roster["memberships"])
    except (KeyError, ValueError, TypeError) as error:
        raise PermissionError from error
    return versions, roster
