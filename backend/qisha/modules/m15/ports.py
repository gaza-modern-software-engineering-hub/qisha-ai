"""Numeric presentation interface for approved aggregate projections."""


def render_aggregate_metric(locale, *, value=None, unit=None, denominator=None, reason_code=None):
    """Build an F05-08 payload from the closed numeric or functional branch."""
    from .numbers import format_available_metric, format_nonavailability

    if reason_code is not None:
        if value is not None or unit is not None or denominator is not None:
            raise ValueError("Functional reasons cannot carry numeric fields")
        return format_nonavailability(reason_code)
    return format_available_metric(value, unit, locale, denominator=denominator)


def create_i18n_app(**bindings):
    from .i18n_http import create_i18n_app as _create

    return _create(**bindings)
