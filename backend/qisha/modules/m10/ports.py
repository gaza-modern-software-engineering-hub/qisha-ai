"""M10 composition port."""


def create_passport_app(source, **bindings):
    from .passport_http import create_passport_app as _create
    return _create(source, **bindings)


def create_competency_service(source, permit=None, record_event=None):
    from .competency import CompetencyService
    return CompetencyService(source, permit=permit,
                             record_event=record_event)


def create_competency_app(source, **bindings):
    from .competency_http import create_competency_app as _create
    return _create(source, **bindings)


def create_appeals_app(source, **bindings):
    from .appeals_http import create_appeals_app as _create
    return _create(source, **bindings)


def correction_propagation(**bindings):
    """Required commit_accept binding: actual AC-110 propagation."""
    from .propagation import correction_propagation as _propagation

    return _propagation(**bindings)
