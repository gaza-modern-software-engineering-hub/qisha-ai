"""Public construction port for the recommendation evidence command."""


def create_postgres_feedback_command(connect, **bindings):
    from .evidence_postgres import EvidencePostgres

    return EvidencePostgres(connect, **bindings)


def generation_requester(sql, *, tenant_id, recommendation_id):
    """Return the recorded requester account of a draft, or None when unknown."""
    from .generation_postgres import generation_requester as resolve

    return resolve(sql, tenant_id=tenant_id, recommendation_id=recommendation_id)


def generate_drafts(sql, credentials, scope, body, **options):
    """C-01 in the caller's authorized application transaction."""
    from .application_postgres import generate_drafts as generate

    return generate(sql, credentials, scope, body, **options)


def link_feedback(sql, credentials, scope, body, **options):
    """C-04 in the caller's authorized application transaction."""
    from .application_postgres import link_feedback as link

    return link(sql, credentials, scope, body, **options)
