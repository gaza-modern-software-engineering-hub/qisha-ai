"""Resolve the T-08 fields that are owned by M04 and the frozen M03 roster."""
from qisha.modules.m03.contracts import count_eligible_memberships, roster_scope_key


def resolve_destination(actor, scope, definitions, roster_snapshot, headers, target, policy, as_of, *, instrument_id=None):
    key = roster_scope_key(scope)
    if key is None or actor is None or actor.tenant_id != key[0]:
        raise PermissionError
    try:
        versions, instrument = definitions(
            headers, target, policy, as_of, destination=key[:4], import_fields=True,
            **({"instrument_id": instrument_id} if instrument_id is not None else {}),
        )
        roster = roster_snapshot(dict(scope), actor=actor, import_memberships=True)
        if (not roster or roster.get("status") != "frozen"
                or roster_scope_key(roster.get("scope")) != key):
            raise PermissionError
        members = roster["memberships"]
        count_eligible_memberships(members)
        eligible = {}
        subjects = {}
        for member in members:
            pseudo_id = member["trainee_pseudo_id"]
            member_id = member["trainee_in_program_id"]
            if (not isinstance(pseudo_id, str) or not pseudo_id
                    or subjects.setdefault(member_id, pseudo_id) != pseudo_id
                    or eligible.setdefault(pseudo_id, (member_id, member["eligible"]))
                    != (member_id, member["eligible"])):
                raise PermissionError
        return versions, {
            **instrument,
            "eligible": {pseudo_id: member_id for pseudo_id, (member_id, allowed) in eligible.items()
                         if allowed},
        }
    except (KeyError, ValueError, TypeError) as error:
        raise PermissionError from error
