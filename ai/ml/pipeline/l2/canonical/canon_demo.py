"""v1.20: executable FICTIONAL institutions (university, vocational centre, face-to-face centre, online institution). Standard library only.

Everything here is synthetic and labelled so. It shows that the mechanisms work (ingestion, validation, profiles, availability, measurement, eligibility, explanation availability,
QALE compatibility, unavailable-feature handling, tenant isolation). It says nothing about how well any model would predict at a real institution."""
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for sub in ("", "../xai", "../skill"):
    sys.path.insert(0, str((HERE / sub).resolve()))
import canon_features as cf  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_readiness as rd  # noqa: E402
import canon_schema as cs  # noqa: E402
import canon_store as st  # noqa: E402
import paired as skill  # noqa: E402
import prediction_response as pr  # noqa: E402

LABEL = "SYNTHETIC_DEMONSTRATION_NOT_EVIDENCE_OF_PREDICTIVE_PERFORMANCE"
TENANTS = {"T-UNI": ["UNIVERSITY"], "T-VOC": ["VOCATIONAL"], "T-F2F": ["FACE_TO_FACE"], "T-ONL": ["ONLINE"]}
CUTOFF = 60.0


def _env(tenant, source="synthetic-sim"):
    return {"tenant_id": tenant, "source_id": source, "source_version": "1", "provenance": {"dataset": "synthetic-fictional-institution"}, "rights_context": "SYNTHETIC_ONLY", "coverage_status": "OBSERVED"}


def _learners(n, prefix):
    return ["%s%03d" % (prefix, i) for i in range(1, n + 1)]


def _raw_source_rows(tenant, rng):
    """Rows in each institution's own (made-up) export format; the adapters below map them to canonical records."""
    rows = []
    if tenant == "T-UNI":
        for lid in _learners(30, "L"):
            level = rng.random()
            rows.append(("enrol", {"student": lid, "course": "C-UNI", "start": 0.0, "lms": "OBSERVED"}))
            for day in range(1, 60):
                if rng.random() < 0.15 + 0.7 * level:
                    rows.append(("lms", {"student": lid, "course": "C-UNI", "day": day + rng.random() * 0.5, "clicks": rng.randint(1, 12)}))
        for a in range(1, 5):
            rows.append(("exam", {"id": "UA%d" % a, "course": "C-UNI", "due": 10.0 * a, "max": 20.0}))
        for lid in _learners(30, "L"):
            for a in range(1, 5):
                if rng.random() < 0.8:
                    due = 10.0 * a
                    rows.append(("handin", {"student": lid, "id": "UA%d" % a, "when": due + rng.uniform(-3, 2), "score": round(rng.uniform(5, 20), 1)}))
    elif tenant == "T-VOC":
        for lid in _learners(24, "L"):
            rows.append(("enrol", {"student": lid, "course": "C-VOC", "start": 0.0, "lms": "UNAVAILABLE"}))
        for s in range(1, 13):
            rows.append(("session", {"id": "VS%02d" % s, "course": "C-VOC", "day": 4.0 * s, "mode": "PHYSICAL"}))
        for lid in _learners(24, "L"):
            for s in range(1, 13):
                if rng.random() < 0.9:  # 10% of the registers were never filled in: unknown, not absent
                    rows.append(("register", {"student": lid, "id": "VS%02d" % s, "day": 4.0 * s, "mark": rng.choice(["P", "P", "P", "A", "L", "E"])}))
        for a, kind in ((1, "PRACTICAL"), (2, "PRACTICAL"), (3, "COMPETENCY"), (4, "COMPETENCY")):
            rows.append(("task", {"id": "VA%d" % a, "course": "C-VOC", "due": 12.0 * a, "kind": kind}))
        for lid in _learners(24, "L"):
            for a, kind in ((1, "PRACTICAL"), (2, "PRACTICAL"), (3, "COMPETENCY"), (4, "COMPETENCY")):
                if rng.random() < 0.85:
                    rows.append(("handin", {"student": lid, "id": "VA%d" % a, "when": 12.0 * a - rng.uniform(0, 3), "passed": rng.random() < 0.7 if kind == "COMPETENCY" else None}))
        for lid in _learners(24, "L"):
            pre = round(rng.uniform(2, 5), 1)
            rows.append(("skill", {"student": lid, "occ": "PRE", "day": 1.0, "score": pre, "instrument": "VOC-WELD", "version": "1"}))
            rows.append(("skill", {"student": lid, "occ": "POST", "day": 55.0, "score": min(10.0, round(pre + rng.uniform(0, 3), 1)), "instrument": "VOC-WELD", "version": "1"}))
    elif tenant == "T-F2F":
        for lid in _learners(20, "L"):
            rows.append(("enrol", {"student": lid, "course": "C-F2F", "start": 0.0, "lms": "UNAVAILABLE"}))
        for s in range(1, 11):
            rows.append(("session", {"id": "FS%02d" % s, "course": "C-F2F", "day": 5.0 * s, "mode": "PHYSICAL"}))
        for lid in _learners(20, "L"):
            tendency = rng.random()
            for s in range(1, 11):
                rows.append(("register", {"student": lid, "id": "FS%02d" % s, "day": 5.0 * s, "mark": "P" if rng.random() < 0.4 + 0.6 * tendency else "A"}))
    else:
        for lid in _learners(28, "L"):
            level = rng.random()
            rows.append(("enrol", {"student": lid, "course": "C-ONL", "start": 0.0, "lms": "OBSERVED"}))
            for day in range(1, 60):
                if rng.random() < 0.1 + 0.8 * level:
                    rows.append(("lms", {"student": lid, "course": "C-ONL", "day": day + 0.25, "clicks": rng.randint(1, 20)}))
        for a in range(1, 4):
            rows.append(("quiz", {"id": "OA%d" % a, "course": "C-ONL", "due": 15.0 * a}))
        for lid in _learners(28, "L"):
            for a in range(1, 4):
                if rng.random() < 0.7:
                    rows.append(("handin", {"student": lid, "id": "OA%d" % a, "when": 15.0 * a - rng.uniform(0, 4)}))
    return rows


def adapt(tenant, kind, row):
    """The source adapter of a fictional institution: its own export format to (entity, canonical record). Unknown kinds are refused, never guessed."""
    e = _env(tenant)
    if kind == "enrol":
        return "enrollment", dict(e, learner_id=row["student"], course_id=row["course"], enrolled_at=row["start"], engagement_coverage=row["lms"], event_time=row["start"], availability_time=row["start"])
    if kind == "lms":
        return "engagement_event", dict(e, learner_id=row["student"], course_id=row["course"], kind="LMS_ACTIVITY", count=row["clicks"], event_time=row["day"], availability_time=row["day"])
    if kind in ("exam", "quiz", "task"):
        delivery = "ONLINE" if kind == "quiz" else "IN_PERSON"
        akind = {"exam": "ACADEMIC", "quiz": "ACADEMIC", "task": row.get("kind", "PRACTICAL")}[kind]
        rec = dict(e, assessment_id=row["id"], course_id=row["course"], kind=akind, delivery=delivery, due_at=row["due"], event_time=0.0, availability_time=0.0)
        if "max" in row:
            rec["max_score"] = row["max"]
        return "assessment", rec
    if kind == "handin":
        rec = dict(e, learner_id=row["student"], assessment_id=row["id"], submitted_at=row["when"], event_time=row["when"], availability_time=row["when"])
        if row.get("score") is not None:
            rec["score"] = row["score"]
        if row.get("passed") is not None:
            rec["passed"] = row["passed"]
        return "assessment_submission", rec
    if kind == "session":
        return "training_session", dict(e, session_id=row["id"], course_id=row["course"], modality=row["mode"], scheduled_at=row["day"], event_time=row["day"], availability_time=row["day"])
    if kind == "register":
        status = {"P": "PRESENT", "A": "ABSENT", "L": "LATE", "E": "EXCUSED"}[row["mark"]]
        return "attendance_event", dict(e, learner_id=row["student"], session_id=row["id"], status=status, event_time=row["day"], availability_time=row["day"])
    if kind == "skill":
        return "skill_assessment", dict(e, learner_id=row["student"], skill_id="SK-" + row["instrument"], instrument_id=row["instrument"], instrument_version=row["version"], occasion=row["occ"], score=row["score"],
                                        scale_min=0.0, scale_max=10.0, assessor_basis="single assessor", event_time=row["day"], availability_time=row["day"])
    raise ValueError("unknown_source_row_kind:" + kind)


def build(seed=20261213):
    rng = random.Random(seed)
    store = st.CanonicalStore()
    log = {}
    for tenant, domains in TENANTS.items():
        counts = {"INGESTED": 0, "DUPLICATE_IGNORED": 0, "CONFLICT_QUARANTINED": 0, "INVALID_QUARANTINED": 0}
        inst = dict(_env(tenant), institution_id="INST-" + tenant, domains=domains)
        counts[store.ingest("institution", inst, tenant)] += 1
        rows = _raw_source_rows(tenant, rng)
        for kind, row in rows:
            entity, rec = adapt(tenant, kind, row)
            counts[store.ingest(entity, rec, tenant)] += 1
        # injected data-quality events, one of each
        entity, first = adapt(tenant, rows[0][0], rows[0][1])
        counts[store.ingest(entity, first, tenant)] += 1  # a duplicate delivery of the first row
        bad = dict(first)
        bad["event_time"] = -5.0
        counts[store.ingest(entity, bad, tenant)] += 1  # an invalid timestamp
        att = [(k, r) for k, r in rows if k == "register"]
        if att:
            e2, conflict = adapt(tenant, att[0][0], dict(att[0][1], mark="A" if att[0][1]["mark"] != "A" else "P"))
            counts[store.ingest(e2, conflict, tenant)] += 1  # a conflicting observation of an existing attendance mark
        log[tenant] = counts
    return store, log


def _model_cards():
    online = ["O-ACTIVE-DAYS", "O-ACTIVITY-RECENCY", "C-ASSESSMENT-PARTICIPATION"]
    return {"OULAD research logistic (v1.20)": {"model_id": "oulad-research-lr", "version": "v1.20", "target_id": "T01_WITHDRAWAL_AFTER_DAY28", "semantics_status": "RESOLVED", "evaluation": "DEVELOPMENT_ONLY",
                                                  "calibration_evidence": True, "rights_cleared": True, "feature_ids": online, "registry_state": "MODEL_UNAVAILABLE"},
            "UPV research logistic (v1.19)": {"model_id": "upv-research-lr", "version": "v1.19s2", "target_id": "UPV_INSTITUTIONAL_DROPOUT", "semantics_status": "UNRESOLVED", "evaluation": "DEVELOPMENT_ONLY",
                                               "calibration_evidence": True, "rights_cleared": True, "feature_ids": ["C-PARTICIPATION-DAYS"], "registry_state": "MODEL_UNAVAILABLE"},
            "MECHANISM-ONLY toy model (never a real model)": {"model_id": "toy-mechanism-only", "version": "0", "target_id": "T01_WITHDRAWAL_AFTER_DAY28", "semantics_status": "RESOLVED", "evaluation": "INSTITUTION_HOLDOUT",
                                                              "calibration_evidence": True, "rights_cleared": True, "feature_ids": online, "registry_state": "CANDIDATE"}}


def run_demo(seed=20261213):
    store, log = build(seed)
    result = {"label": LABEL, "dictionary_version": pf.DICTIONARY_VERSION, "cutoff": CUTOFF, "tenants": {}, "isolation": {}}
    cards = _model_cards()
    for tenant, domains in TENANTS.items():
        view = store.view(tenant)
        profiles = pf.select_profiles(domains)
        avail = pf.availability(view, profiles)
        t = {"domains": domains, "ingestion": log[tenant], "profiles": profiles, "availability_summary": pf.profile_summary(avail),
             "unavailable_features": {k: v["reasons"] for k, v in avail.items() if v["status"] == "UNAVAILABLE"}}
        learners = sorted({r["learner_id"] for r in view.records("enrollment")})
        course = view.records("enrollment")[0]["course_id"]
        states, never_zero_when_missing = {}, True
        first_features = None
        for lid in learners:
            _, f = cf.compute(view, lid, course, CUTOFF, domains, rights_context="SYNTHETIC_ONLY")
            first_features = first_features or f
            for fid, v in f.items():
                states[v["state"]] = states.get(v["state"], 0) + 1
                if v["state"] in ("UNKNOWN", "UNAVAILABLE") and v["value"] is not None:
                    never_zero_when_missing = False
        t["feature_states_over_learners"] = states
        t["no_value_for_unknown_or_unavailable"] = never_zero_when_missing
        if t["availability_summary"]["available"]:
            t["example_snapshot_features"] = {k: v for k, v in sorted(first_features.items())}
        # measurement where supported
        sk = view.records("skill_assessment")
        if sk:
            pre = {r["learner_id"]: r["score"] for r in sk if r["occasion"] == "PRE"}
            post = {r["learner_id"]: r["score"] for r in sk if r["occasion"] == "POST"}
            rep = skill.check_pairs(pre, post, ("VOC-WELD", "1", "single assessor"), ("VOC-WELD", "1", "single assessor"), 0.0, 10.0)
            t["measurement"] = {"skill_paired": rep, "cohort_gain": skill.cohort_gain(pre, post, 500, 1) if rep["comparable"] else None}
        else:
            t["measurement"] = {"skill_paired": {"status": "UNAVAILABLE", "reason": "no skill assessments for this tenant"}}
        # eligibility and explanation availability, per model card
        t["models"] = {}
        for label, card in cards.items():
            elig = rd.model_eligibility(card, "T01_WITHDRAWAL_AFTER_DAY28", avail)
            feats = {k: v for k, v in (first_features or {}).items()}
            response = pr.prediction_response(card, elig, feats, pf.DICTIONARY_VERSION, score=0.5, factors=[{"feature": card["feature_ids"][0], "contribution": 0.4}])
            t["models"][label] = {"eligible": elig["eligible"], "state": elig["state"], "reasons": elig["reasons"], "score_returned": response["score"] is not None,
                                  "explanation_available": response["explanation"]["available"], "abstention_reason": response["abstention_reason"]}
        t["qale"] = rd.strategy_availability(list(cards.values()), {"matured": 0, "positives": 0, "negatives": 0}, {"min_labelled": 100, "min_positives": 10, "min_negatives": 10}, avail, "T01_WITHDRAWAL_AFTER_DAY28")
        t["qale"]["policy_note"] = "illustrative support limits for the mechanism check only; they are not a business rule"
        result["tenants"][tenant] = t
    # tenant isolation
    try:
        store.view("T-UNI").read_other_tenant("T-VOC", "enrollment")
        result["isolation"]["cross_tenant_read"] = "NOT_REFUSED"
    except st.TenantViolation:
        result["isolation"]["cross_tenant_read"] = "REFUSED"
    try:
        store.ingest("learner", dict(_env("T-VOC"), learner_id="L001"), "T-UNI")
        result["isolation"]["cross_tenant_ingest"] = "NOT_REFUSED"
    except st.TenantViolation:
        result["isolation"]["cross_tenant_ingest"] = "REFUSED"
    ids = {t: {r["learner_id"] for r in store.view(t).records("enrollment")} for t in TENANTS}
    result["isolation"]["same_learner_id_in_several_tenants_without_mixing"] = all("L001" in v for v in ids.values()) and all(len(store.view(t).records("enrollment", learner_id="L001")) == 1 for t in TENANTS)
    result["isolation"]["cross_tenant_learning"] = False
    return result
