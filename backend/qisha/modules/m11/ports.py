"""Public M11 report port."""


def create_report_app(source, **bindings):
    from .report_http import create_report_app as _create

    return _create(source, **bindings)
