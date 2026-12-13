"""Local Arabic and English parsing and display at the measurement boundary."""

import re
from typing import Literal, NotRequired, TypedDict

from qisha.modules.m00.contracts import ExactNumber


_ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
_ASCII_DIGITS = "0123456789"
_EXTENDED_ARABIC_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_DIGIT_SETS = (_ASCII_DIGITS, _ARABIC_DIGITS, _EXTENDED_ARABIC_DIGITS)
_INPUT_DIGITS = str.maketrans(_ARABIC_DIGITS + _EXTENDED_ARABIC_DIGITS, _ASCII_DIGITS * 2)
_ARABIC_DISPLAY = str.maketrans(_ASCII_DIGITS + ".", _ARABIC_DIGITS + "٫")
_DECIMAL_INPUT = re.compile(r"(?P<whole>[+-]?[0-9]+)(?:(?P<sep>[.,٫])(?P<frac>[0-9]+))?")
_UNIT_SUFFIX = {
    "en": {"pct": "%", "pp": " pp", "raw": "", "count": "", "ratio": ""},
    "ar": {"pct": "٪", "pp": " نقطة مئوية", "raw": "", "count": "", "ratio": ""},
}


type MetricDenominator = Literal["E", "K", "V", "A"]
type FunctionalState = Literal["unavailable", "insufficient", "blocked"]

_DENOMINATORS = ("E", "K", "V", "A")
_REASON_STATES: dict[str, FunctionalState] = {
    "E_ZERO": "unavailable",
    "K_ZERO": "unavailable",
    "V_ZERO": "unavailable",
    "NO_APPROVED_TARGET": "unavailable",
    "CALCULATION_FAILED": "unavailable",
    "NO_VALID_ITEM": "insufficient",
    "INSUFFICIENT_COVERAGE": "insufficient",
    "NO_APPROVED_MAPPING": "insufficient",
    "ATTEMPT_POLICY_UNRESOLVED": "insufficient",
    "UNSUPPORTED_MEASUREMENT_TYPE": "blocked",
}


class ExactDisplay(TypedDict):
    exact: str
    unit: str
    display: str
    display_text: str


class AvailableMetric(ExactDisplay):
    state: Literal["available"]
    denominator: NotRequired[MetricDenominator]


class FunctionalNonavailability(TypedDict):
    state: FunctionalState
    reason_code: str


class WithheldMetric(TypedDict):
    state: Literal["withheld"]


def parse_number(text: str | None, *, decimal_sep: str | None = None) -> ExactNumber | None:
    """Parse signed decimal text exactly under BR-090. A blank cell is missing.

    Import supplies the versioned template separator (including its default),
    applies file and field limits, and owns sanitized row diagnostics.
    Measurement validates instrument bounds, score ranges, approved targets,
    weights, and coverage before calculating results.
    Python's integer string conversion guard applies during parsing.
    """
    if decimal_sep not in (None, ".", ",", "٫"):
        raise ValueError("Invalid declared decimal separator")
    if text is None:
        return None
    if not isinstance(text, str):
        raise TypeError("Measurement inputs must be text")
    if not text:
        return None
    characters = set(text)
    if sum(bool(characters.intersection(digits)) for digits in _DIGIT_SETS) > 1:
        raise ValueError("Invalid or ambiguous decimal")
    match = _DECIMAL_INPUT.fullmatch(text.translate(_INPUT_DIGITS))
    if match is None:
        raise ValueError("Invalid or ambiguous decimal")
    whole, separator, fractional = match.groups()
    if separator is None:
        return ExactNumber(int(whole))
    if separator != "٫" and separator != decimal_sep:
        raise ValueError("Invalid or ambiguous decimal")
    return ExactNumber(int(whole + fractional), 10 ** len(fractional))


def format_exact(value: ExactNumber, unit: str, locale: str) -> ExactDisplay:
    """Return available-value fields. The caller supplies state and release context."""
    if not isinstance(value, ExactNumber):
        raise TypeError("Display requires an available exact value")
    if locale not in _UNIT_SUFFIX or unit not in _UNIT_SUFFIX[locale]:
        raise ValueError("Unsupported measurement locale or unit")
    cents, remainder = divmod(abs(value.numerator) * 100, value.denominator)
    cents += int(2 * remainder >= value.denominator)
    whole, fractional = divmod(cents, 100)
    sign = "-" if value.numerator < 0 and cents else ""
    display = f"{sign}{whole}.{fractional:02d}"
    localized = display.translate(_ARABIC_DISPLAY) if locale == "ar" else display
    return {
        "exact": value.to_wire(),
        "unit": unit,
        "display": display,
        "display_text": localized + _UNIT_SUFFIX[locale][unit],
    }


def format_available_metric(
    value: ExactNumber,
    unit: str,
    locale: str,
    *,
    denominator: MetricDenominator | None = None,
) -> AvailableMetric:
    """Build the ExactValue payload for an authorized value."""
    if denominator is not None and denominator not in _DENOMINATORS:
        raise ValueError("Unsupported metric denominator")
    metric: AvailableMetric = {"state": "available", **format_exact(value, unit, locale)}
    if denominator is not None:
        metric["denominator"] = denominator
    return metric


def format_nonavailability(reason_code: str) -> FunctionalNonavailability:
    """Build an authorized functional state from a closed W04 reason code."""
    if not isinstance(reason_code, str) or reason_code not in _REASON_STATES:
        raise ValueError("Unsupported metric reason code")
    return {"state": _REASON_STATES[reason_code], "reason_code": reason_code}


def format_withheld() -> WithheldMetric:
    """Project an already public, fixed slot after a withholding decision."""
    return {"state": "withheld"}
