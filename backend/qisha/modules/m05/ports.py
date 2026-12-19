"""M05 public ports for composition roots."""


def create_import_profile(**bindings):
    from .composition import create_import_profile as _create

    return _create(**bindings)
