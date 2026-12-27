"""Construction port for the private review coordination commands."""


def create_postgres_coordination_command(connect, **bindings):
    from .coordination_postgres import CoordinationPostgres

    return CoordinationPostgres(connect, **bindings)


def create_postgres_review_publication(connect, **bindings):
    """Construct the private C-06 publication command."""
    from .publication_postgres import ReviewPublicationPostgres

    return ReviewPublicationPostgres(connect, **bindings)


def create_followups_app(**bindings):
    """Construct the C-16, C-17 and C-18 transport on the application login."""
    from .followup_http import create_followups_app as create

    return create(**bindings)


def create_decisions_app(**bindings):
    """Construct the C-01 to C-07 and C-10 to C-13 transport on the application login."""
    from .decisions_http import create_decisions_app as create

    return create(**bindings)


def create_generation_jobs_app(**bindings):
    """Construct the reader of the caller's own generation jobs."""
    from .decisions_http import create_generation_jobs_app as create

    return create(**bindings)


def create_postgres_decision_loop(connect, **bindings):
    """Construct the private C-10 command."""
    from .loop_postgres import DecisionLoopPostgres

    return DecisionLoopPostgres(connect, **bindings)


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
