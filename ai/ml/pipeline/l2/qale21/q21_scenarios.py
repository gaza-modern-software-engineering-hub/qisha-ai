"""v1.21: executable SYNTHETIC scenarios for Institutions A (university), B (vocational), C (face-to-face), D (online) and E (cold start), plus controlled adaptation experiments.
Everything is SIMULATED: fictional tenants, generated data, simulated approvals and activations. Nothing here validates QISHA at a real institution and no number is a performance claim.
The scenarios show mechanisms, including cases where adaptation helps and cases where it does not."""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import q21_base as bs  # noqa: E402
import q21_objectives as ob  # noqa: E402
import q21_platform as pl  # noqa: E402
import q21_sim as sim  # noqa: E402
import q21_train as tr  # noqa: E402
import q21_drift as dr  # noqa: E402
import q21_data as dt  # noqa: E402
from q21_base import Refused, Denied  # noqa: E402

LABEL = sim.LABEL
WD = "WITHDRAWAL_RISK"
RESEARCH_CARDS = {  # the v1.20 research models: none can become a baseline
    "OULAD_RESEARCH_LOGISTIC": {"model_id": "oulad-research-lr", "version": "v1.20", "target_id": "T01_WITHDRAWAL_AFTER_DAY28", "semantics_status": "RESOLVED", "evaluation": "DEVELOPMENT_ONLY",
                                "calibration_evidence": True, "rights_cleared": True, "feature_ids": ["O-ACTIVE-DAYS"], "registry_state": "MODEL_UNAVAILABLE"},
    "UPV_RESEARCH_LOGISTIC": {"model_id": "upv-research-lr", "version": "v1.19s2", "target_id": "UPV_INSTITUTIONAL_DROPOUT", "semantics_status": "UNRESOLVED", "evaluation": "DEVELOPMENT_ONLY",
                              "calibration_evidence": True, "rights_cleared": True, "feature_ids": ["C-PARTICIPATION-DAYS"], "registry_state": "MODEL_UNAVAILABLE"},
    "UCI697_RESEARCH_PROGRESSION": {"model_id": "uci697-research", "version": "v1.20", "target_id": "UCI697_ACADEMIC_PROGRESSION", "semantics_status": "RESOLVED", "evaluation": "DEVELOPMENT_ONLY",
                                    "calibration_evidence": False, "rights_cleared": True, "feature_ids": ["C-ASSESSMENT-PARTICIPATION"], "registry_state": "MODEL_UNAVAILABLE"},
}


class Run:
    def __init__(self, name):
        self.name, self.steps, self.t0 = name, [], time.time()
        Run.last = self

    def step(self, name, value):
        self.steps.append({"step": name, "result": value})
        return value

    def out(self, **extra):
        return dict({"label": LABEL, "scenario": self.name, "evidence_class": "SIMULATED", "approvals": "ALL SIMULATED - never authorize production", "steps": self.steps,
                     "runtime_seconds": round(time.time() - self.t0, 1)}, **extra)


def compact(res):
    cmp_ = res.get("strategy_comparison") or {}
    return {"selected": cmp_.get("selected"), "development_prevalence": cmp_.get("development_prevalence"), "pooling": cmp_.get("pooling"),
            "strategies": {k: {kk: vv for kk, vv in v.items() if kk in ("status", "dev_ap", "dev_brier", "ap_interval", "source_weight_investigation", "chosen_weight")} for k, v in (cmp_.get("strategies") or {}).items()},
            "decision": res.get("decision"), "status": res.get("status"), "version": res.get("version"), "criteria": res.get("criteria")}


def make_platform(root, name):
    P = pl.Platform(os.path.join(root, name), sim.POLICY, nonce="SIM-" + name)
    return P


def setup_tenant(P, tenant, domains, objectives, offset=14.0):
    P.register_tenant(tenant)
    P.set_rights(tenant, "SYNTHETIC_ONLY")
    c = {"req": P.issue_context(tenant, tenant + "-req", ["institution_requester"]), "rev": P.issue_context(tenant, tenant + "-rev", ["institution_reviewer"]),
         "plat": P.issue_context(tenant, tenant + "-plat", ["platform_reviewer"])}
    P.configure_institution(c["req"], list(domains), list(objectives), offset)
    for e, r in sim.institution_records(tenant, domains):
        P.ingest(c["req"], e, r)
    return c


def ingest_cohort(P, c, tenant, period, n, seed, sp):
    recs, ids = sim.cohort_records(tenant, period, n, seed, sp)
    return P.ingest_many(c["req"], recs), ids


def register_baseline(P, bid, domains, objective_name, features, tenant_label, kind, periods, seed, sp):
    rows, view = sim.private_rows(tenant_label, domains, objective_name, periods, seed, sp)
    sg = ob.semantic_signatures(view)
    d, r = sim.baseline_from_rows(bid, domains, objective_name, features, rows, {f: sg[f] for f in features})
    out = P.register_public_baseline(d, r)
    return dict(out, rows=len(r), positives=sum(x["label"] for x in r))


def baseline_refusals(P):
    out = {}
    for name, card in RESEARCH_CARDS.items():
        d = {"baseline_id": name.replace("_", "-"), "origin": "PUBLIC_QUALIFIED", "domains": ["ONLINE"], "objective": WD, "target_id": card["target_id"], "feature_ids": card["feature_ids"],
             "semantic_signatures": {}, "dictionary_version": ob.pf.DICTIONARY_VERSION, "card": card}
        try:
            P.register_public_baseline(d, [{"features": {card["feature_ids"][0]: 1.0}, "label": 1}, {"features": {card["feature_ids"][0]: 0.0}, "label": 0}])
            out[name] = "REGISTERED_UNEXPECTEDLY"
        except Refused as err:
            out[name] = str(err)
    return out


# ============================================================================== A: university =======================================================================
def scenario_a(root, seed=5):
    R = Run("A_university")
    P = make_platform(root, "A")
    T = "T-UNI"
    c = setup_tenant(P, T, ["UNIVERSITY"], [WD, "NON_PROGRESSION_RISK"])
    sp = sim.spec(kind="UNIVERSITY", outcomes=("WITHDRAWAL", "PROGRESSION"), late_p=0.1, corr_p=0.05, repeat=0.1, b_theta=1.8, c1=1.2)
    R.step("research models cannot be registered as baselines", baseline_refusals(P))
    R.step("mechanism-only synthetic baseline", register_baseline(P, "PUB-UNI", ["UNIVERSITY"], WD, ["O-ACTIVE-DAYS", "O-DIGITAL-EVENTS", "U-ACADEMIC-ONTIME-RATE", "C-ASSESSMENT-PARTICIPATION"],
                                                                 "PUB-UNI", "UNIVERSITY", {1: 250, 2: 250}, 1000, sim.spec(kind="UNIVERSITY")))
    R.step("readiness before any data", P.readiness(c["req"], WD)["state"])
    ing = {}
    for p in (1, 2, 3):
        ing[p], _ = ingest_cohort(P, c, T, p, 150, seed, sp)
    # injected data-quality events: a duplicate delivery, an invalid timestamp, a conflicting outcome version
    recs, _ = sim.cohort_records(T, 1, 3, seed, sp)
    first = next(r for e, r in recs if e == "enrollment")
    R.step("duplicate delivery", P.ingest(c["req"], "enrollment", first))
    R.step("invalid timestamp", P.ingest(c["req"], "enrollment", dict(first, event_time=-3.0)))
    out1 = next(r for e, r in recs if e == "outcome_event" and r["outcome_version"] == 1)
    R.step("conflicting outcome under the same natural key", P.ingest(c["req"], "outcome_event", dict(out1, value=not out1["value"])))
    R.step("quarantine summary (own tenant, no values)", P.quarantine_summary(c["req"]))
    R.step("ingestion counts", ing)
    R.step("feature compatibility", P.feature_compatibility(c["req"])["summary"])
    P.set_clock(395)
    R.step("readiness at clock 395", P.readiness(c["req"], WD)["state"])
    b1 = P.build_dataset(c["req"], WD)
    ds1 = b1["manifest"]["dataset_id"]
    R.step("dataset v1", {k: b1["manifest"][k] for k in ("dataset_id", "version", "rows", "classes", "excluded", "row_fingerprint")})
    R.step("dataset v1 rebuilt (idempotent)", P.build_dataset(c["req"], WD)["status"])
    R.step("dataset readiness v1", P.dataset_readiness(c["req"], ds1))
    r1 = P.request_training(c["req"], WD, [ds1], "AUTO", {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}, "first model", baseline_ids=["PUB-UNI"])
    R.step("initial training request (AUTO strategy)", compact(r1))
    r1b = P.request_training(c["req"], WD, [ds1], "AUTO", {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}, "first model", baseline_ids=["PUB-UNI"])
    R.step("same request replayed (idempotent)", {"replayed": r1b.get("replayed"), "request_id": r1b["request_id"]})
    try:
        P.request_training(c["req"], WD, [ds1], "B_INSTITUTION_ONLY", {"dev_cutoff": 295, "eval_from": 310, "eval_to": 395}, "tuning on a consumed window", baseline_ids=[])
        R.step("evaluation window reuse", "NOT_REFUSED")
    except Refused as err:
        R.step("evaluation window reuse", {"refused": True, "reason": str(err)})
    v1 = r1.get("version")
    if r1.get("decision") == "PASS":
        R.step("SIMULATED approval v1", P.review(c["rev"], v1, "APPROVE", "simulated"))
        try:
            P.review(c["req"], v1, "ACTIVATE")
        except (Denied, Refused) as err:
            R.step("requester cannot activate", str(err))
        R.step("SIMULATED activation v1", P.review(c["rev"], v1, "ACTIVATE", "simulated"))
    R.step("readiness after activation", P.readiness(c["req"], WD)["state"])
    R.step("objective separation: NON_PROGRESSION_RISK has its own state", P.readiness(c["req"], "NON_PROGRESSION_RISK")["state"])
    # predictions for cohort 4 (in progress) and cohort 5 (covariate shift: lower engagement)
    sp5 = dict(sp, theta_shift=-0.8)
    _, ids4 = ingest_cohort(P, c, T, 4, 150, seed, sp)
    P.set_clock(440)
    n_pred = 0
    sample = None
    for lid in ids4:
        course = "C-%s-4" % T
        enr = P.fs.read(("tenants", T, "config.json"))  # keeps the path check exercised
        e = P.canon.view(T).records("enrollment", learner_id=lid, course_id=course)[0]
        resp = P.predict(c["req"], WD, lid, course, e["enrolled_at"] + 14.0)
        n_pred += 1 if resp["prediction"] and resp["prediction"]["score"] is not None else 0
        sample = sample or resp
    R.step("predictions for cohort 4", {"scored": n_pred, "cohort": len(ids4)})
    R.step("example prediction response (explanation is non-causal, none when unavailable)", sample)
    R.step("deterministic measurement for one learner", P.measure(c["req"], ids4[0], "C-%s-4" % T, 100.0 * 4 + 20)["features"])
    _, ids5 = ingest_cohort(P, c, T, 5, 150, seed, sp5)
    P.set_clock(540)
    for lid in ids5:
        course = "C-%s-5" % T
        e = P.canon.view(T).records("enrollment", learner_id=lid, course_id=course)[0]
        P.predict(c["req"], WD, lid, course, e["enrolled_at"] + 14.0)
    P.set_clock(600)
    mon = P.monitor(c["req"], WD, now=600)
    if not mon.get("monitored"):
        R.step("monitoring at clock 600", mon)
        mon = None
    if mon:
      R.step("monitoring at clock 600 (cohort 5 had lower engagement; relation unchanged)", {"distribution_flags": mon["distribution"].get("flags"), "distribution_status": mon["distribution"].get("status"),
                                                                                      "performance": {k: mon["performance"].get(k) for k in ("status", "flags", "n_matured_predictions", "current", "reference")},
                                                                                      "label_corrections_since_training": mon["label_corrections_since_training"], "recommendation": mon["recommendation"]})
    _, ids6 = ingest_cohort(P, c, T, 6, 150, seed, sp)
    P.set_clock(700)
    b2 = P.build_dataset(c["req"], WD)
    ds2 = b2["manifest"]["dataset_id"]
    R.step("dataset v2 (late and corrected outcomes arrived)", {"dataset_id": ds2, "version": b2["manifest"]["version"], "rows": b2["manifest"]["rows"], "diff_from_parent": b2["manifest"]["diff_from_parent"],
                                                              "classes": b2["manifest"]["classes"]})
    el = P.retraining_eligibility(c["req"], WD, ds2)
    R.step("retraining eligibility", {"eligible": el["eligible"], "triggers": el["triggers"], "reasons": el["reasons"], "checks": {k: v["pass"] for k, v in el["checks"].items()}})
    um = P.compare_updates(c["req"], WD, ds2, 595, 600, 695, 300)
    R.step("update modes compared on a separate validation cohort", {"recommended": um["recommended"], "reason": um["reason"], "modes": um["modes"]})
    if el["eligible"]:
        r2 = P.request_training(c["req"], WD, [ds2], "AUTO", {"dev_cutoff": 595, "eval_from": 600, "eval_to": 695}, "controlled retraining", kind="retraining", baseline_ids=["PUB-UNI"])
    else:
        r2 = {"status": "RETRAINING_NOT_ELIGIBLE", "reasons": el["reasons"]}
    R.step("controlled retraining request (never automatic)", compact(r2))
    v2 = r2.get("version")
    if r2.get("decision") == "PASS":
        P.review(c["rev"], v2, "APPROVE", "simulated")
        R.step("SIMULATED activation v2 supersedes v1", P.review(c["rev"], v2, "ACTIVATE", "simulated"))
        R.step("explanation stability v1 vs v2", P.explanation_stability(c["req"], WD, [v1, v2]))
        R.step("SIMULATED rollback to v1 (gates re-run)", P.review(c["rev"], v1, "ROLLBACK", "simulated"))
    R.step("versions", P.versions(c["req"], WD))
    # revocation propagates through the lineage
    victims = [d for d in P._dataset(T, ds1)["rows"][:3]]
    rv = P.revoke(c["rev"], "learners", sorted({x["learner_id"] for x in victims}), "CONSENT_WITHDRAWN")
    R.step("SIMULATED revocation of three learners", rv)
    R.step("readiness after revocation", P.readiness(c["req"], WD))
    try:
        P.review(c["rev"], v1, "ROLLBACK", "onto a revoked model")
        R.step("rollback onto a revoked model", "NOT_REFUSED")
    except Refused as err:
        R.step("rollback onto a revoked model", {"refused": True, "reason": str(err)})
    R.step("prediction after revocation", {k: v for k, v in P.predict(c["req"], WD, ids4[0], "C-%s-4" % T, 420.0)["prediction"].items() if k in ("model_available", "model_state", "score", "abstention_reason")})
    R.step("lifecycle log chain valid", P.verify_events(c["req"]))
    R.step("MLOps evidence of the first request", P.mlops_evidence(c["req"], r1["request_id"]))
    return R.out(tenant=T), P, c


# ============================================================================== B: vocational =======================================================================
def scenario_b(root, seed=6):
    R = Run("B_vocational")
    P = make_platform(root, "B")
    T = "T-VOC"
    c = setup_tenant(P, T, ["VOCATIONAL"], ["NON_COMPLETION_RISK", WD])
    sp = sim.spec(kind="VOCATIONAL", outcomes=("COMPLETION",), b0=-0.2, b_theta=1.5)
    R.step("baseline for a DIFFERENT target registered (withdrawal)", register_baseline(P, "PUB-F2F-WD", ["FACE_TO_FACE"], WD, ["F-ATTENDANCE-RATE", "F-ABSENCE-COUNT"], "PUB-F2F", "FACE_TO_FACE", {1: 300, 2: 300}, 1001,
                                                                                         sim.spec(kind="FACE_TO_FACE")))
    for p in (1, 2, 3):
        ingest_cohort(P, c, T, p, 110, seed, sp)
    P.set_clock(395)
    R.step("feature compatibility (physical attendance; no LMS)", {k: v["status"] for k, v in P.feature_compatibility(c["req"])["features"].items()})
    R.step("readiness for withdrawal objective (institution records completion outcomes only)", P.readiness(c["req"], WD)["state"])
    b = P.build_dataset(c["req"], "NON_COMPLETION_RISK")
    ds = b["manifest"]["dataset_id"]
    R.step("dataset", {"rows": b["manifest"]["rows"], "classes": b["manifest"]["classes"], "unknown_rate": {k: round(v, 3) for k, v in b["manifest"]["unknown_rate"].items() if v > 0}})
    r = P.request_training(c["req"], "NON_COMPLETION_RISK", [ds], "AUTO", {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}, "first model", baseline_ids=["PUB-F2F-WD"])
    R.step("training: the withdrawal baseline is refused for the completion target", compact(r))
    R.step("skill improvement measurement (observed, not causal)", P.skill_measurement(c["req"]))
    R.step("readiness", P.readiness(c["req"], "NON_COMPLETION_RISK")["state"])
    return R.out(tenant=T), P, c


# ============================================================================== C: face to face ====================================================================
def scenario_c(root, seed=7):
    R = Run("C_face_to_face")
    P = make_platform(root, "C")
    T = "T-F2F"
    c = setup_tenant(P, T, ["FACE_TO_FACE"], [WD])
    sp = sim.spec(kind="FACE_TO_FACE", b0=0.9, b_theta=1.5)  # a higher withdrawal rate than the baseline institution
    R.step("baseline (lower withdrawal rate)", register_baseline(P, "PUB-F2F", ["FACE_TO_FACE"], WD, ["F-ATTENDANCE-RATE", "F-ABSENCE-COUNT"], "PUB-F2F2", "FACE_TO_FACE", {1: 300, 2: 300}, 1002, sim.spec(kind="FACE_TO_FACE")))
    for p in (1, 2, 3):
        ingest_cohort(P, c, T, p, 130, seed, sp)
    P.set_clock(395)
    b = P.build_dataset(c["req"], WD)
    ds = b["manifest"]["dataset_id"]
    r = P.request_training(c["req"], WD, [ds], "AUTO", {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}, "first model", baseline_ids=["PUB-F2F"])
    R.step("training (A, D, E, C and B compared on development data)", compact(r))
    R.step("readiness", P.readiness(c["req"], WD)["state"])
    R.step("candidate comparison", {k: P.candidate_comparison(c["req"], r["version"]).get(k) for k in ("decision", "criteria", "cohort")} if r.get("version") else None)
    return R.out(tenant=T), P, c


# ============================================================================== D: online with concept change ==========================================================
def scenario_d(root, seed=8):
    R = Run("D_online")
    P = make_platform(root, "D")
    T = "T-ONL"
    c = setup_tenant(P, T, ["ONLINE"], [WD])
    sp1 = sim.spec(kind="ONLINE", b_theta=0.2, b_ab=1.5, s1=1.8, late_p=0.05)  # outcomes depend on assessment ability here, not on engagement as at the baseline institution
    sp_new = dict(sp1, b_theta=-0.4, b_ab=-0.3, b0=-0.4)  # the relation changes again later (concept shift)
    R.step("baseline online (engagement-driven relation)", register_baseline(P, "PUB-ONL", ["ONLINE"], WD, ["O-ACTIVE-DAYS", "O-DIGITAL-EVENTS", "C-ASSESSMENT-PARTICIPATION"], "PUB-ONL", "ONLINE", {1: 300, 2: 300}, 1003,
                                                                           sim.spec(kind="ONLINE")))
    R.step("baseline built on attendance (face-to-face) cannot serve an LMS-only institution", register_baseline(P, "PUB-F2F-ATT", ["FACE_TO_FACE"], WD, ["F-ATTENDANCE-RATE", "F-ABSENCE-COUNT"], "PUB-F2F3", "FACE_TO_FACE",
                                                                                                                {1: 300, 2: 300}, 1004, sim.spec(kind="FACE_TO_FACE")))
    for p in (1, 2, 3):
        ingest_cohort(P, c, T, p, 130, seed, sp1)
    P.set_clock(395)
    ds = P.build_dataset(c["req"], WD)["manifest"]["dataset_id"]
    r = P.request_training(c["req"], WD, [ds], "AUTO", {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}, "first model", baseline_ids=["PUB-ONL", "PUB-F2F-ATT"])
    R.step("training: transfer from the engagement-driven baseline vs institution-only", compact(r))
    v1 = r.get("version")
    if r.get("decision") == "PASS":
        P.review(c["rev"], v1, "APPROVE", "simulated")
        R.step("SIMULATED activation", P.review(c["rev"], v1, "ACTIVATE", "simulated"))
    for p, sp_ in ((4, sp_new), (5, sp_new)):
        _, ids = ingest_cohort(P, c, T, p, 130, seed, sp_)
        P.set_clock(100 * p + 40)
        for lid in ids:
            course = "C-%s-%d" % (T, p)
            e = P.canon.view(T).records("enrollment", learner_id=lid, course_id=course)[0]
            P.predict(c["req"], WD, lid, course, e["enrolled_at"] + 14.0)
    P.set_clock(600)
    mon = P.monitor(c["req"], WD, now=600)
    if not mon.get("monitored"):
        R.step("monitoring at 600", mon)
        return R.out(tenant=T), P, c
    R.step("monitoring at 600 (the features look the same but the outcome relation changed)", {"distribution_flags": mon["distribution"].get("flags"), "distribution_flagged": mon["distribution"].get("flagged"),
                                                                                            "performance": {k: mon["performance"].get(k) for k in ("status", "flags", "n_matured_predictions", "current", "reference")},
                                                                                            "recommendation": mon["recommendation"]})
    R.step("lifecycle log chain valid", P.verify_events(c["req"]))
    return R.out(tenant=T), P, c


# ============================================================================== E: cold start ==========================================================================
def scenario_e(root, seed=9):
    R = Run("E_cold_start")
    P = make_platform(root, "E")
    T = "T-NEW"
    P.register_tenant(T)
    P.set_rights(T, "SYNTHETIC_ONLY")
    c = {"req": P.issue_context(T, "E-req", ["institution_requester"]), "rev": P.issue_context(T, "E-rev", ["institution_reviewer"])}
    R.step("1 nothing configured", P.readiness(c["req"], WD)["state"])
    P.configure_institution(c["req"], ["ONLINE"], [WD, "ENGAGEMENT_ANALYTICS"], 14.0)
    for e, r in sim.institution_records(T, ["ONLINE"]):
        P.ingest(c["req"], e, r)
    R.step("2 configured, no data", P.readiness(c["req"], WD)["state"])
    sp = sim.spec(kind="ONLINE", pending=True)
    _, ids = ingest_cohort(P, c, T, 1, 30, seed, sp)
    P.set_clock(60)
    R.step("3 thirty learners, outcomes pending", P.readiness(c["req"], WD)["state"])
    _, ids2 = ingest_cohort(P, c, T, 2, 130, seed, dict(sp, pending=True))
    P.set_clock(230)
    R.step("4 enough learners enrolled, but their outcomes are still PENDING", {k: v for k, v in P.readiness(c["req"], WD).items() if k in ("state", "reasons", "learners_enrolled", "mature_labelled_rows")})
    P.set_clock(300)
    R.step("4b outcomes matured: enough support, no model trained yet (training may be requested)", {k: v for k, v in P.readiness(c["req"], WD).items() if k in ("state", "reasons", "mature_labelled_rows")})
    pred = P.predict(c["req"], WD, ids[0], "C-%s-1" % T, 120.0)
    R.step("no model: no invented risk prediction, no explanation", {k: v for k, v in pred["prediction"].items() if k in ("model_available", "model_state", "score", "abstention_reason", "reasons")})
    R.step("deterministic measurement stays available", {k: v["state"] for k, v in P.measure(c["req"], ids[0], "C-%s-1" % T, 120.0)["features"].items()})
    R.step("engagement analytics is measurement-only", P.readiness(c["req"], "ENGAGEMENT_ANALYTICS"))
    R.step("a model objective cannot be requested for a measurement objective", _refusal(lambda: P.request_training(c["req"], "SKILL_IMPROVEMENT", ["DS-x"], "AUTO", {"dev_cutoff": 1, "eval_from": 2, "eval_to": 3}, "x")))
    # a second institution records only completion outcomes: the withdrawal objective has no target data
    T2 = "T-NEW2"
    P.register_tenant(T2)
    P.set_rights(T2, "SYNTHETIC_ONLY")
    c2 = {"req": P.issue_context(T2, "E2-req", ["institution_requester"])}
    P.configure_institution(c2["req"], ["ONLINE"], [WD], 14.0)
    for e, r in sim.institution_records(T2, ["ONLINE"]):
        P.ingest(c2["req"], e, r)
    ingest_cohort(P, c2, T2, 1, 140, seed, sim.spec(kind="ONLINE", outcomes=("COMPLETION",)))
    P.set_clock(400)
    R.step("5 institution records COMPLETION outcomes only; the objective is WITHDRAWAL", P.readiness(c2["req"], WD)["state"])
    # a third institution reaches enough mature outcomes
    T3 = "T-NEW3"
    P.register_tenant(T3)
    P.set_rights(T3, "SYNTHETIC_ONLY")
    c3 = {"req": P.issue_context(T3, "E3-req", ["institution_requester"])}
    P.configure_institution(c3["req"], ["ONLINE"], [WD], 14.0)
    for e, r in sim.institution_records(T3, ["ONLINE"]):
        P.ingest(c3["req"], e, r)
    for p in (1, 2):
        ingest_cohort(P, c3, T3, p, 90, seed, sim.spec(kind="ONLINE"))
    P.set_clock(400)
    R.step("6 enough mature outcomes, no model trained yet", {k: v for k, v in P.readiness(c3["req"], WD).items() if k in ("state", "reasons", "mature_labelled_rows", "training_may_be_requested")})
    return R.out(tenant=T), P, c


def _refusal(fn):
    try:
        fn()
        return {"refused": False}
    except (Refused, Denied) as err:
        return {"refused": True, "reason": str(err)}


# ============================================================================== controlled adaptation experiments ======================================================
def adaptation_experiment(seeds=(1, 2), sizes=(60, 150, 300), test_n=300):
    """Strategies compared on the institution's development data, then scored on a LATER, learner-disjoint cohort. Reports where adaptation helps and where it does not."""
    feats = ["O-ACTIVE-DAYS", "O-DIGITAL-EVENTS", "C-ASSESSMENT-PARTICIPATION"]
    brows, _ = sim.private_rows("PUB-EXP", ["ONLINE"], WD, {1: 500}, 4242, sim.spec(kind="ONLINE"))
    bdesc, bpub = sim.baseline_from_rows("PUB-EXP", ["ONLINE"], WD, feats, brows, {f: "std" for f in feats})
    bl = {"PUB-EXP": dict(bdesc, qualification="MECHANISM_ONLY_SYNTHETIC", rows=bpub, pipeline=tr.baseline_pipeline(bpub, feats, sim.POLICY["seed"]))}
    scen = {"ALIGNED_relation_same_as_baseline": sim.spec(kind="ONLINE"), "CONCEPT_SHIFT_outcome_driven_by_assessment_ability": sim.spec(kind="ONLINE", b_theta=0.1, b_ab=1.6),
            "PREVALENCE_SHIFT_same_ranking_higher_withdrawal": sim.spec(kind="ONLINE", b0=1.0)}
    table = []
    pol = bs.stable(sim.POLICY)
    for sname, sp in scen.items():
        for n in sizes:
            for s in seeds:
                rows, view = sim.private_rows("EXP-" + sname[:4], ["ONLINE"], WD, {1: n, 2: test_n}, s * 100 + n, sp)
                dev = [r for r in rows if r["as_of"] < 150]
                test = [r for r in rows if r["as_of"] >= 150 and r["learner_id"] not in {x["learner_id"] for x in dev}]
                av = view.availability(ob.pf.select_profiles(["ONLINE"]))
                sg = ob.semantic_signatures(view)
                plan = tr.feature_plan(dev, [f for f in ob.usable_features(["ONLINE"]) if av[f]["status"] == "AVAILABLE"], pol["max_unknown_rate"])
                cp = {"PUB-EXP": tr.baseline_compat(bl["PUB-EXP"], WD, {"availability": av, "signatures": sg}, pol, ["ONLINE"])}
                try:
                    comp = tr.compare_strategies(dev, plan, bl, cp, pol, s)
                except Refused as err:
                    table.append({"scenario": sname, "dev_n": n, "seed": s, "status": "REFUSED:" + str(err)})
                    continue
                yt = [r["label"] for r in test]
                prev = sum(yt) / len(yt)
                for name, pipe in sorted(comp["pipelines"].items()):
                    sc = tr.score_pipeline(pipe, test)
                    if any(v is None for v in sc):
                        table.append({"scenario": sname, "dev_n": n, "seed": s, "strategy": name, "status": "ABSTAINS"})
                        continue
                    table.append({"scenario": sname, "dev_n": n, "seed": s, "strategy": name, "selected_by_rule": name == comp["selected"], "dev_ap": comp["strategies"][name]["dev_ap"],
                                  "test_ap": tr.ev.average_precision(yt, sc), "test_brier": tr.ev.brier(yt, sc), "test_prevalence": prev, "dev_prevalence": comp["development_prevalence"],
                                  "pooling_claim": (comp["pooling"].get(name) or {}).get("claim"), "status": "OK"})
                table.append({"scenario": sname, "dev_n": n, "seed": s, "strategy": "RULE_SELECTION", "selected": comp["selected"], "status": "OK"})
    return {"label": LABEL, "evidence_class": "SIMULATED", "note": "synthetic mechanism experiment: read each row as 'what this rule did on invented data', not as a performance claim", "rows": table,
            "policy_origin": sim.POLICY["policy_origin"], "seeds": list(seeds), "sizes": list(sizes), "test_n": test_n}
