"""M10 composition port."""


def create_passport_app(source, **bindings):
    from .passport_http import create_passport_app as _create
    return _create(source, **bindings)


def create_competency_service(source, permit=None, record_event=None):
    from .competency import CompetencyService
    return CompetencyService(source, permit=permit,
                             record_event=record_event)
