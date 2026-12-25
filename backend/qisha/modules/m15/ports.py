"""Localization interface: numeric presentation and the catalogue and preference routes."""


def render_aggregate_metric(locale, *, value=None, unit=None, denominator=None, reason_code=None):
    """Build an F05-08 payload from the closed numeric or functional branch."""
    from .numbers import format_available_metric, format_nonavailability

    if reason_code is not None:
        if value is not None or unit is not None or denominator is not None:
            raise ValueError("Functional reasons cannot carry numeric fields")
        return format_nonavailability(reason_code)
    return format_available_metric(value, unit, locale, denominator=denominator)


def status_labels(locale):
    """Return the approved status, reason and unit labels of one language."""
    from .catalogue import message_catalogue

    return message_catalogue(locale)["status_dictionary"]


def create_locale_app(**bindings):
    """Build the API-L-01 and API-S-09 transport from injected session bindings."""
    from .locale_http import create_locale_app as create

    return create(**bindings)
