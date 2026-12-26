"""Public M10 composition ports."""


def create_competency_app(**bindings):
    """API-AS-07, the Expert evidence read and API-PP-03/04 on the current session."""
    from .competency_http import create_competency_app as create
    return create(**bindings)
