"""M10 composition port."""


def create_passport_app(**bindings):
    """API-PP-01: the signed-in trainee's own Passport. Staff views and decisions have no route."""
    from .passport_http import create_passport_app as create

    return create(**bindings)
