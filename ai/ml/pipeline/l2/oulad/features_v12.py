"""v1.18: point-in-time day-28 feature extraction for Feature Dictionary 1.2 (PROPOSED; not part of the locked v1.16 configuration).
One function, one enrollment, no outcome: extract() refuses any key it does not know, so final_result, unregistration dates, scores, identifiers and demographics
cannot reach a feature. A record dated d is visible only when d + lag <= cutoff. Unknown stays None and is never turned into zero. Standard library only."""
import hashlib
import json
import math

import activity_state as st

CUTOFF = 28
POLICIES = ("SUM_ALL_ROWS", "DROP_EXACT_DUPLICATES", "MAX_PER_SITE_DAY")
ENROLLMENT_KEYS = ("registration_day", "activity", "submissions", "submission_coverage")
ASSESSMENT_KEYS = ("id", "deadline")
SUBMISSION_KEYS = ("assessment", "day", "banked")


class Refused(ValueError):
    pass


def eligible(registration_day, unregistration_day, cutoff=CUTOFF, lag=0):
    """Cohort rule, kept OUTSIDE extract() because it reads the unregistration date: True / False / None (registration unknown)."""
    if registration_day is None:
        return None
    if registration_day + lag > cutoff:
        return False
    return not (unregistration_day is not None and unregistration_day <= cutoff)


def daily(activity, lag=0, cutoff=CUTOFF, policy="SUM_ALL_ROWS"):
    """{day: clicks} of the rows visible at the cutoff, under the duplicate policy. activity: (day, site, clicks) rows."""
    if policy not in POLICIES:
        raise Refused("duplicate_policy_unknown")
    rows = [(d, s, c) for d, s, c in activity if d is not None and d + lag <= cutoff]
    if policy == "DROP_EXACT_DUPLICATES":
        rows = sorted(set(rows), key=repr)
    elif policy == "MAX_PER_SITE_DAY":
        top = {}
        for d, s, c in rows:
            top[(d, s)] = max(c, top.get((d, s), c))
        rows = [(d, s, c) for (d, s), c in top.items()]
    out = {}
    for d, _s, c in rows:
        out[d] = out.get(d, 0) + c
    return out


def _mean(v):
    return sum(v) / len(v)


def _std(v):
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / len(v))


def _slope(v):
    mx, my = (len(v) - 1) / 2, _mean(v)
    return sum((i - mx) * (y - my) for i, y in enumerate(v)) / sum((i - mx) ** 2 for i in range(len(v)))


def extract(enrollment, assessments, *, module_coverage, min_coverage, lag=0, cutoff=CUTOFF, policy="SUM_ALL_ROWS"):
    """-> (activity state, {feature_id: value or None}) for an ELIGIBLE enrollment.
    enrollment: registration_day, activity [(day, site, clicks)] or None, submissions [{assessment, day, banked}], submission_coverage (bool).
    assessments: [{id, deadline}] of the module-presentation; deadlines are assumed published in advance (research assumption)."""
    if set(enrollment) - set(ENROLLMENT_KEYS):
        raise Refused("unexpected_enrollment_field:" + ",".join(sorted(set(enrollment) - set(ENROLLMENT_KEYS))))
    for a in assessments:
        if set(a) - set(ASSESSMENT_KEYS):
            raise Refused("unexpected_assessment_field")
    for s in enrollment["submissions"]:
        if set(s) - set(SUBMISSION_KEYS):
            raise Refused("unexpected_submission_field")
    reg, lim = enrollment["registration_day"], cutoff - lag
    if reg is None or reg + lag > cutoff:
        raise Refused("enrollment_not_eligible")
    f = {k: None for k in IDS}
    per = None if enrollment["activity"] is None else daily(enrollment["activity"], lag, cutoff, policy)
    mine = None if per is None else {d: c for d, c in per.items() if d >= reg}
    state, _ = st.activity_state(True, None if mine is None else len(mine), module_coverage, min_coverage)
    f["F-T01-ACT-DAYS"] = None if not per else len(mine)  # historical v1.16 semantics: unknown when there is no visible row at all
    banked_unknown = any(s["banked"] is None for s in enrollment["submissions"])
    covered = bool(enrollment["submission_coverage"]) and not banked_unknown
    seen = {}
    for s in sorted(enrollment["submissions"], key=lambda s: (s["assessment"], s["day"] if s["day"] is not None else 10 ** 9)):
        if s["day"] is not None and s["day"] + lag <= cutoff and s["banked"] == 0:
            seen.setdefault(s["assessment"], s["day"])
    f["F-T01-SUBMITTED"] = len(seen) if covered else None

    if state in (st.POSITIVE, st.ZERO):
        start = max(1, reg)
        days = sorted(d for d in mine if d >= start)
        weeks = [w for w in range(4) if 7 * (w + 1) <= lim]  # only weeks fully observable at the cutoff
        wd = [sum(1 for d in days if 7 * w < d <= 7 * (w + 1)) for w in range(4)]
        wc = [sum(c for d, c in mine.items() if 7 * w < d <= 7 * (w + 1)) for w in range(4)]
        for w in range(4):
            f["F1-WK%d-DAYS" % (w + 1)] = wd[w] if w in weeks else None
            f["F4-WK%d-CLICKS" % (w + 1)] = wc[w] if w in weeks else None
        f["F1-ACT-DAYS-OBS"] = len(mine)
        f["F1-ACT-WEEKS"] = sum(1 for w in weeks if wd[w] > 0)
        span = lim - start + 1
        if span > 0:
            f["F1-ACT-FREQ"] = len(days) / span
            edges = [start - 1] + days + [lim + 1]
            gaps = [b - a - 1 for a, b in zip(edges, edges[1:])]
            f["F1-MAX-GAP"] = max(gaps)
            f["F2-INACTIVE-RUNS"] = sum(1 for g in gaps if g >= 7)
        f["F1-RECENCY"] = (lim - max(mine)) if mine else None
        if len(weeks) >= 2:
            v = [wd[w] for w in weeks]
            half = len(v) // 2
            f["F2-DAYS-CHANGE"] = _mean(v[-half:]) - _mean(v[:half])
            f["F2-DECLINE"] = 1 if f["F2-DAYS-CHANGE"] < 0 else 0
            f["F2-TREND"] = _slope(v)
            f["F2-WEEKLY-SD"] = _std(v)
            c = [wc[w] for w in weeks]
            f["F4-CLICK-CHANGE"] = _mean(c[-half:]) - _mean(c[:half])
        total = sum(mine.values())
        f["F4-CLICKS"] = total
        f["F4-CLICKS-PER-DAY"] = (total / len(mine)) if mine else None
        f["F4-CLICK-CV"] = (_std(list(mine.values())) / _mean(list(mine.values()))) if len(mine) > 1 and total > 0 else None

    f["F5-ZERO-ACTIVITY"] = {st.ZERO: 1, st.POSITIVE: 0}.get(state)
    f["F5-COVERAGE-UNCERTAIN"] = 1 if state == st.UNCERTAIN else 0

    if covered:
        banked = {s["assessment"] for s in enrollment["submissions"] if s["banked"] == 1 and (s["day"] is None or s["day"] + lag <= cutoff)}  # a later-dated record is not yet known
        due = sorted((a for a in assessments if a["deadline"] is not None and a["deadline"] + lag <= cutoff and a["id"] not in banked),
                     key=lambda a: (a["deadline"], a["id"]))  # a deadline that has not passed (observably) is never "missed"
        done = [a for a in due if a["id"] in seen]
        f["F3-DUE"], f["F3-SUBMITTED-DUE"], f["F3-MISSED"] = len(due), len(done), len(due) - len(done)
        f["F5-NOTHING-DUE"] = 0 if due else 1
        if due:
            ontime = sum(1 for a in done if seen[a["id"]] <= a["deadline"])
            f["F3-SUBMIT-RATE"] = len(done) / len(due)
            f["F3-ONTIME"], f["F3-ONTIME-RATE"] = ontime, ontime / len(due)
            f["F3-LATE"] = len(done) - ontime
            f["F3-LAST-DUE-SUBMITTED"] = 1 if due[-1]["id"] in seen else 0
        if done:
            f["F3-MEAN-DELAY"] = _mean([seen[a["id"]] - a["deadline"] for a in done])
    return state, f


# ---------------------------------------------------------------- dictionary 1.2 (single source of truth for the TSV and the experiments)
FIELDS = ("feature_id", "group", "name", "description", "source", "definition", "dtype", "window", "event_time", "availability_time", "missing", "zero", "duplicates",
          "eligibility", "leakage_risk", "assumptions", "transferability", "validation_tests", "status")
_VLE = ("studentVle.date,id_site,sum_click", "activity day", "day + lag <= 28")
_SUB = ("studentAssessment.date_submitted,is_banked; assessments.date", "submission day / deadline", "day + lag <= 28; deadline + lag <= 28")
_T = "tests/oulad/test_features_v118.py"


def _f(fid, group, name, definition, src, window="registration..(28-lag)", dtype="int", missing="None when activity is not observable (uncertain/unknown coverage)",
       zero="0 when coverage is demonstrated and no row is visible", dup="insensitive (distinct days)", leak="low", assume="export is complete for logged courses",
       transfer="LMS_DEPENDENT", status="EXPLORATORY", description=None):
    return dict(zip(FIELDS, (fid, group, name, description or name, src[0], definition, dtype, window, src[1], src[2], missing, zero, dup,
                             "registered by day 28-lag and not withdrawn by day 28", leak, assume, transfer, _T, status)))


_SUBKW = dict(missing="None when submission coverage or banked status is unknown", zero="0 = nothing submitted among observable items", dup="first submission per assessment",
              assume="deadlines published before the cutoff", transfer="ASSESSMENT_SYSTEM_DEPENDENT", status="CONDITIONAL")
_RATE = dict(_SUBKW, dtype="float", zero="0 = none of the due items", missing="None when nothing is due (denominator 0) or coverage unknown")
_CLK = dict(dup="SENSITIVE to the duplicate policy", transfer="SOURCE_SPECIFIC", status="CONDITIONAL")

DICTIONARY = [
    _f("F-T01-ACT-DAYS", "F0", "active days (historical)", "distinct days >= registration with a visible row; None when no row at all", _VLE, status="APPROVED",
       missing="None when no visible row (v1.16 semantics, kept)", zero="0 only when rows exist solely before registration"),
    _f("F-T01-SUBMITTED", "F0", "submissions (historical)", "distinct non-banked assessments submitted and visible", _SUB, status="APPROVED",
       missing="None when coverage or banked status unknown", zero="0 = none visible", dup="distinct assessments", transfer="ASSESSMENT_SYSTEM_DEPENDENT"),
    _f("F1-ACT-DAYS-OBS", "F1", "active days with coverage semantics", "as ACT-DAYS but 0 when coverage is demonstrated", _VLE),
    _f("F1-ACT-WEEKS", "F1", "active weeks", "fully observable course weeks 1-4 with >= 1 active day", _VLE, window="days 1..28-lag"),
    _f("F1-ACT-FREQ", "F1", "activity frequency", "active days from max(1,registration) / observable days", _VLE, dtype="float"),
    _f("F1-RECENCY", "F1", "days since last activity", "(28-lag) - last visible active day", _VLE, missing="None when there is no active day or no coverage", zero="0 = active on the last visible day"),
    _f("F1-MAX-GAP", "F1", "longest inactive gap", "longest run of days without activity in the observable window", _VLE, zero="whole window when no activity"),
] + [_f("F1-WK%d-DAYS" % w, "F1", "active days in week %d" % w, "distinct active days in days %d-%d" % (7 * w - 6, 7 * w), _VLE, window="days %d..%d" % (7 * w - 6, 7 * w),
        missing="None when the week is not fully observable at this lag, or no coverage") for w in (1, 2, 3, 4)] + [
    _f("F2-DAYS-CHANGE", "F2", "early-to-late change", "mean weekly active days of the later half minus the earlier half of observable weeks", _VLE, dtype="float", window="observable weeks", missing="None with fewer than 2 observable weeks or no coverage"),
    _f("F2-DECLINE", "F2", "participation decline", "1 if F2-DAYS-CHANGE < 0", _VLE, window="observable weeks"),
    _f("F2-TREND", "F2", "engagement trend", "least-squares slope of weekly active days", _VLE, dtype="float", window="observable weeks"),
    _f("F2-WEEKLY-SD", "F2", "activity variability", "population SD of weekly active days", _VLE, dtype="float", window="observable weeks"),
    _f("F2-INACTIVE-RUNS", "F2", "inactive periods", "number of gaps of >= 7 days", _VLE),
    _f("F3-DUE", "F3", "assessments due", "assessments with deadline + lag <= 28, minus the learner's banked ones", _SUB, **_SUBKW),
    _f("F3-SUBMITTED-DUE", "F3", "due assessments submitted", "due items with a visible non-banked submission", _SUB, **_SUBKW),
    _f("F3-SUBMIT-RATE", "F3", "submission rate", "numerator F3-SUBMITTED-DUE; denominator F3-DUE", _SUB, **_RATE),
    _f("F3-ONTIME", "F3", "on-time submissions", "due items submitted on or before the deadline", _SUB, **dict(_SUBKW, missing="None when nothing is due or coverage unknown")),
    _f("F3-ONTIME-RATE", "F3", "on-time rate", "numerator F3-ONTIME; denominator F3-DUE", _SUB, **_RATE),
    _f("F3-LATE", "F3", "late submissions", "due items submitted after the deadline and visible", _SUB, **dict(_SUBKW, missing="None when nothing is due or coverage unknown")),
    _f("F3-MEAN-DELAY", "F3", "mean submission delay", "mean(submission day - deadline) over submitted due items; negative = early", _SUB, **dict(_RATE, missing="None when nothing was submitted", zero="0 = on the deadline")),
    _f("F3-MISSED", "F3", "missed so far", "F3-DUE - F3-SUBMITTED-DUE (not submitted as observed at the cutoff)", _SUB, **_SUBKW),
    _f("F3-LAST-DUE-SUBMITTED", "F3", "latest due item submitted", "1 if the due item with the latest deadline was submitted", _SUB, **dict(_SUBKW, missing="None when nothing is due or coverage unknown")),
    _f("F4-CLICKS", "F4", "total clicks", "sum of clicks of visible rows >= registration", _VLE, **_CLK),
    _f("F4-CLICKS-PER-DAY", "F4", "clicks per active day", "F4-CLICKS / active days", _VLE, dtype="float", **_CLK),
] + [_f("F4-WK%d-CLICKS" % w, "F4", "clicks in week %d" % w, "sum of clicks in days %d-%d" % (7 * w - 6, 7 * w), _VLE, window="days %d..%d" % (7 * w - 6, 7 * w), **_CLK) for w in (1, 2, 3, 4)] + [
    _f("F4-CLICK-CV", "F4", "click variability", "SD / mean of daily clicks over active days", _VLE, dtype="float", **_CLK),
    _f("F4-CLICK-CHANGE", "F4", "click trend", "later-half minus earlier-half mean weekly clicks", _VLE, dtype="float", window="observable weeks", **_CLK),
    _f("F5-ZERO-ACTIVITY", "F5", "zero observed activity", "1 if ZERO_OBSERVED_ACTIVITY, 0 if positive", _VLE, missing="None when coverage is uncertain or unknown", zero="0 = activity observed",
       assume="module coverage level (owner decision)"),
    _f("F5-COVERAGE-UNCERTAIN", "F5", "coverage uncertain", "1 if no row and module coverage below the level", _VLE, missing="never", zero="0 = not uncertain", transfer="GENERAL"),
    _f("F5-NOTHING-DUE", "F5", "nothing due", "1 if the observable due set is empty", _SUB, **dict(_SUBKW, missing="None when coverage unknown", zero="0 = something was due")),
]
IDS = tuple(d["feature_id"] for d in DICTIONARY)
GROUPS = {g: tuple(d["feature_id"] for d in DICTIONARY if d["group"] == g) for g in ("F0", "F1", "F2", "F3", "F4", "F5")}

NOT_IMPLEMENTED = [  # recorded in the dictionary so that nobody adds them silently
    ("F6-EARLY-SCORE", "F6", "UNAVAILABLE", "grade publication time is not recorded; extract() refuses score fields"),
    ("X-REG-DAY", "context", "REJECTED", "registration timing stays eligibility only"),
    ("X-MODULE", "context", "REJECTED", "module identity does not transfer"),
    ("X-DEMOGRAPHIC", "context", "REJECTED", "needs a separate fairness approval"),
    ("X-OPPORTUNITY", "context", "UNAVAILABLE", "OULAD records no opportunity days"),
]


def dictionary_tsv():
    rows = [list(FIELDS)] + [[str(d[k]) for k in FIELDS] for d in DICTIONARY]
    for fid, group, status, why in NOT_IMPLEMENTED:
        rows.append([fid, group, fid, why] + ["-"] * (len(FIELDS) - 5) + [status])
    return "".join("\t".join(r) + "\n" for r in rows)


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def config(lag=0, policy="SUM_ALL_ROWS", min_coverage=0.5, cutoff=CUTOFF):
    return {"cutoff": cutoff, "lag": lag, "policy": policy, "min_coverage": min_coverage, "features": list(IDS),
            "dictionary_sha256": hashlib.sha256(dictionary_tsv().encode("utf-8")).hexdigest()}


def manifest(cfg, rows, source_sha256):
    """Content address of one snapshot: configuration, source release and every row. rows: [(key, state, features)]."""
    body = [[k, s, [f[i] for i in cfg["features"]]] for k, s, f in sorted(rows, key=lambda r: r[0])]
    return {"config_sha256": _sha(cfg), "source_sha256": source_sha256, "rows": len(body), "matrix_sha256": _sha(body)}
