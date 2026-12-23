"""v1.20: common and domain-specific feature profiles with explicit source requirements and incompatibility answers. Standard library only.

Rules that are part of the contract:
- A feature whose source is absent is UNAVAILABLE. It is never zero.
- Physical attendance and LMS activity are different quantities. No mapping between them is allowed (INCOMPATIBLE), even though both are "participation".
- A profile may be partly available; the answer lists each feature separately.
- The dictionary version changes whenever a definition changes. The historical OULAD dictionaries (v1.0 to v1.2) are not replaced; this one is a new, separate dictionary."""
DICTIONARY_VERSION = "qisha-canonical-features/1.0"

# requires: entities that must hold at least one record for this tenant; modality: required session modality; assessments: required assessment kind/delivery.
FEATURES = {
    # ---- common
    "C-PARTICIPATION-DAYS": {"profile": "COMMON", "unit": "days", "requires_any": [["engagement_event"], ["attendance_event"]], "semantics": "distinct days with at least one participation record from any available source; the source mix is reported with the value"},
    "C-PARTICIPATION-RECENCY": {"profile": "COMMON", "unit": "days", "requires_any": [["engagement_event"], ["attendance_event"]], "semantics": "days from the latest participation record to the cut-off"},
    "C-ENROLMENT-DURATION": {"profile": "COMMON", "unit": "days", "requires_any": [["enrollment"]], "semantics": "days from enrolment to the cut-off"},
    "C-ASSESSMENT-PARTICIPATION": {"profile": "COMMON", "unit": "ratio", "requires_any": [["assessment", "assessment_submission"]], "semantics": "submissions received divided by assessments due at the cut-off; unknown when nothing was due"},
    "C-ASSESSMENTS-SUBMITTED": {"profile": "COMMON", "unit": "count", "requires_any": [["assessment_submission"]], "semantics": "submissions available at the cut-off (completion behaviour)"},
    "C-COVERAGE-SHARE": {"profile": "COMMON", "unit": "ratio", "requires_any": [["enrollment"]], "semantics": "share of the features of the selected profiles that are observed; reported beside every snapshot"},
    # ---- university
    "U-ACADEMIC-ONTIME-RATE": {"profile": "UNIVERSITY", "unit": "ratio", "requires_any": [["assessment", "assessment_submission"]], "assessment_kind": "ACADEMIC", "semantics": "academic submissions on or before the due time divided by academic assessments due"},
    "U-ACADEMIC-MEAN-SCORE-PERCENT": {"profile": "UNIVERSITY", "unit": "percent", "requires_any": [["assessment", "assessment_submission"]], "assessment_kind": "ACADEMIC", "needs_max_score": True, "semantics": "mean of score/max_score over scored academic submissions; unavailable when max_score is not recorded"},
    # ---- vocational
    "V-PRACTICAL-SUBMISSION-RATE": {"profile": "VOCATIONAL", "unit": "ratio", "requires_any": [["assessment", "assessment_submission"]], "assessment_kind": "PRACTICAL", "semantics": "practical submissions divided by practical assessments due"},
    "V-COMPETENCY-ATTAINED-COUNT": {"profile": "VOCATIONAL", "unit": "count", "requires_any": [["assessment", "assessment_submission"]], "assessment_kind": "COMPETENCY", "needs_pass_flag": True, "semantics": "competency submissions recorded by the institution as passed; no threshold is applied by QISHA; unavailable when the institution records no pass flag"},
    "V-SESSION-PARTICIPATION": {"profile": "VOCATIONAL", "unit": "ratio", "requires_any": [["training_session", "attendance_event"]], "modality": "PHYSICAL", "semantics": "present or late records divided by sessions with a record, for physical training sessions"},
    "V-SKILL-GAIN-LATEST": {"profile": "VOCATIONAL", "unit": "score", "requires_any": [["skill_assessment"]], "semantics": "latest post minus pre for one skill and one instrument version; unavailable when the two occasions use different instruments or scales"},
    # ---- face to face
    "F-ATTENDANCE-RATE": {"profile": "FACE_TO_FACE", "unit": "ratio", "requires_any": [["training_session", "attendance_event"]], "modality": "PHYSICAL", "semantics": "(present + late) / (present + late + absent) over physical sessions with a record; excused and unrecorded sessions are not in the denominator"},
    "F-ABSENCE-COUNT": {"profile": "FACE_TO_FACE", "unit": "count", "requires_any": [["training_session", "attendance_event"]], "modality": "PHYSICAL", "semantics": "absent records in physical sessions"},
    "F-MAX-CONSECUTIVE-ABSENCES": {"profile": "FACE_TO_FACE", "unit": "count", "requires_any": [["training_session", "attendance_event"]], "modality": "PHYSICAL", "semantics": "longest run of absent records in session order; an excused record neither extends nor breaks a run; an unrecorded session is skipped"},
    "F-SESSION-RECORD-COVERAGE": {"profile": "FACE_TO_FACE", "unit": "ratio", "requires_any": [["training_session", "attendance_event"]], "modality": "PHYSICAL", "semantics": "physical sessions held by the cut-off that have an attendance record for this learner"},
    # ---- online
    "O-ACTIVE-DAYS": {"profile": "ONLINE", "unit": "days", "requires_any": [["engagement_event"]], "semantics": "distinct days with an LMS or other digital activity record; zero only when the enrolment declares that engagement is observed"},
    "O-ACTIVITY-RECENCY": {"profile": "ONLINE", "unit": "days", "requires_any": [["engagement_event"]], "semantics": "days since the latest digital activity record"},
    "O-DIGITAL-EVENTS": {"profile": "ONLINE", "unit": "count", "requires_any": [["engagement_event"]], "semantics": "sum of event counts across digital activity records"},
    "O-ONLINE-SUBMISSIONS": {"profile": "ONLINE", "unit": "count", "requires_any": [["assessment", "assessment_submission"]], "delivery": "ONLINE", "semantics": "submissions to assessments delivered online"},
}
PROFILES = {"COMMON": [], "UNIVERSITY": [], "VOCATIONAL": [], "FACE_TO_FACE": [], "ONLINE": []}
for _fid, _f in FEATURES.items():
    PROFILES[_f["profile"]].append(_fid)

DOMAIN_PROFILES = {
    "UNIVERSITY": ["COMMON", "UNIVERSITY", "ONLINE"],
    "VOCATIONAL": ["COMMON", "VOCATIONAL", "FACE_TO_FACE"],
    "FACE_TO_FACE": ["COMMON", "FACE_TO_FACE"],
    "ONLINE": ["COMMON", "ONLINE"],
    "HYBRID": ["COMMON", "UNIVERSITY", "VOCATIONAL", "FACE_TO_FACE", "ONLINE"],
}

# source kind -> feature id: the only explicit mappings. Anything not listed is UNKNOWN; the listed INCOMPATIBLE pairs are refused with a reason.
SOURCE_KINDS = ("LMS_CLICKS", "PHYSICAL_ATTENDANCE", "ONLINE_SESSION_ATTENDANCE", "ACADEMIC_ASSESSMENT", "PRACTICAL_ASSESSMENT", "COMPETENCY_RECORD")
MAPPING = {
    ("LMS_CLICKS", "O-ACTIVE-DAYS"): "COMPATIBLE", ("LMS_CLICKS", "O-DIGITAL-EVENTS"): "COMPATIBLE", ("LMS_CLICKS", "O-ACTIVITY-RECENCY"): "COMPATIBLE",
    ("LMS_CLICKS", "C-PARTICIPATION-DAYS"): "COMPATIBLE_WITH_SOURCE_MIX_NOTE",
    ("PHYSICAL_ATTENDANCE", "F-ATTENDANCE-RATE"): "COMPATIBLE", ("PHYSICAL_ATTENDANCE", "F-ABSENCE-COUNT"): "COMPATIBLE", ("PHYSICAL_ATTENDANCE", "F-MAX-CONSECUTIVE-ABSENCES"): "COMPATIBLE",
    ("PHYSICAL_ATTENDANCE", "V-SESSION-PARTICIPATION"): "COMPATIBLE", ("PHYSICAL_ATTENDANCE", "C-PARTICIPATION-DAYS"): "COMPATIBLE_WITH_SOURCE_MIX_NOTE",
    ("ACADEMIC_ASSESSMENT", "U-ACADEMIC-ONTIME-RATE"): "COMPATIBLE", ("PRACTICAL_ASSESSMENT", "V-PRACTICAL-SUBMISSION-RATE"): "COMPATIBLE", ("COMPETENCY_RECORD", "V-COMPETENCY-ATTAINED-COUNT"): "COMPATIBLE",
    ("LMS_CLICKS", "F-ATTENDANCE-RATE"): "INCOMPATIBLE", ("LMS_CLICKS", "F-ABSENCE-COUNT"): "INCOMPATIBLE", ("LMS_CLICKS", "F-MAX-CONSECUTIVE-ABSENCES"): "INCOMPATIBLE",
    ("LMS_CLICKS", "V-SESSION-PARTICIPATION"): "INCOMPATIBLE", ("PHYSICAL_ATTENDANCE", "O-ACTIVE-DAYS"): "INCOMPATIBLE", ("PHYSICAL_ATTENDANCE", "O-DIGITAL-EVENTS"): "INCOMPATIBLE",
    ("ONLINE_SESSION_ATTENDANCE", "F-ATTENDANCE-RATE"): "INCOMPATIBLE", ("ACADEMIC_ASSESSMENT", "V-PRACTICAL-SUBMISSION-RATE"): "INCOMPATIBLE",
    ("ACADEMIC_ASSESSMENT", "V-COMPETENCY-ATTAINED-COUNT"): "INCOMPATIBLE", ("PRACTICAL_ASSESSMENT", "U-ACADEMIC-ONTIME-RATE"): "INCOMPATIBLE",
}


def map_source(source_kind, feature_id):
    """COMPATIBLE, COMPATIBLE_WITH_SOURCE_MIX_NOTE, INCOMPATIBLE or UNKNOWN_MAPPING (nothing is assumed)."""
    if source_kind not in SOURCE_KINDS:
        return "UNKNOWN_SOURCE_KIND"
    if feature_id not in FEATURES:
        return "UNKNOWN_FEATURE"
    return MAPPING.get((source_kind, feature_id), "UNKNOWN_MAPPING")


def select_profiles(domains):
    names = []
    for d in domains:
        for p in DOMAIN_PROFILES[d]:
            if p not in names:
                names.append(p)
    return names


def _seen(view, entity, as_of):
    """Records of one entity that count as evidence: coverage OBSERVED, and (when a cut-off is given) event time and availability time at or before it."""
    out = view.records(entity, available_at=as_of)
    if as_of is not None:
        out = [r for r in out if r.get("event_time", 0) <= as_of]
    return [r for r in out if r.get("coverage_status", "OBSERVED") == "OBSERVED"]


def availability(view, profile_names, as_of=None):
    """For one tenant: every feature of the selected profiles with AVAILABLE or UNAVAILABLE and the reason. A partial profile is a normal answer.
    With `as_of` only records already available at that cut-off count, so a record that arrives later cannot change an earlier answer."""
    from canon_schema import ENTITIES
    present = {e for e in ENTITIES if _seen(view, e, as_of)}
    sessions = {r["modality"] for r in _seen(view, "training_session", as_of)}
    kinds = {r["kind"] for r in _seen(view, "assessment", as_of)}
    delivery = {r["delivery"] for r in _seen(view, "assessment", as_of)}
    has_pass = any(r.get("passed") is not None for r in _seen(view, "assessment_submission", as_of))
    has_max = any(r.get("max_score") for r in _seen(view, "assessment", as_of))
    out = {}
    for p in profile_names:
        for fid in PROFILES[p]:
            f = FEATURES[fid]
            reasons = []
            if not any(all(e in present for e in group) for group in f["requires_any"]):
                reasons.append("source_entity_missing")
            if "modality" in f and f["modality"] not in sessions:
                reasons.append("no_%s_sessions" % f["modality"].lower())
            if "assessment_kind" in f and f["assessment_kind"] not in kinds:
                reasons.append("no_%s_assessments" % f["assessment_kind"].lower())
            if "delivery" in f and f["delivery"] not in delivery:
                reasons.append("no_%s_assessments" % f["delivery"].lower())
            if f.get("needs_pass_flag") and not has_pass:
                reasons.append("institution_records_no_pass_flag")
            if f.get("needs_max_score") and not has_max:
                reasons.append("max_score_not_recorded")
            out[fid] = {"status": "UNAVAILABLE" if reasons else "AVAILABLE", "reasons": reasons, "profile": p}
    return out


def profile_summary(avail):
    total = len(avail)
    ok = sum(1 for v in avail.values() if v["status"] == "AVAILABLE")
    return {"features": total, "available": ok, "unavailable": total - ok, "complete": ok == total, "usable": ok > 0}
