"""S2-COMPLETE-BL-005 authorized completeness projection.

E/K/V/A are released only in ``denominators`` as CountCells. Pair,
evidence and attainment coverages are separate exact percentage
metrics, and ``missing_or_insufficient`` is E-V. Nothing is released
without an affirmative M11 history-aware proof bound to the tenant,
cohort, run and an HMAC digest of the exact composition and payload.
Small cells, unsafe complements and boundary cases that would pin a
withheld cell exactly hold the containing projection. A proved
complete projection and a proved definitional-zero unavailable state
remain distinct from withheld.
"""

import hashlib
import hmac
import json
from fractions import Fraction

from .completion import coverage


_FLOOR = 5
_LABELS = {
    "en": {
        "pair_coverage_pct": "Pair coverage",
        "evidence_coverage_pct": "Evidence coverage",
        "attainment_pct": "Attainment",
        "missing_or_insufficient": "Missing or insufficient",
        "withheld": "Suppressed for privacy",
        "unavailable": "Unavailable",
    },
    "ar": {
        "pair_coverage_pct": "تغطية الأزواج",
        "evidence_coverage_pct": "تغطية الدليل",
        "attainment_pct": "البلوغ",
        "missing_or_insufficient": "المفقود أو غير الكافي",
        "withheld": "محجوب لحماية الخصوصية",
        "unavailable": "غير متاح",
    },
}
_ARABIC_DIGITS = str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫")


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _percent(value, language):
    """Exact percentage with server-rounded half-up display."""
    exact = value * 100
    cents = int(exact * 100 + Fraction(1, 2))
    display = f"{cents // 100}.{cents % 100:02d}"
    if language == "ar":
        display_text = display.translate(_ARABIC_DIGITS) + "٪"
    else:
        display_text = display + "%"
    return {
        "exact": str(exact),
        "unit": "%",
        "display": display,
        "display_text": display_text,
        "state": "available",
    }


def _withheld():
    return {"state": "withheld"}


def _valid_proof_key(proof_key):
    if not proof_key or not isinstance(proof_key, (str, bytes)):
        return False
    if isinstance(proof_key, str):
        try:
            proof_key.encode("utf-8")
        except UnicodeEncodeError:
            return False
    return True


def _digest(proof_key, payload):
    """Single proof binding for every surface; text keys are UTF-8 bytes."""
    key = proof_key if isinstance(proof_key, bytes) \
        else proof_key.encode("utf-8")
    return hmac.new(
        key,
        json.dumps(payload, sort_keys=True, ensure_ascii=False,
                   separators=(",", ":")).encode(),
        hashlib.sha256).hexdigest()


def completeness_dashboard(denominators, *, tenant_id=None,
                           cohort_id=None, run_id=None,
                           proof_key=None, disclosure_proof=None,
                           language="en", skill_code=None, period=None,
                           result_status="OK", temporal_state="current"):
    if not isinstance(language, str) or language not in _LABELS \
            or not isinstance(denominators, dict) \
            or set(denominators) != {"E", "K", "V", "A"} \
            or not all(isinstance(value, str) and value
                       for value in (tenant_id, cohort_id, run_id)) \
            or not _valid_proof_key(proof_key) \
            or not isinstance(result_status, str) \
            or result_status not in {
                "OK", "NO_APPROVED_TARGET", "RAW_UNITS_ONLY",
                "BLOCKED_UNSUPPORTED_CLAIM", "INSUFFICIENT_EVIDENCE",
                "REJECTED", "DENIED", "INCOMPATIBLE_GROUPS"} \
            or not isinstance(temporal_state, str) \
            or temporal_state not in {"current", "stale", "superseded"} \
            or (skill_code is not None and not (
                isinstance(skill_code, str) and skill_code)) \
            or (period is not None and not (
                isinstance(period, str) and period)):
        return _withheld()

    # Snapshot the four counts before any proof callback can mutate
    # the caller's mapping.
    e, k, v, a = (denominators[cell] for cell in ("E", "K", "V", "A"))
    if not all(_is_count(value) for value in (e, k, v, a)) \
            or e < 0 or k < 0 or v < 0 or a < 0 \
            or k > e or v > e or a > v:
        return _withheld()

    # Typed status and counts are derived from the same inputs.
    # Contradictory or non-result statuses never release a MetricSet:
    # NO_APPROVED_TARGET and RAW_UNITS_ONLY force V=A=0, and the
    # remaining non-OK statuses are not available aggregate results.
    if result_status in {"REJECTED", "DENIED", "INCOMPATIBLE_GROUPS",
                         "BLOCKED_UNSUPPORTED_CLAIM",
                         "INSUFFICIENT_EVIDENCE"} \
            or (result_status in {"NO_APPROVED_TARGET", "RAW_UNITS_ONLY"}
                and (v != 0 or a != 0)):
        return _withheld()

    complete = e == k == v == a and (e >= _FLOOR or e == 0)
    # Deterministic releasability is decided before proof so a
    # history-aware provider is never consulted for a dashboard that
    # cannot be released. The boundary clauses prevent a withheld
    # small K/A from being pinned exactly by the complement gate.
    if not complete and (
            e - v < _FLOOR or e - k < _FLOOR or v - a < _FLOOR
            or (a < _FLOOR and v <= _FLOOR + 1)
            or (k < _FLOOR and e <= _FLOOR + 1)):
        return _withheld()

    context = {
        "calculation_run_id": run_id,
        "cohort_id": cohort_id,
        "skill_code": skill_code,
        "period": period,
        "result_status": result_status,
        "temporal_state": temporal_state,
    }
    if e == 0:
        candidate = {
            "state": "unavailable",
            "context": context,
            "denominators": {cell: _withheld()
                             for cell in ("E", "K", "V", "A")},
            "metrics": {
                key: {"state": "unavailable", "unit": "%"}
                for key in ("pair_coverage_pct",
                            "evidence_coverage_pct",
                            "attainment_pct")
            },
            "labels": dict(_LABELS[language]),
        }
        candidate["metrics"]["missing_or_insufficient"] = {
            "state": "unavailable", "unit": "count"}
    else:
        denominator_cells = {
            cell: ({"n": n, "state": "available"}
                   if n >= _FLOOR and (e - v >= _FLOOR or complete)
                   else _withheld())
            for cell, n in (("E", e), ("K", k), ("V", v), ("A", a))
        }

        def ratio(numerator, denominator):
            if numerator < _FLOOR or denominator < _FLOOR:
                return _withheld()
            return _percent(
                coverage(denominator, numerator)["value"], language)

        candidate = {
            "state": "available",
            "context": context,
            "denominators": denominator_cells,
            "metrics": {
                "pair_coverage_pct": ratio(k, e),
                "evidence_coverage_pct": ratio(v, e),
                "attainment_pct": ratio(a, v),
                "missing_or_insufficient": (
                    {"n": e - v, "state": "available"}
                    if complete or (
                        e >= _FLOOR and v >= _FLOOR
                        and e - v >= _FLOOR)
                    else _withheld()),
            },
            "labels": dict(_LABELS[language]),
        }

    digest = _digest(
        proof_key, {"counts": [e, k, v, a], "payload": candidate})
    try:
        proved = disclosure_proof is not None and disclosure_proof(
            (tenant_id, cohort_id, run_id, "completeness", digest)
        ) is True
    except Exception:
        proved = False
    if not proved:
        return _withheld()
    return candidate
