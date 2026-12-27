"""T-08 typed findings from already vetted rows and server-resolved references."""
from fractions import Fraction
from datetime import datetime, timezone

from .lifecycle import Finding


def validate_observation(row, *, eligible, instrument, occurrences, items, assessors,
                         bounds, parse, separator, raw_unit=None):
    def reject(code, column=None):
        return Finding(None, None, "rejected", code, column)

    if bounds is None and (not isinstance(raw_unit, str) or not raw_unit.strip()):
        return reject("IMP-ROW-TYPE-INVALID")
    if bounds is not None and raw_unit is not None:
        return reject("IMP-ROW-TYPE-INVALID")
    if not any(row.values()):
        return reject("IMP-ROW-EMPTY")
    member = eligible.get(row.get("trainee_pseudo_id"))
    if not member:
        return reject("EX-NOT-ELIGIBLE", "trainee_pseudo_id")
    if (row.get("instrument_code"), row.get("instrument_version")) != instrument:
        return reject("IMP-ROW-UNKNOWN-INSTRUMENT", "instrument_version"
                      if row.get("instrument_code") == instrument[0] else "instrument_code")
    occasion = row.get("occasion")
    occurrence = occurrences.get(occasion)
    if not occurrence or row.get("assessment_occurrence_id", occurrence) != occurrence:
        return reject("IMP-ROW-UNKNOWN-OCCURRENCE", "assessment_occurrence_id" if occurrence else "occasion")
    item, assessor = row.get("item_code", ""), row.get("assessor_ref", "")
    if item and item not in items:
        return reject("IMP-ROW-UNKNOWN-ITEM", "item_code")
    if assessor and assessor not in assessors:
        return reject("IMP-ROW-TYPE-INVALID", "assessor_ref")
    attempt = row.get("attempt_seq", "")
    try:
        if not attempt.isdecimal() or int(attempt) < 1:
            return reject("IMP-ROW-ATTEMPT-INVALID", "attempt_seq")
        attempt = int(attempt)
    except ValueError:
        return reject("IMP-ROW-ATTEMPT-INVALID", "attempt_seq")
    try:
        when = datetime.fromisoformat(row.get("assessment_timestamp", ""))
        if when.tzinfo is None:
            return reject("IMP-ROW-DATE-AMBIGUOUS", "assessment_timestamp")
        when = when.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return reject("IMP-ROW-DATE-INVALID", "assessment_timestamp")
    status = row.get("result_status")
    if status not in ("submitted", "absent", "invalid", "exempt"):
        return reject("IMP-ROW-ENUM-INVALID", "result_status")
    grain = "assessor" if assessor else "item" if item else "total"
    if row.get("grain", grain) != grain:
        return reject("IMP-ROW-ENUM-INVALID", "grain")
    key = (member, instrument, occurrence, occasion, attempt, grain, item, assessor)
    try:
        score = parse(row.get("raw_score"), decimal_sep=separator)
    except ValueError:
        return reject("EX-AMBIGUOUS-DECIMAL", "raw_score")
    if score is None:
        reason = {"pre": "EX-MISSING-PRE", "post": "EX-MISSING-POST"}.get(occasion)
        if not reason:
            return reject("IMP-ROW-TYPE-INVALID", "raw_score")
        return Finding(key, (None, when, status), "missing_incomplete", reason, "raw_score")
    if status != "submitted":
        return reject("IMP-ROW-TYPE-INVALID", "result_status")
    def rational(number):
        if isinstance(number, (str, float)):
            return Fraction(str(number))
        return Fraction(number.numerator, number.denominator)
    if bounds is None:
        if not isinstance(raw_unit, str) or not raw_unit.strip():
            return reject("IMP-ROW-TYPE-INVALID")
        return Finding(key, (score, when))
    if raw_unit is not None:
        return reject("IMP-ROW-TYPE-INVALID")
    if not rational(bounds[0]) <= rational(score) <= rational(bounds[1]):
        return reject("EX-INVALID-RANGE", "raw_score")
    return Finding(key, (score, when))
