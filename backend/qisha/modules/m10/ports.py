"""M10 composition port."""


def create_passport_app(source, **bindings):
    from .passport_http import create_passport_app as _create
    return _create(source, **bindings)
