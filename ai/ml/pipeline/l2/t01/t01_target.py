"""ML-040-B (v2): synthetic T01-R target, eligibility and time-safe feature verification (local, stdlib only, exact arithmetic).

Four separate stages, each a pure function of the events, so a later source release can never rewrite an earlier result:
  1. eligibility_at(as_of)      - cohort membership from knowledge whose verified available_time <= as_of (as_of = day 28 freezes the cohort)
  2. features_at_cutoff         - features from events verified as known at the cutoff; never reads withdrawals, labels or later events
  3. label_state(as_of)         - future label from events known by as_of, with actual label-availability and follow-up coverage
  4. label maturity             - a label is observable only when as_of >= horizon AND >= the proven label-availability day
Input: clean enrollment events (ML-031-B output shape) plus a per-enrollment context. Fictional data only. No training, no model.
Rules follow contracts/t01/OutcomeSpec.md and contracts/feature-dictionary.tsv v1.1."""
from fractions import Fraction

PIPELINE_VERSION = "ml-040-b/4"
CUTOFF = 28  # end of day 28 of the enrollment's own presentation clock (inclusive)
EVENT_TYPES = ("registration", "withdrawal", "vle_activity", "vle_opportunity", "assessment_submission")
VALUE_EVENTS = ("vle_activity", "vle_opportunity", "assessment_submission")
FEATURES = ("F-T01-ACT-DAYS", "F-T01-ACT-EXPOSURE", "F-T01-SUBMITTED")  # CONDITIONAL_T01_R admissions only
NEVER_FEATURES = ("F-T01-REG-DAY", "F-T01-ACT-OPP", "F-T01-CTX", "F-T01-GRADE")
FORBIDDEN_KEYS = {"final_result", "grade", "score", "assessment_score", "tenant_id", "tenant", "roster", "intervention_review",
                  "interventionreview", "nlp", "text", "outcome", "label"}
CTX_BOOL = ("clock_verified", "followup_coverage_verified", "activity_coverage_verified", "submission_coverage_verified")
CTX_KEYS = set(CTX_BOOL) | {"horizon_day", "label_available_day", "presentation_key", "learner_key", "target_definition"}
EVENT_KEYS = {"enrollment_key", "event_type", "event_time", "available_time", "source_grain_key", "value", "time_verified"}
STATES = ("ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE", "EXCLUDED_WITHDREW_BEFORE_CUTOFF", "UNKNOWN_ELIGIBILITY", "UNKNOWN_LABEL",
          "REJECTED_DEFINITION")


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _ident(x):
    return isinstance(x, str) and x != "" and x == x.strip()


def _row(key, state, label, features, reasons, diag=None):
    return {"enrollment_key": key, "state": state, "label": label, "features": features, "reasons": reasons, "diagnostics": diag or {}}


def _refuse(key, reason):
    return _row(key, "REJECTED_DEFINITION", None, {}, {"definition": reason})


def check_request(requested):
    """Refuse any feature outside the admitted set (REG-DAY, ACT-OPP, CTX, GRADE and unknown ids are never inputs)."""
    if not isinstance(requested, (tuple, list)) or any(f not in FEATURES for f in requested) or len(set(requested)) != len(requested):
        raise ValueError("feature_not_admitted")
    return list(requested)


def validate_input(key, events, ctx):
    """Reason the input is malformed or inconsistent, else None. Reasons are fixed strings; values never appear."""
    if not _ident(key) or not isinstance(events, list) or not isinstance(ctx, dict):
        return "malformed_input"
    if set(ctx) - CTX_KEYS:
        forbidden = any(str(k).lower() in FORBIDDEN_KEYS for k in ctx)
        return "forbidden_field" if forbidden else "unknown_context_field"
    if ctx.get("target_definition", "withdrawal_after_day28") != "withdrawal_after_day28":
        return "different_target_definition"
    if any(not isinstance(ctx.get(f, False), bool) for f in CTX_BOOL):
        return "malformed_context"
    if any(ctx.get(f) is not None and not _isint(ctx.get(f)) for f in ("horizon_day", "label_available_day")):
        return "malformed_context"
    if any(ctx.get(f) is not None and not _ident(ctx.get(f)) for f in ("presentation_key", "learner_key")):
        return "malformed_context"
    seen = {}
    for e in events:
        if not isinstance(e, dict):
            return "malformed_event"
        if any(str(k).lower() in FORBIDDEN_KEYS for k in e):
            return "forbidden_field"
        if set(e) - EVENT_KEYS:
            return "malformed_event"
        if e.get("event_type") not in EVENT_TYPES:
            return "unknown_event_type"
        if e.get("enrollment_key") != key:
            return "inconsistent_enrollment_key"
        if not _ident(e.get("source_grain_key")):
            return "malformed_event"
        et, at = e.get("event_time"), e.get("available_time")
        if any(x is not None and not _isint(x) for x in (et, at)) or "event_time" not in e or "available_time" not in e:
            return "malformed_timestamp"
        if et is not None and at is not None and at < et:
            return "available_before_event"
        if "time_verified" in e and (not isinstance(e["time_verified"], bool) or e["time_verified"] != (et is not None and at is not None)):
            return "inconsistent_time_verified"
        v = e.get("value")
        if e["event_type"] in VALUE_EVENTS:
            if v is not None and (not _isint(v) or v < 0):
                return "malformed_value"
        elif v is not None:
            return "value_on_valueless_event"
        sig = (e["event_type"], e["source_grain_key"], at)  # versions of one grain differ by verified available_time (late corrections)
        payload = (et, v)
        if seen.setdefault(sig, payload) != payload:
            return "conflicting_duplicate_grain"
    return None


def as_of_view(events, asof):
    """Knowledge of the events as it stood at `asof`. A late correction of the same source grain (a later verified available_time) is
    invisible before its availability day, so an older as-of snapshot is never rewritten; from that day on it supersedes the older
    version. Versions with unverified availability are kept as-is (they can only make results unknown, never known)."""
    best, rest = {}, []
    for e in events:
        at = e.get("available_time")
        if _isint(at) and e.get("time_verified", True) is not False:
            if at > asof:
                continue  # not yet available at asof
            sig = (e["event_type"], e["source_grain_key"])
            if sig not in best or at > best[sig]["available_time"]:
                best[sig] = e
        else:
            rest.append(e)
    return list(best.values()) + rest


def _known(e, asof):
    """Verified availability by `asof`: the only way an event enters knowledge. Unverified availability is never known."""
    at = e.get("available_time")
    return _isint(at) and at <= asof and e.get("time_verified", True) is not False


def eligibility_at(events, ctx, asof):
    """Stage 1. Returns (state, reasons, registration_day). Uses only events known by `asof`; later or unverified-availability events
    (including late conflicting registrations and unverified withdrawals) cannot change the result at `asof`."""
    horizon = ctx.get("horizon_day")
    if not ctx.get("clock_verified") or not _isint(horizon) or horizon <= CUTOFF:
        return "UNKNOWN_ELIGIBILITY", {"eligibility": "clock_or_horizon_unverified"}, None
    regs = [e for e in events if e["event_type"] == "registration" and _known(e, asof) and _isint(e.get("event_time"))]
    if not regs:
        return "UNKNOWN_ELIGIBILITY", {"eligibility": "registration_absent_or_unverified"}, None
    if len({(e["event_time"], e["source_grain_key"]) for e in regs}) > 1:
        return "UNKNOWN_ELIGIBILITY", {"eligibility": "conflicting_registration"}, None
    reg = regs[0]
    if reg["available_time"] > CUTOFF or reg["event_time"] > CUTOFF:
        return "UNKNOWN_ELIGIBILITY", {"eligibility": "registration_not_known_by_cutoff"}, None
    wds = [e for e in events if e["event_type"] == "withdrawal" and _known(e, asof)]
    if any(not _isint(e.get("event_time")) for e in wds):
        return "UNKNOWN_ELIGIBILITY", {"eligibility": "withdrawal_time_unverified"}, None
    if any(e["event_time"] <= CUTOFF for e in wds):
        return "EXCLUDED_WITHDREW_BEFORE_CUTOFF", {"cohort": "withdrew_on_or_before_cutoff"}, None
    return "ELIGIBLE", {}, reg["event_time"]


def _window(events, typ, reg_day):
    """Events of `typ` known at the cutoff and inside [registration, cutoff]. Returns (events, unknown_flag).
    An event is ignored (not unknown) when it provably cannot be known at the cutoff: verified availability or event time after the
    cutoff. It makes the feature unknown only when its timing is unverified AND it could still fall inside the window."""
    out, unknown = [], False
    for e in events:
        if e["event_type"] != typ:
            continue
        et, at = e.get("event_time"), e.get("available_time")
        if (_isint(at) and at > CUTOFF) or (_isint(et) and et > CUTOFF):
            continue  # future by event time or first visible after the cutoff: invisible at the cutoff, whatever else is unknown
        if et is None or at is None or e.get("time_verified", True) is False:
            unknown = True
            continue
        if et < reg_day:
            continue  # before registration: no provenance, excluded
        out.append(e)
    return out, unknown


def features_at_cutoff(events, ctx, reg_day, requested=FEATURES, tainted=frozenset()):
    """Stage 2. Depends only on cutoff-known activity/opportunity/submission events and the coverage flags; never on withdrawals."""
    f, why = {}, {}
    act, act_unknown = _window(events, "vle_activity", reg_day)
    opp, opp_unknown = _window(events, "vle_opportunity", reg_day)
    cov = ctx.get("activity_coverage_verified") is True
    opp_missing = any(e.get("value") is None for e in opp)
    opp_days = {e["event_time"] for e in opp if _isint(e.get("value")) and e["value"] > 0}  # zero or unknown never creates a denominator day
    opp_ok = not (opp_unknown or opp_missing or "vle_opportunity" in tainted)
    act_missing = any(e.get("value") is None for e in act)
    active_days = {e["event_time"] for e in act if _isint(e.get("value")) and e["value"] > 0}
    days = None
    if not cov:
        why["F-T01-ACT-DAYS"] = "coverage_unverified"
    elif "vle_activity" in tainted:
        why["F-T01-ACT-DAYS"] = "quarantined_event_may_hide_signal"
    elif act_unknown or act_missing:
        why["F-T01-ACT-DAYS"] = "unverified_or_missing_activity_event"
    elif not active_days and not (opp_ok and opp_days):
        why["F-T01-ACT-DAYS"] = "zero_without_verified_opportunity"
    else:
        days = len(active_days)
    f["F-T01-ACT-DAYS"] = days
    if days is None:
        f["F-T01-ACT-EXPOSURE"], why["F-T01-ACT-EXPOSURE"] = None, "unknown_input"
    elif not opp_ok:
        f["F-T01-ACT-EXPOSURE"], why["F-T01-ACT-EXPOSURE"] = None, "unknown_input"
    elif not opp_days:
        f["F-T01-ACT-EXPOSURE"], why["F-T01-ACT-EXPOSURE"] = None, "zero_or_unverified_opportunities"
    elif not active_days <= opp_days:
        f["F-T01-ACT-EXPOSURE"], why["F-T01-ACT-EXPOSURE"] = None, "activity_outside_opportunity_window"
    else:
        r = Fraction(days, len(opp_days))
        f["F-T01-ACT-EXPOSURE"] = "%d/%d" % (r.numerator, r.denominator)
    subs, sub_unknown = _window(events, "assessment_submission", reg_day)
    grains = {e["source_grain_key"] for e in subs}
    if ctx.get("submission_coverage_verified") is not True:
        f["F-T01-SUBMITTED"], why["F-T01-SUBMITTED"] = None, "coverage_unverified"
    elif "assessment_submission" in tainted:
        f["F-T01-SUBMITTED"], why["F-T01-SUBMITTED"] = None, "quarantined_event_may_hide_signal"
    elif sub_unknown or any(e.get("value") is None for e in subs):
        f["F-T01-SUBMITTED"], why["F-T01-SUBMITTED"] = None, "unverified_submission_event"
    else:
        f["F-T01-SUBMITTED"] = len(grains)
    return {k: f[k] for k in requested}, {k: v for k, v in why.items() if k in requested}


def label_maturity(ctx, asof):
    """Stage 4. (mature, reason). A label needs the horizon reached AND the proven day the follow-up outcome became available."""
    horizon, avail = ctx.get("horizon_day"), ctx.get("label_available_day")
    if asof < horizon:
        return False, "label_not_yet_observable"
    if not _isint(avail):
        return False, "label_availability_unproven"
    if asof < avail:
        return False, "label_not_yet_available"
    return True, None


def label_state(events, ctx, asof, tainted=frozenset()):
    """Stage 3. (label, reason) for an eligible enrollment from knowledge known by `asof`.
    Maturity applies to EVERY label, positive and negative alike: nothing about the future label (not even a positive) is visible before
    the horizon has passed and the proven label-availability day has been reached."""
    horizon = ctx["horizon_day"]
    if asof < horizon:
        return None, "label_not_yet_observable"
    mature, why = label_maturity(ctx, asof)
    if not mature:
        return None, why
    wds = [e for e in events if e["event_type"] == "withdrawal"]
    pending = [e for e in wds if not _known(e, asof) and not (_isint(e.get("available_time")) and e["available_time"] > asof)]
    if any(_known(e, asof) and _isint(e.get("event_time")) and CUTOFF < e["event_time"] <= horizon for e in wds):
        return 1, None  # a verified, known post-cutoff withdrawal inside the horizon is a label whatever else is pending
    if pending:
        return None, "withdrawal_availability_unverified"
    if "withdrawal" in tainted:
        return None, "withdrawal_quarantined"
    if not ctx.get("followup_coverage_verified"):
        return None, "followup_coverage_unproven"
    return 0, None


def classify(key, events, ctx, as_of=None, requested=FEATURES, tainted=frozenset()):
    """Compose the four stages for one enrollment. `as_of` = knowledge day for cohort and label (default: the horizon, i.e. the final
    version); `as_of=CUTOFF` reproduces the frozen cohort. Features always use cutoff knowledge only."""
    try:
        check_request(requested)
    except ValueError:
        return _refuse(key, "feature_not_admitted")
    bad = validate_input(key, events, ctx)
    if bad:
        return _refuse(key, bad)
    if not isinstance(tainted, (set, frozenset, tuple, list)) or any(x not in EVENT_TYPES for x in tainted):
        return _refuse(key, "malformed_taint")
    tainted = frozenset(tainted)
    diag = {"presentation_key": ctx.get("presentation_key"), "learner_key": ctx.get("learner_key")}  # diagnostics/split only
    horizon = ctx.get("horizon_day")
    if not ctx.get("clock_verified") or not _isint(horizon) or horizon <= CUTOFF:
        return _row(key, "UNKNOWN_ELIGIBILITY", None, {}, {"eligibility": "clock_or_horizon_unverified"}, diag)
    asof = horizon if as_of is None else as_of
    if not _isint(asof) or asof < CUTOFF:
        return _refuse(key, "invalid_as_of")
    state, reasons, reg_day = eligibility_at(as_of_view(events, asof), ctx, asof)
    if state != "ELIGIBLE":
        return _row(key, state, None, {}, reasons, diag)
    cut = as_of_view(events, CUTOFF)
    c_state, _, c_reg = eligibility_at(cut, ctx, CUTOFF)
    if c_state != "ELIGIBLE":  # cohort frozen at the cutoff: a correction first available later never makes a member of an earlier cohort
        return _row(key, "UNKNOWN_ELIGIBILITY", None, {}, {"eligibility": "registration_not_known_by_cutoff"}, diag)
    feats, freasons = features_at_cutoff(cut, ctx, c_reg, requested, tainted)
    label, why = label_state(as_of_view(events, asof), ctx, asof, tainted)
    if label == 1:
        return _row(key, "ELIGIBLE_POSITIVE", 1, feats, freasons, diag)
    if label == 0:
        return _row(key, "ELIGIBLE_NEGATIVE", 0, feats, freasons, diag)
    return _row(key, "UNKNOWN_LABEL", None, feats, dict(freasons, label=why), diag)


def build_cohort(events, contexts, as_of=None, taint=None):
    """Rows for every enrollment in `contexts`; events for unknown enrollments are reported, not guessed."""
    by = {}
    for e in events:
        by.setdefault(e.get("enrollment_key") if isinstance(e, dict) else None, []).append(e)
    taint = taint or {}
    rows = [classify(k, by.get(k, []), contexts[k], as_of, tainted=taint.get(k, frozenset())) for k in sorted(contexts)]
    stray = sorted(str(k) for k in by if k not in contexts)
    learners = {}
    for r in rows:
        lk = r["diagnostics"].get("learner_key")
        if lk is not None:
            learners.setdefault(lk, set()).add(r["diagnostics"].get("presentation_key"))
    return {"pipeline_version": PIPELINE_VERSION, "rows": rows, "orphan_enrollments": stray,
            "multi_presentation_learners": sorted(k for k, v in learners.items() if len(v) > 1)}


def load_taint(lines):
    """Parse ML-031-B taint.jsonl rows into {enrollment_key: frozenset(event_types)}. Malformed rows fail closed."""
    out = {}
    for row in lines:
        if not isinstance(row, dict) or set(row) != {"enrollment_key", "event_type"} or row["event_type"] not in EVENT_TYPES or not _ident(row["enrollment_key"]):
            raise ValueError("taint_row_malformed")
        out.setdefault(row["enrollment_key"], set()).add(row["event_type"])
    return {k: frozenset(v) for k, v in out.items()}
