"""Internal S1-BL-005 aggregate candidates for REC5-M01 and REC6-M01.

Publication requires canonical authorization and affirmative M11 proof
over the joint release and relevant history.
"""
from fractions import Fraction

from .engine import _hidden_count_cells

FLOOR = 5
COUNT_KEYS = ("E", "K", "V", "A")
CATALOGUE = {  # metric -> (unit, numerator cell, denominator cell)
    "improvement_pp": ("pp", None, "K"),
    "improvement_raw": ("raw", None, "K"),
    "pair_coverage_pct": ("pct", "K", "E"),
    "evidence_coverage_pct": ("pct", "V", "E"),
    "attainment_pct": ("pct", "A", "V"),
    "mean_post_pct": ("pct", None, "V"),
    "mean_gap_pp": ("pp", None, "V"),
}
LABELS = {
    "en": {"improvement_pp": "Mean paired change",
           "attainment_pct": "Attainment",
           "withheld": "Suppressed for privacy"},
    "ar": {"improvement_pp": "متوسط التغيّر المقترن",
           "attainment_pct": "البلوغ",
           "withheld": "محجوب لحماية الخصوصية"},
}


def _display(value):
    scaled = abs(value) * 100
    floor = scaled.numerator // scaled.denominator
    if scaled - floor >= Fraction(1, 2):
        floor += 1
    sign = "-" if value < 0 and floor else ""
    return f"{sign}{floor // 100}.{floor % 100:02d}"


def _held(language):
    """REC6-M01 held projection: fixed slots, withheld state only."""
    metrics = {key: {"state": "withheld"} for key in CATALOGUE}
    metrics["missing_or_insufficient"] = {"state": "withheld"}
    return {"status": "withheld",
            "denominators": {key: {"state": "withheld"}
                             for key in COUNT_KEYS},
            "metrics": metrics,
            "labels": LABELS.get(language, LABELS["en"])}


def project_metrics(result, *, language="en", floor=FLOOR):
    if type(floor) is not int or floor < FLOOR:
        raise ValueError("floor_below_5_refused")
    counts = {key: result.get(key) for key in COUNT_KEYS}
    if any(type(n) is not int or n < 0 for n in counts.values()):
        return _held(language)
    E, K, V, A = (counts[key] for key in COUNT_KEYS)
    if K > E or not A <= V <= E or result.get("status") != "OK":
        return _held(language)

    hidden = _hidden_count_cells(counts, floor)
    released = set(COUNT_KEYS) - hidden
    va_withheld = bool({"V", "A"} & hidden)
    # Exact means and gaps can imply a hidden A. Raw-only metrics can
    # also encode hidden V and A even when the supplied status says OK.
    if ("V" in released and "A" in hidden
            or va_withheld and result.get("improvement_raw") is not None
            or va_withheld and "K" in released
            and result.get("improvement_pp") is None):
        return _held(language)

    denominators = {
        key: {"n": counts[key], "state": "available"} if key in released
        else {"state": "withheld"}
        for key in COUNT_KEYS
    }
    metrics = {}
    for key, (unit, numerator, denominator) in CATALOGUE.items():
        value = result.get(key)
        if denominator in hidden or numerator in hidden:
            metrics[key] = {"state": "withheld"}
        elif value is None:
            metrics[key] = {"state": "unavailable", "unit": unit}
        else:
            exact = Fraction(value)
            metrics[key] = {"exact": str(exact), "unit": unit,
                            "display": _display(exact),
                            "state": "available"}
    if {"E", "V"} <= released:
        metrics["missing_or_insufficient"] = {
            "n": E - V, "state": "available"}
    else:
        metrics["missing_or_insufficient"] = {"state": "withheld"}
    return {"status": "OK",
            "denominators": denominators, "metrics": metrics,
            "labels": LABELS.get(language, LABELS["en"])}
