"""M13 ports: lazy delegates for composition."""


def create_assessment_app(assessment, survey, **bindings):
    from .http import create_assessment_app as _create
    return _create(assessment, survey, **bindings)
