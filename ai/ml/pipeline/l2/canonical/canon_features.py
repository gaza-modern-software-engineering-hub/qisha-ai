"""v1.20: feature snapshots from canonical records at a cut-off. Standard library only.

States per feature: OBSERVED (value from records), OBSERVED_ZERO (zero, and the source is declared complete for this learner), UNKNOWN (the source exists but nothing says that an
absence is a real zero), UNAVAILABLE (the tenant has no such source). UNKNOWN and UNAVAILABLE never carry a value. Only records whose event time AND availability time are at or before
the cut-off are read, so a late-arriving record cannot leak into an earlier snapshot."""
import math

import canon_profiles as pf
from canon_schema import canonical_json, content_sha, require

DAY = 1.0


def _day(t):
    return int(math.floor(t / DAY))


def _f(value, state, note=None):
    out = {"value": value, "state": state}
    if note:
        out["note"] = note
    return out


def _known(value):
    return _f(float(value), "OBSERVED")


def compute(view, learner_id, course_id, as_of, domains, source_id="features", source_version="1", rights_context="SYNTHETIC_ONLY", provenance=None, availability=None):
    """Returns (snapshot_record, features). The snapshot record is a valid `feature_snapshot` entity; features maps feature id -> {value, state}."""
    visible = lambda entity, **w: [r for r in view.records(entity, available_at=as_of, **w) if r.get("event_time", 0) <= as_of and r.get("coverage_status", "OBSERVED") == "OBSERVED"]  # noqa: E731
    profiles = pf.select_profiles(domains)
    avail = availability if availability is not None else pf.availability(view, profiles, as_of)  # v1.21: an equivalent precomputed answer may be supplied (same semantics, faster at scale)
    enr = visible("enrollment", learner_id=learner_id, course_id=course_id)
    enr = enr[0] if enr else None
    eng = visible("engagement_event", learner_id=learner_id, course_id=course_id)
    sessions = [s for s in visible("training_session", course_id=course_id) if s["scheduled_at"] <= as_of]
    sess_by_id = {s["session_id"]: s for s in sessions}
    phys_ids = {s["session_id"] for s in sessions if s["modality"] == "PHYSICAL"}
    att = [a for a in visible("attendance_event", learner_id=learner_id) if a["session_id"] in sess_by_id]
    phys_att = sorted([a for a in att if a["session_id"] in phys_ids], key=lambda a: (sess_by_id[a["session_id"]]["scheduled_at"], a["session_id"]))
    assess = {a["assessment_id"]: a for a in visible("assessment", course_id=course_id)}
    due = {k: a for k, a in assess.items() if a["due_at"] <= as_of}
    subs = [s for s in visible("assessment_submission", learner_id=learner_id) if s["assessment_id"] in assess and s["submitted_at"] <= as_of]
    sub_by = {s["assessment_id"]: s for s in subs}
    coverage_ok = bool(enr and enr["engagement_coverage"] == "OBSERVED")
    lms_declared_unavailable = bool(enr and enr["engagement_coverage"] == "UNAVAILABLE")
    if lms_declared_unavailable:
        eng = []  # the institution says it has no engagement data for this enrolment: any such row is not evidence
    out = {}

    def need(fid):
        return avail[fid]["status"] == "AVAILABLE" if fid in avail else False

    def put(fid, make):
        if fid not in avail:
            return
        if need(fid) and lms_declared_unavailable and fid in ("O-ACTIVE-DAYS", "O-ACTIVITY-RECENCY", "O-DIGITAL-EVENTS"):
            out[fid] = _f(None, "UNAVAILABLE", "engagement_coverage_declared_unavailable")
            return
        out[fid] = make() if need(fid) else _f(None, "UNAVAILABLE", ",".join(avail[fid]["reasons"]))
    eng_days = sorted({_day(e["event_time"]) for e in eng})
    att_days = sorted({_day(a["event_time"]) for a in att if a["status"] in ("PRESENT", "LATE")})
    all_days = sorted(set(eng_days) | set(att_days))
    covered = coverage_ok or bool(att)
    sources = sorted(({"engagement"} if eng_days else set()) | ({"attendance"} if att_days else set())) or sorted(({"engagement"} if eng or "engagement_event" in view.entities_present() else set()) | ({"attendance"} if att else set()))
    mix = "sources=" + "+".join(sources)
    put("C-PARTICIPATION-DAYS", lambda: _f(float(len(all_days)), "OBSERVED", mix) if all_days else (_f(0.0, "OBSERVED_ZERO", "sources=" + "+".join(sources)) if covered else _f(None, "UNKNOWN", "no record and no declared coverage")))
    put("C-PARTICIPATION-RECENCY", lambda: _known(_day(as_of) - all_days[-1]) if all_days else _f(None, "UNKNOWN", "no participation record"))
    put("C-ENROLMENT-DURATION", lambda: _known(as_of - enr["enrolled_at"]) if enr and as_of >= enr["enrolled_at"] else _f(None, "UNKNOWN", "no enrolment record at the cut-off"))
    put("C-ASSESSMENT-PARTICIPATION", lambda: _known(sum(1 for k in due if k in sub_by) / len(due)) if due else _f(None, "UNKNOWN", "nothing was due"))
    put("C-ASSESSMENTS-SUBMITTED", lambda: _known(len(subs)) if subs or due else _f(None, "UNKNOWN", "nothing was due"))

    def rate(kind):
        mine = {k: a for k, a in due.items() if a["kind"] == kind}
        return mine
    put("U-ACADEMIC-ONTIME-RATE", lambda: (lambda m: _known(sum(1 for k, a in m.items() if k in sub_by and sub_by[k]["submitted_at"] <= a["due_at"]) / len(m)) if m else _f(None, "UNKNOWN", "no academic assessment due"))(rate("ACADEMIC")))

    def mean_score():
        vals = [s["score"] / assess[s["assessment_id"]]["max_score"] * 100.0 for s in subs if assess[s["assessment_id"]]["kind"] == "ACADEMIC" and s.get("score") is not None and assess[s["assessment_id"]].get("max_score")]
        return _known(sum(vals) / len(vals)) if vals else _f(None, "UNKNOWN", "no scored academic submission")
    put("U-ACADEMIC-MEAN-SCORE-PERCENT", mean_score)
    put("V-PRACTICAL-SUBMISSION-RATE", lambda: (lambda m: _known(sum(1 for k in m if k in sub_by) / len(m)) if m else _f(None, "UNKNOWN", "no practical assessment due"))(rate("PRACTICAL")))

    def attained():
        mine = [s for s in subs if assess[s["assessment_id"]]["kind"] == "COMPETENCY"]
        if not mine:
            return _f(None, "UNKNOWN", "no competency submission")
        if any(s.get("passed") is None for s in mine):
            return _f(None, "UNKNOWN", "pass flag missing on a competency submission")
        return _known(sum(1 for s in mine if s["passed"]))
    put("V-COMPETENCY-ATTAINED-COUNT", attained)

    def participation():
        if not phys_att:
            return _f(None, "UNKNOWN", "no attendance record for a physical session")
        return _known(sum(1 for a in phys_att if a["status"] in ("PRESENT", "LATE")) / len(phys_att))
    put("V-SESSION-PARTICIPATION", participation)

    def skill_gain():
        mine = visible("skill_assessment", learner_id=learner_id)
        groups = {}
        for s in mine:
            groups.setdefault(s["skill_id"], []).append(s)
        gains = []
        if len(groups) > 1:
            return _f(None, "UNAVAILABLE", "several skills recorded; gains are on different scales, use a per-skill gain")
        for skill, items in sorted(groups.items()):
            pre = sorted([s for s in items if s["occasion"] == "PRE"], key=lambda s: s["event_time"])
            post = sorted([s for s in items if s["occasion"] == "POST"], key=lambda s: s["event_time"])
            if pre and post:
                a, b = pre[-1], post[-1]
                if b["event_time"] <= a["event_time"]:
                    return _f(None, "UNAVAILABLE", "post assessment is not later than the pre assessment for " + skill)
                if (a["instrument_id"], a["instrument_version"], a["scale_min"], a.get("scale_max")) != (b["instrument_id"], b["instrument_version"], b["scale_min"], b.get("scale_max")):
                    return _f(None, "UNAVAILABLE", "pre and post use different instruments or scales for " + skill)
                gains.append(b["score"] - a["score"])
        return _known(sum(gains) / len(gains)) if gains else _f(None, "UNKNOWN", "no paired pre and post")
    put("V-SKILL-GAIN-LATEST", skill_gain)

    recorded_ids = {a["session_id"] for a in phys_att}

    def counts(status):
        return sum(1 for a in phys_att if a["status"] in status)
    present, absent = counts(("PRESENT", "LATE")), counts(("ABSENT",))
    put("F-ATTENDANCE-RATE", lambda: _known(present / (present + absent)) if present + absent else _f(None, "UNKNOWN", "no present or absent record"))
    put("F-ABSENCE-COUNT", lambda: _known(absent) if phys_att else _f(None, "UNKNOWN", "no attendance record"))

    def run():
        best = cur = 0
        for a in phys_att:
            if a["status"] == "ABSENT":
                cur += 1
                best = max(best, cur)
            elif a["status"] in ("PRESENT", "LATE"):
                cur = 0
        return _known(best) if phys_att else _f(None, "UNKNOWN", "no attendance record")
    put("F-MAX-CONSECUTIVE-ABSENCES", run)
    put("F-SESSION-RECORD-COVERAGE", lambda: _known(len(recorded_ids) / len(phys_ids)) if phys_ids else _f(None, "UNKNOWN", "no physical session held yet"))
    put("O-ACTIVE-DAYS", lambda: _known(len(eng_days)) if eng_days else (_f(0.0, "OBSERVED_ZERO") if coverage_ok else _f(None, "UNKNOWN", "no digital record and engagement coverage not declared")))
    put("O-ACTIVITY-RECENCY", lambda: _known(_day(as_of) - eng_days[-1]) if eng_days else _f(None, "UNKNOWN", "no digital activity record"))
    put("O-DIGITAL-EVENTS", lambda: _known(sum(e["count"] for e in eng)) if eng else (_f(0.0, "OBSERVED_ZERO") if coverage_ok else _f(None, "UNKNOWN", "no digital record and engagement coverage not declared")))
    put("O-ONLINE-SUBMISSIONS", lambda: _known(sum(1 for s in subs if assess[s["assessment_id"]]["delivery"] == "ONLINE")) if any(a["delivery"] == "ONLINE" for a in due.values()) or any(
        assess[s["assessment_id"]]["delivery"] == "ONLINE" for s in subs) else _f(None, "UNKNOWN", "no online assessment due or submitted"))
    if "C-COVERAGE-SHARE" in avail:
        others = [v for k, v in out.items() if k != "C-COVERAGE-SHARE"]
        out["C-COVERAGE-SHARE"] = _known(sum(1 for v in others if v["state"] in ("OBSERVED", "OBSERVED_ZERO")) / len(others)) if others else _f(None, "UNKNOWN")
    for fid, f in out.items():
        if f["state"] in ("UNKNOWN", "UNAVAILABLE") and f["value"] is not None:
            raise AssertionError("a missing feature must not carry a value: " + fid)
    snap = {"tenant_id": view.tenant_id, "source_id": source_id, "source_version": source_version, "provenance": provenance or {"dataset": "computed_from_canonical_records"}, "rights_context": rights_context,
            "coverage_status": "OBSERVED", "snapshot_id": "snap-%s-%s-%s-%s" % (learner_id[:14], course_id[:14], str(as_of).replace(".", "_")[:12], content_sha({"p": "+".join(profiles), "l": learner_id, "c": course_id, "a": as_of})[:10]), "learner_id": learner_id, "course_id": course_id, "as_of": as_of,
            "profile": "+".join(profiles), "dictionary_version": pf.DICTIONARY_VERSION, "features": out, "content_sha256": ""}
    snap["content_sha256"] = content_sha({k: snap[k] for k in ("learner_id", "course_id", "as_of", "profile", "dictionary_version", "features")})
    require("feature_snapshot", snap)
    return snap, out
