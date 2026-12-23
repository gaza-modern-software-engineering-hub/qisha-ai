"""v1.21: SYNTHETIC institution generators for the QALE demonstrations. Standard library only.

Everything here is invented data with a stated seed. It exists to exercise mechanisms (ingestion, compatibility, strategies, lifecycle, drift). Nothing produced from it is evidence
about real learners or real institutions, and no number from it is a performance claim. Records are written in the v1.20 canonical contract only."""
import math
import os
import random
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import q21_data as dt  # noqa: E402
import q21_objectives as ob  # noqa: E402
import canon_store as st  # noqa: E402

LABEL = "SYNTHETIC_SIMULATION_NOT_REAL_INSTITUTIONAL_VALIDATION"
BASE = {"kind": "ONLINE", "b0": -0.4, "b_theta": 1.0, "b_ab": 0.6, "c0": -0.2, "c1": 0.9, "s0": 0.2, "s1": 1.0, "theta_shift": 0.0, "delay": 0.1, "outcomes": ("WITHDRAWAL",),
        "late_p": 0.0, "corr_p": 0.0, "corr_delay": 330.0, "pending": False, "repeat": 0.0, "days": 60}


# SYNTHETIC_CONFIG: stand-ins for owner-set policy values. They are NOT business rules and never defaults for a real institution.
POLICY = {"min_labelled": 120, "min_positives": 20, "min_negatives": 20, "min_new_mature_labels": 100, "min_eval_labelled": 60, "min_eval_positives": 10, "min_eval_negatives": 10,
          "max_unknown_rate": 0.4, "promotion_min_ap_gain": 0.0,
          "grid": {"M2-logistic": [{"C": 1.0, "class_weight": None}, {"C": 1.0, "class_weight": "balanced"}], "M3-tree": [{"max_depth": 2, "min_leaf": 10, "class_weight": "balanced"}]},
          "calibration": "platt", "threshold_policy": "max_f1_on_development_oof", "seed": 11, "k_folds": 3, "bootstrap_resamples": 80, "bootstrap_tail": 0.05, "calibration_bins": 5,
          "pooling_weights": [0.25, 0.5, 1.0], "prior_strength": 1.0, "drift_alpha": 0.01, "drift_null_repeats": 40, "period_length": 100.0, "min_distinct_periods": 1,
          "policy_origin": "SYNTHETIC_CONFIG_NOT_A_BUSINESS_RULE"}


def spec(**kw):
    s = dict(BASE)
    s.update(kw)
    return s


def _sig(x):
    return 1 / (1 + math.exp(-x))


def _env(tenant, source, coverage="OBSERVED"):
    return {"tenant_id": tenant, "source_id": source, "source_version": "1", "provenance": {"dataset": "synthetic-fictional-institution"}, "rights_context": "SYNTHETIC_ONLY", "coverage_status": coverage}


def institution_records(tenant, domains):
    return [("institution", dict(_env(tenant, "sis"), institution_id="INST-" + tenant, domains=list(domains)))]


def cohort_records(tenant, period, n, seed, sp, start_index=0):
    """One cohort (= one course presentation, so cohorts never share sessions or assessments). Returns [(entity, record)] and the list of learner ids."""
    rng = random.Random("%s|%s|%s" % (tenant, period, seed))
    base = 100.0 * period
    course = "C-%s-%d" % (tenant, period)
    kind = sp["kind"]
    lms = kind in ("ONLINE", "UNIVERSITY")
    sess = kind in ("VOCATIONAL", "FACE_TO_FACE")
    out = [("course", dict(_env(tenant, "sis"), course_id=course))]
    sessions = []
    if sess:
        for k in range(1, 26):
            sid = "S-%s-%d-%02d" % (tenant, period, k)
            t = base + 2.0 * k
            sessions.append((sid, t))
            out.append(("training_session", dict(_env(tenant, "register"), session_id=sid, course_id=course, modality="PHYSICAL", scheduled_at=t, event_time=t, availability_time=t)))
    assess = []
    if kind == "ONLINE":
        assess = [("ONLINE-1", "ACADEMIC", "ONLINE", base + 7, None), ("ONLINE-2", "ACADEMIC", "ONLINE", base + 12, None), ("ONLINE-3", "ACADEMIC", "ONLINE", base + 30, None)]
    elif kind == "UNIVERSITY":
        assess = [("EXAM-1", "ACADEMIC", "IN_PERSON", base + 6, 20.0), ("EXAM-2", "ACADEMIC", "IN_PERSON", base + 11, 20.0), ("EXAM-3", "ACADEMIC", "IN_PERSON", base + 35, 20.0)]
    elif kind == "VOCATIONAL":
        assess = [("PRAC-1", "PRACTICAL", "IN_PERSON", base + 5, None), ("PRAC-2", "PRACTICAL", "IN_PERSON", base + 10, None), ("COMP-1", "COMPETENCY", "IN_PERSON", base + 12, None),
                  ("COMP-2", "COMPETENCY", "IN_PERSON", base + 40, None)]
    for aid, akind, deliv, due, mx in assess:
        rec = dict(_env(tenant, "assess"), assessment_id="%s-%s-%d" % (aid, tenant, period), course_id=course, kind=akind, delivery=deliv, due_at=due, event_time=base, availability_time=base)
        if mx:
            rec["max_score"] = mx
        out.append(("assessment", rec))
    ids = []
    for i in range(n):
        if period > 1 and rng.random() < sp["repeat"]:
            lid = "L%d%04d" % (period - 1, rng.randrange(n))
        else:
            lid = "L%d%04d" % (period, start_index + i)
        if lid in ids:
            lid = "L%d%04d" % (period, start_index + i)
        ids.append(lid)
        theta = rng.gauss(sp["theta_shift"], 1.0)
        ability = rng.gauss(0.0, 1.0)
        enr = base + rng.uniform(0, 5)
        out.append(("learner", dict(_env(tenant, "sis"), learner_id=lid)))
        out.append(("enrollment", dict(_env(tenant, "sis"), learner_id=lid, course_id=course, enrolled_at=enr, engagement_coverage="OBSERVED" if lms else "UNAVAILABLE", event_time=enr, availability_time=enr)))
        if lms:
            p = _sig(sp["c0"] + sp["c1"] * theta)
            for day in range(1, sp["days"] + 1):
                if rng.random() < p:
                    t = enr + day + 0.3
                    out.append(("engagement_event", dict(_env(tenant, "lms"), learner_id=lid, course_id=course, kind="LMS_ACTIVITY", count=rng.randint(1, 10), event_time=t, availability_time=t + sp["delay"])))
        if sess:
            p = _sig(sp["c0"] + sp["c1"] * theta)
            for sid, t in sessions:
                if rng.random() < 0.06:
                    continue  # register not filled in: unknown, never absent
                u = rng.random()
                status = "PRESENT" if u < p * 0.9 else ("LATE" if u < p else "ABSENT")
                out.append(("attendance_event", dict(_env(tenant, "register"), learner_id=lid, session_id=sid, status=status, event_time=t, availability_time=t + sp["delay"])))
        for aid, akind, deliv, due, mx in assess:
            if rng.random() < _sig(sp["s0"] + sp["s1"] * ability):
                t = due - rng.uniform(0, 3) if rng.random() > 0.3 else due + rng.uniform(0, 2)
                rec = dict(_env(tenant, "assess"), learner_id=lid, assessment_id="%s-%s-%d" % (aid, tenant, period), submitted_at=t, event_time=t, availability_time=t + sp["delay"])
                if mx:
                    rec["score"] = round(max(0.0, min(mx, mx * _sig(0.3 + ability + rng.gauss(0, 0.5)))), 1)
                if akind == "COMPETENCY":
                    rec["passed"] = rng.random() < _sig(0.5 + 0.8 * ability)
                out.append(("assessment_submission", rec))
        if kind == "VOCATIONAL":
            pre = round(2 + 1.5 * _sig(ability), 1)
            for occ, t, sc in (("PRE", enr + 1, pre), ("POST", enr + 60, min(10.0, round(pre + 1 + _sig(ability) * 2, 1)))):
                out.append(("skill_assessment", dict(_env(tenant, "assess"), learner_id=lid, skill_id="SK-WELD", instrument_id="VOC-WELD", instrument_version="1", occasion=occ, score=sc, scale_min=0.0,
                                                     scale_max=10.0, assessor_basis="single assessor", event_time=t, availability_time=t)))
        z = sp["b0"] - sp["b_theta"] * theta - sp["b_ab"] * ability
        adverse = rng.random() < _sig(z)
        z2 = sp["b0"] - 1.6 * ability
        adverse2 = rng.random() < _sig(z2)
        et = enr + 80 + rng.uniform(0, 2)
        av = et + 5 + (60 if rng.random() < sp["late_p"] else 0)
        for typ in sp["outcomes"]:
            val = adverse if typ == "WITHDRAWAL" else (not adverse if typ == "COMPLETION" else not adverse2)
            if sp["pending"]:
                out.append(("outcome_event", dict(_env(tenant, "sis"), learner_id=lid, course_id=course, outcome_type=typ, value=False, outcome_version=1, maturity="PENDING", event_time=enr + 20, availability_time=enr + 20)))
                out.append(("outcome_event", dict(_env(tenant, "sis"), learner_id=lid, course_id=course, outcome_type=typ, value=bool(val), outcome_version=2, maturity="MATURE", event_time=et, availability_time=av)))
            else:
                out.append(("outcome_event", dict(_env(tenant, "sis"), learner_id=lid, course_id=course, outcome_type=typ, value=bool(val), outcome_version=1, maturity="MATURE", event_time=et, availability_time=av)))
                if rng.random() < sp["corr_p"]:
                    out.append(("outcome_event", dict(_env(tenant, "sis"), learner_id=lid, course_id=course, outcome_type=typ, value=not bool(val), outcome_version=2, maturity="MATURE", event_time=et,
                                                      availability_time=et + sp["corr_delay"])))
    return out, ids


def private_rows(tenant, domains, objective_name, periods, seed, sp, offset_days=14.0, known_at=1e9):
    """Rows from a PRIVATE canonical store (for baselines and experiments); the same row builder the platform uses."""
    store = st.CanonicalStore()
    for e, r in institution_records(tenant, domains):
        store.ingest(e, r, tenant)
    for p, n in sorted(periods.items()):
        recs, _ = cohort_records(tenant, p, n, seed, sp)
        for e, r in recs:
            store.ingest(e, r, tenant)
    view = dt.FilteredView(store.view(tenant))
    rows, _, excl = dt.build_rows(view, objective_name, list(domains), offset_days, known_at, now=known_at)
    return rows, view


def baseline_from_rows(baseline_id, domains, objective_name, feature_ids, rows, signatures=None):
    return {"baseline_id": baseline_id, "origin": "SYNTHETIC_MECHANISM_ONLY", "domains": list(domains), "objective": objective_name, "target_id": ob.OBJECTIVES[objective_name]["target_id"],
            "feature_ids": list(feature_ids), "semantic_signatures": signatures or {f: "std" for f in feature_ids}, "dictionary_version": ob.pf.DICTIONARY_VERSION, "card": None}, \
        [{"features": {f: r["features"].get(f) for f in feature_ids}, "label": r["label"]} for r in rows]
