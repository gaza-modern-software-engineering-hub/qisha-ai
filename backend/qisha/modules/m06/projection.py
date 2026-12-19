"""S1-BL-005 safe aggregate results projection (REC5-M01/REC6-M01).

E/K/V/A appear exclusively in ``denominators`` as CountCells. A count
below the disclosure floor (5) is ``{"state": "withheld"}`` only, and
every metric whose semantic denominator is withheld is withheld too —
no value, reason, or alternate count may reconstruct it.
``missing_or_insufficient`` (E-V) releases only when both E and V
release and the difference itself meets the floor. Unavailable
metrics carry a typed state, never 0. Exact values are
server-computed; display is server-rounded sign-aware half-up to two
decimals; AR/EN share identical numbers and units, labels differ.

REC6-M01: a functional status whose meaning encodes a withheld cell
(``RAW_UNITS_ONLY``/``NO_APPROVED_TARGET`` force V=A=0, ``*_ZERO``
force their cell to 0) cannot be safely released, and neither can
the related metric pattern (a released raw improvement signals the
raw-only context). Without an affirmative M11 disclosure proof the
containing aggregate projection is therefore held in full — every
denominator and metric slot is ``{"state": "withheld"}`` — rather
than emitting a different status or a partial release from which
V/A could be reconstructed. Definitional zeros get no exemption.
This is the aggregate surface only: internal engine values are never
mutated, and the separately authorized own-access context is a
different surface that this projection does not govern.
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
# Every cell each status forces to exactly zero (REC6-M01).
STATUS_CELLS = {"E_ZERO": ("E", "K", "V", "A"), "K_ZERO": ("K",),
                "V_ZERO": ("V", "A"), "A_ZERO": ("A",),
                "NO_APPROVED_TARGET": ("V", "A"),
                "RAW_UNITS_ONLY": ("V", "A")}
KNOWN_STATUSES = frozenset(STATUS_CELLS) | {"OK"}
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
                             for key in ("E", "K", "V", "A")},
            "metrics": metrics,
            "labels": LABELS.get(language, LABELS["en"])}


def project_metrics(result, *, language="en", floor=FLOOR):
    if floor < 5:
        raise ValueError("floor_below_5_refused")
    denominators = {}
    released = {}
    for key in ("E", "K", "V", "A"):
        n = result.get(key)
        if isinstance(n, int) and not isinstance(n, bool) \
                and n >= floor:
            denominators[key] = {"n": n, "state": "available"}
            released[key] = True
        else:
            denominators[key] = {"state": "withheld"}
            released[key] = False
    status = result.get("status")
    implicated = STATUS_CELLS.get(status, ()) \
        if isinstance(status, str) else ()
    # Hold the containing projection when the required context status
    # cannot be safely released (it encodes any withheld cell as
    # exactly zero), when the status is unknown, or when a related
    # metric pattern signals the raw-only/no-target context
    # (definitional V=A=0) while V or A is withheld: a released raw
    # improvement, an unavailable pp improvement despite released K,
    # unavailable evidence coverage despite released E and V, or an
    # unavailable mean post/gap despite released V (each is None in
    # the engine only when a definitional zero follows).
    va_withheld = not released["V"] or not released["A"]
    if not isinstance(status, str) or status not in KNOWN_STATUSES \
            or any(not released[cell] for cell in implicated) \
            or (result.get("improvement_raw") is not None
                and va_withheld) \
            or (result.get("improvement_pp") is None
                and released["K"] and va_withheld) \
            or (result.get("evidence_coverage_pct") is None
                and released["E"] and released["V"]
                and not released["A"]) \
            or ((result.get("mean_post_pct") is None
                 or result.get("mean_gap_pp") is None)
                and released["V"] and not released["A"]):
        return _held(language)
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
    return {"status": status,
            "denominators": denominators, "metrics": metrics,
            "labels": LABELS.get(language, LABELS["en"])}
