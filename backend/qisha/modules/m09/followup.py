"""Follow-up rules that need no database. They state no cause and no value."""

from datetime import UTC

COMPARED = ("instruments", "skills", "targets")
ABSENCE_CODES = frozenset({"no_measurement", "cohort_unavailable", "instrument_unavailable"})
# QISHA-CR-S2-BL-010-001 v1.3.6: id, version, decision, baseline, source digest.
ABSENCE_CATALOGUE = (
    "m15.followup_absence", "1.2.0", "PR43-PO-functional-approval", "M15 1.1.0",
    "9d28a4d04f6ce5cdaa9734fa00d29548291e15dcf66340591de53946a5f08cf7",
)


def same_versions(first, second):
    return all(first.get(kind) == second.get(kind) for kind in COMPARED)


def measured_label(*, baseline, outcome, value, measured, start, end):
    """Label a measured outcome (AC-024, AC-119). It describes; it proves no effect.

    Only the assessment times count, never the time of calculation or storage.
    The declared window is read as UTC dates.
    """
    comparable = (same_versions(baseline, outcome) and value is not None and measured is not None
                  and start <= measured[0].astimezone(UTC).date() and measured[1].astimezone(UTC).date() <= end)
    return "descriptive" if comparable else "inconclusive"


def projection(*, identifier, action_id, declared_at, start, end, baseline_run_id, recorded):
    """Follow-up fields that disclose nothing derived from a measurement.

    The outcome, its label and any comparison stay withheld, because M11 holds no
    release that covers a follow-up.
    """
    return {
        "id": identifier, "action_id": action_id,
        "declared_at": declared_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "baseline_run_id": baseline_run_id, "version": 2 if recorded else 1,
    }


def etag(response):
    return f'"{response["version"]}"'
