"""Public M10 composition ports."""


def create_passport_app(**bindings):
    """API-PP-01: the signed-in trainee's own Passport. Staff views and decisions have no route here."""
    from .passport_http import create_passport_app as create

    return create(**bindings)


def create_competency_app(**bindings):
    """API-AS-07, the Expert evidence read and API-PP-03/04 on the current session."""
    from .competency_http import create_competency_app as create

    return create(**bindings)


def create_appeals_app(**bindings):
    """API-PP-05 to API-PP-10 on the current session."""
    from .appeals_http import create_appeals_app as create

    return create(**bindings)
