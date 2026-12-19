"""S1-BL-005 safe results projection (REC5-M01).

E/K/V/A appear exclusively in ``denominators`` as CountCells. A count
below the disclosure floor (5) is ``{"state": "withheld"}`` only, and
every metric whose semantic denominator is withheld is withheld too —
no value, reason, or alternate count may reconstruct it.
``missing_or_insufficient`` (E-V) releases only when both E and V
release. Unavailable metrics carry a typed state, never 0. Exact
values are server-computed; display is server-rounded half-up to two
decimals; AR/EN share identical numbers and units, labels differ.
"""
from fractions import Fraction

FLOOR = 5
CATALOGUE = {  # metric -> (unit, numerator cell, denominator cell)
    "improvement_pp": ("pp", None, "K"),
    "improvement_raw": ("raw", None, "K"),
    "pair_coverage_pct": ("%", "K", "E"),
    "evidence_coverage_pct": ("%", "V", "E"),
    "attainment_pct": ("%", "A", "V"),
    "mean_post_pct": ("%", None, "V"),
    "mean_gap_pp": ("pp", None, "V"),
}
STATUS_CELLS = {"E_ZERO": "E", "K_ZERO": "K", "V_ZERO": "V",
                "NO_APPROVED_TARGET": "V"}
LABELS = {
    "en": {"improvement_pp": "Mean paired change",
           "attainment_pct": "Attainment",
           "withheld": "Suppressed for privacy"},
    "ar": {"improvement_pp": "متوسط التغيّر المقترن",
           "attainment_pct": "البلوغ",
           "withheld": "محجوب لحماية الخصوصية"},
}


def _display(value):
    scaled = value * 100
    floor = scaled.numerator // scaled.denominator
    if scaled - floor >= Fraction(1, 2):
        floor += 1
    sign = "-" if floor < 0 else ""
    floor = abs(floor)
    return f"{sign}{floor // 100}.{floor % 100:02d}"


def project_metrics(result, *, language="en", floor=FLOOR):
    if floor < 5:
        raise ValueError("floor_below_5_refused")
    denominators = {}
    released = {}
    for key in ("E", "K", "V", "A"):
        n = result.get(key)
        if isinstance(n, int) and n >= floor:
            denominators[key] = {"n": n, "state": "available"}
            released[key] = True
        else:
            denominators[key] = {"state": "withheld"}
            released[key] = False
    metrics = {}
    for key, (unit, numerator, denominator) in CATALOGUE.items():
        value = result.get(key)
        if not released[denominator] or (
                numerator and not released[numerator]):
            metrics[key] = {"state": "withheld"}
        elif value is None:
            metrics[key] = {"state": "unavailable", "unit": unit}
        else:
            metrics[key] = {"exact": str(value), "unit": unit,
                            "display": _display(Fraction(value)),
                            "state": "available"}
    if released["E"] and released["V"] and \
            result["E"] - result["V"] >= floor:
        metrics["missing_or_insufficient"] = {
            "n": result["E"] - result["V"], "state": "available"}
    else:
        metrics["missing_or_insufficient"] = {"state": "withheld"}
    status = result.get("status")
    implicated = STATUS_CELLS.get(status)
    if implicated and not released[implicated]:
        status = "withheld"
    return {"status": status,
            "denominators": denominators, "metrics": metrics,
            "labels": LABELS.get(language, LABELS["en"])}
