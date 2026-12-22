"""Construction port for the private review coordination commands."""


def create_postgres_coordination_command(connect, **bindings):
    from .coordination_postgres import CoordinationPostgres

    return CoordinationPostgres(connect, **bindings)


def create_postgres_review_publication(connect, **bindings):
    """Construct the private C-06 publication command."""
    from .publication_postgres import ReviewPublicationPostgres

    return ReviewPublicationPostgres(connect, **bindings)


def create_review_authority(scope, reviewer, actor, step_up_deadline, grant):
    """Map canonical current policy evidence into review policy evidence."""
    from .review import ReviewAuthority, ReviewDelegation

    delegation = None if grant is None else ReviewDelegation(
        grant.grant_id, reviewer, scope, grant.valid_from, grant.valid_to, None,
    )
    return ReviewAuthority(
        scope, reviewer, actor.session_id, actor.auth_epoch, actor.session_id,
        actor.auth_epoch, step_up_deadline, delegation,
    )
