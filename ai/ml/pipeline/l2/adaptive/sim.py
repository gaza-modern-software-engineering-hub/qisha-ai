"""SYNTHETIC institutions, adaptation-strategy experiments and the end-to-end demonstration for the QALE prototype (v1.10).
Every number produced here comes from generated data with a stated seed: it is a mechanism demonstration, NEVER a research result or a performance claim.
Fictional institutions A (sufficient data), B (different distribution and later corrupted labels), C (cold start). Tenants never share records."""
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qale  # noqa: E402
import evaluate as ev  # noqa: E402
import models  # noqa: E402

LABEL = "SYNTHETIC_DEMONSTRATION_NOT_A_RESEARCH_RESULT"
NONCE = "SYNTHETIC-DEMO-NONCE-NOT-A-SECRET"
# SYNTHETIC_CONFIG: stand-ins for owner-set policy values; never operational defaults
POLICY = {"min_labelled": 120, "min_positives": 20, "min_negatives": 20, "min_new_mature_labels": 150, "min_eval_labelled": 60, "min_eval_positives": 10, "min_eval_negatives": 10,
          "max_unknown_rate": 0.4, "promotion_min_ap_gain": 0.0, "drift_psi_threshold": 0.25,
          "grid": {"M2-logistic": [{"C": 1.0, "class_weight": None}, {"C": 1.0, "class_weight": "balanced"}], "M3-tree": [{"max_depth": 2, "min_leaf": 8, "class_weight": "balanced"}]},
          "calibration": "platt", "threshold_policy": "max_f1_on_development_oof", "seed": 7, "k_folds": 3, "bootstrap_resamples": 80, "bootstrap_tail": 0.05}
RETENTION = {"max_age_ticks": 250, "purge_revoked": True}  # SYNTHETIC_CONFIG: production retention values are owner decisions
INSTITUTIONS = {  # fictional tenants; B has a different distribution and a different feature-outcome relation
    "A": {"mu_days": 8.0, "sd_days": 3.0, "p_submit": 0.6, "b0": -0.6, "b_days": 0.55, "b_sub": -0.7},
    "B": {"mu_days": 4.0, "sd_days": 2.5, "p_submit": 0.35, "b0": -0.9, "b_days": 0.25, "b_sub": -1.1},
    "C": {"mu_days": 7.0, "sd_days": 3.0, "p_submit": 0.5, "b0": -0.7, "b_days": 0.5, "b_sub": -0.8},
}
A_SHIFTED = {"mu_days": 8.0, "sd_days": 3.0, "p_submit": 0.6, "b0": -0.4, "b_days": -0.8, "b_sub": 0.9}  # A's course design changed: the outcome relation moved
SURROGATE = {"mu_days": 6.0, "sd_days": 3.0, "p_submit": 0.5, "b0": -0.7, "b_days": 0.45, "b_sub": -0.8}  # synthetic stand-in for a public dataset (NOT OULAD)
ACT, SUB = "F-T01-ACT-DAYS", "F-T01-SUBMITTED"


def tick(period, part):  # features are observed early in the cohort's term, the outcome late in the same term
    return 100 * period + (10 if part == "features" else 90)


def gen(tenant, n_learners, period, seed, spec, drift=0.0, flip=0.0, unlabelled=0.0, start=0, source="observed_outcome"):
    """Canonical records (the platform's own schema)."""
    rng = random.Random("%s|%s|%s" % (tenant, period, seed))
    out = []
    for i in range(n_learners):
        days = max(0, int(round(rng.gauss(spec["mu_days"] + drift, spec["sd_days"]))))
        sub = sum(1 for _ in range(3) if rng.random() < spec["p_submit"])
        z = spec["b0"] + spec["b_days"] * (days - spec["mu_days"]) / spec["sd_days"] + spec["b_sub"] * (sub - 1.5)
        y = 1 if rng.random() < 1 / (1 + math.exp(-z)) else 0
        if flip and rng.random() < flip:
            y = 1 - y
        f = {ACT: None if rng.random() < 0.06 else days, SUB: None if rng.random() < 0.06 else sub}
        un = rng.random() < unlabelled
        out.append({"tenant_id": tenant, "record_id": "%s-p%d-%d" % (tenant, period, start + i), "learner_key": "%s-L%d-%d" % (tenant, period, start + i), "period": period,
                    "features_as_of": tick(period, "features"), "label_observed_tick": None if un else tick(period, "label"), "features": f, "label": None if un else y,
                    "label_source": None if un else source, "label_mature": None if un else True,
                    "source": {"schema_id": "canonical", "schema_version": 1, "mapping_sha256": "0" * 64}})
    return out


# ---- fictional institutional source schemas (different field names; B also exports a vendor score that is NOT the canonical measurement) ----------------
SCHEMAS = {
    "A": {"schema_id": "inst-a-sis", "schema_version": 1, "id_field": "student_id", "period_field": "term", "features_as_of_field": "snapshot_tick", "label_field": "withdrew",
          "label_observed_field": "outcome_tick", "label_mature_field": "outcome_final", "label_source": "observed_outcome",
          "fields": {"active_days": {"canonical": ACT, "definition": "ACTIVE_DAYS_BEFORE_PREDICTION", "unit": "days", "available_at_prediction": True},
                     "n_submitted": {"canonical": SUB, "definition": "ASSESSMENTS_SUBMITTED_BEFORE_PREDICTION", "unit": "count", "available_at_prediction": True}}},
    "B": {"schema_id": "inst-b-lms", "schema_version": 1, "id_field": "learner_ref", "period_field": "cohort", "features_as_of_field": "asof_tick", "label_field": "dropout_flag",
          "label_observed_field": "dropout_known_tick", "label_mature_field": "dropout_confirmed", "label_source": "observed_outcome",
          "fields": {"days_active_vle": {"canonical": ACT, "definition": "ACTIVE_DAYS_BEFORE_PREDICTION", "unit": "days", "available_at_prediction": True},
                     "assessments_handed_in": {"canonical": SUB, "definition": "ASSESSMENTS_SUBMITTED_BEFORE_PREDICTION", "unit": "count", "available_at_prediction": True},
                     "engagement_index": {"canonical": ACT, "definition": "VENDOR_ENGAGEMENT_SCORE", "unit": "days", "available_at_prediction": True}}},
    "C": {"schema_id": "inst-c-erp", "schema_version": 1, "id_field": "pid", "period_field": "semester", "features_as_of_field": "obs_tick", "label_field": "left_programme",
          "label_observed_field": "left_known_tick", "label_mature_field": "left_final", "label_source": "observed_outcome",
          "fields": {"days_with_activity": {"canonical": ACT, "definition": "ACTIVE_DAYS_BEFORE_PREDICTION", "unit": "days", "available_at_prediction": True},
                     "submissions": {"canonical": SUB, "definition": "ASSESSMENTS_SUBMITTED_BEFORE_PREDICTION", "unit": "count", "available_at_prediction": True}}},
}
_SRC = {"A": ("active_days", "n_submitted"), "B": ("days_active_vle", "assessments_handed_in"), "C": ("days_with_activity", "submissions")}


def to_source(tenant, records):
    """Canonical synthetic records -> rows in the institution's own export format (own field names). B also carries an incompatible vendor score."""
    m, (fd, fs) = SCHEMAS[tenant], _SRC[tenant]
    rows = []
    for r in records:
        row = {m["id_field"]: r["learner_key"].split("-", 1)[1], m["period_field"]: r["period"], m["features_as_of_field"]: r["features_as_of"], fd: r["features"][ACT], fs: r["features"][SUB],
               m["label_field"]: r["label"], m["label_observed_field"]: r["label_observed_tick"], m["label_mature_field"]: r["label_mature"]}
        if tenant == "B":
            row["engagement_index"] = 17 if r["features"][ACT] is None else r["features"][ACT] * 3 + 1  # a vendor score on its own scale: never the canonical measurement
        rows.append(row)
    return rows


def _fit(rows, tenant, policy, label):
    X = [dict(r["features"]) for r in rows]
    y = [r["label"] for r in rows]
    L = [r["learner_key"] for r in rows]
    F = [qale._h("fold", tenant, l) % policy["k_folds"] for l in L]
    run = {"evidence": {}, "ctx": {"dataset_id": "SYNTHETIC-" + label, "dataset_version": "demo"}, "request": {"mode": "SYNTHETIC_TEST"}}
    return models.develop(X, y, L, F, list(qale.FEATURES), policy["grid"], None, policy["calibration"], policy["threshold_policy"], policy["seed"], run)


def _score(sel, rows):
    return models.apply_calibration(sel["calibration"], models.predict_proba(sel["model"], models.transform(sel["preprocessor"], [dict(r["features"]) for r in rows])))


def _report(scores, rows, policy):
    y, L = [r["label"] for r in rows], [r["learner_key"] for r in rows]
    ci = ev.cluster_bootstrap(ev.average_precision, y, scores, L, policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])
    return {"average_precision": ev.average_precision(y, scores), "ap_interval": ci["interval"], "roc_auc": ev.roc_auc(y, scores), "brier": ev.brier(y, scores)}


def strategies(tenant, train, evl, baseline_sel, surrogate_rows, policy):
    """A shared research baseline transfer | B institution-only | C public surrogate + institution | D institution recalibration of the baseline.
    All are scored on the tenant's own LATER evaluation cohort; tenant rows are used only inside this tenant's computation."""
    out = {}
    out["A_shared_baseline_transfer"] = _report(_score(baseline_sel, evl), evl, policy)
    b = _fit(train, tenant, policy, tenant)
    out["B_institution_only"] = _report(_score(b["selected"], evl), evl, policy) if b["selected"] else {"status": "NO_MODEL_SELECTED"}
    c = _fit(surrogate_rows + train, tenant, policy, tenant + "-with-surrogate")
    out["C_surrogate_plus_institution"] = _report(_score(c["selected"], evl), evl, policy) if c["selected"] else {"status": "NO_MODEL_SELECTED"}
    raw = models.predict_proba(baseline_sel["model"], models.transform(baseline_sel["preprocessor"], [dict(r["features"]) for r in train]))
    cal = models.fit_platt(raw, [r["label"] for r in train])  # recalibration uses the tenant's development labels only
    rec = {"calibration": cal, "model": baseline_sel["model"], "preprocessor": baseline_sel["preprocessor"]}
    out["D_recalibrated_baseline"] = _report(_score(rec, evl), evl, policy)
    out["prevalence_baseline_ap"] = sum(r["label"] for r in evl) / len(evl)
    return out


def contexts(plat, tenants=None):
    """Authenticated contexts for the registered tenants of a platform: ctx[t] = the institution's staff principal (requester + institution reviewer),
    ctx["platform:" + t] = a platform reviewer. Principals are immutable, so calling this again returns equivalent contexts."""
    ctx = {}
    for t in (tenants or plat._registered()):
        ctx[t] = plat.authenticate(plat.issue_credential(t, t + ":staff", ("institution_requester", "institution_reviewer")))
        ctx["platform:" + t] = plat.authenticate(plat.issue_credential(t, t + ":platform", ("platform_reviewer",)))
    return ctx


def platform(root, policy=POLICY, tenants=("A", "B", "C")):
    plat = qale.Platform(root, policy, nonce=NONCE)
    for t in tenants:
        plat.register_tenant(t)  # the tenant's requester-only credential exists but is not used by the demos
    return plat, contexts(plat, tenants)


def stamp(plat, ctx, t, records):
    """Canonical synthetic records -> the same records carrying the registered source of tenant t's mapping (direct ingestion requires a registered, intact source)."""
    import institution_adapter as adp
    src = {"schema_id": SCHEMAS[t]["schema_id"], "schema_version": SCHEMAS[t]["schema_version"], "mapping_sha256": adp.validate_mapping(SCHEMAS[t])["mapping_sha256"]}
    return [dict(r, source=dict(src)) for r in records]


def source_batch(plat, ctx, t, batch, records):
    return plat.ingest_source(ctx[t], t, batch, SCHEMAS[t]["schema_id"], 1, to_source(t, records))


def experiment(root, policy=POLICY, seed=5):
    """Three fictional institutions: A (sufficient data), B (different distribution), C (insufficient labels: cold start). Development = cohort 1, evaluation = LATER cohort 2."""
    plat, ctx = platform(os.path.join(root, "experiment"), policy)
    sur = gen("PUBLIC", 700, 0, seed, SURROGATE)
    for r in sur:
        r["learner_key"] = r["learner_key"].replace("PUBLIC", "S")
    base = _fit(sur, "PUBLIC", policy, "PUBLIC-SURROGATE")
    part = {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290}
    res = {"label": LABEL, "seed": seed, "surrogate": "synthetic stand-in for a public dataset (not OULAD)", "partition": part, "tenants": {}}
    for t, n in {"A": 700, "B": 500, "C": 40}.items():
        plat.register_source_mapping(ctx[t], t, SCHEMAS[t])
        source_batch(plat, ctx, t, "b1", gen(t, n, 1, seed, INSTITUTIONS[t]))
        source_batch(plat, ctx, t, "b2", gen(t, n, 2, seed, INSTITUTIONS[t]))
        d = plat._scope(ctx[t], t)
        rows, _ = plat._usable_rows(d, t, ["b1", "b2"])
        train, evl, excl = plat._plan(rows, part)
        elig = plat.eligibility(ctx[t], t, "initial", ["b1", "b2"], part)
        entry = {"train_rows": len(train), "eval_rows": len(evl), "availability": plat.model_availability(ctx[t], t), "eligibility": elig}
        entry["strategies"] = strategies(t, train, evl, base["selected"], sur, policy) if elig["eligible"] else "NOT_RUN_MODEL_UNAVAILABLE: " + ",".join(elig["reasons"])
        res["tenants"][t] = entry
    res["note"] = "No claim that pooling or transfer improves anything: read each tenant's intervals; differences inside the interval are not evidence."
    return res


def demo(root, policy=POLICY, seed=5):
    """Institutional data -> source mapping -> validation -> temporal dataset -> training -> independent evaluation -> candidate registration -> SIMULATED approval ->
    SIMULATED activation -> new data -> retraining -> fresh evaluation -> promotion or rejection -> rollback or revocation, for fictional A, B and C."""
    plat, ctx = platform(os.path.join(root, "demo"), policy)
    log = []

    def step(name, value):
        log.append({"step": name, "result": value})
        return value
    P1 = {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290}
    P2 = {"dev_cutoff": 390, "eval_from": 400, "eval_to": 490}
    for t in "ABC":
        step("mapping %s" % t, plat.register_source_mapping(ctx[t], t, SCHEMAS[t]))
    # ---- period 1 and 2: A and B have sufficient history, C a cold start ----
    for t, n in (("A", 450), ("B", 450), ("C", 40)):
        step("ingest %s p1" % t, source_batch(plat, ctx, t, "b1", gen(t, n, 1, seed, INSTITUTIONS[t])))
        step("readiness %s" % t, plat.dataset_readiness(ctx[t], t, "b1"))
        step("availability %s" % t, plat.model_availability(ctx[t], t))
    for t in "AB":
        step("ingest %s p2 (later evaluation cohort)" % t, source_batch(plat, ctx, t, "b2", gen(t, 450, 2, seed, INSTITUTIONS[t])))
    step("tenant readiness A", plat.tenant_readiness(ctx["A"], "A"))
    for t in "AB":
        r = step("training request %s initial" % t, plat.request_training(ctx[t], t, ["b1", "b2"], "initial", "first model", P1))
        if r["status"] == "PENDING_REVIEW":
            step("SIMULATED approval %s" % t, plat.review(ctx[t], t, r["candidate_version"], "APPROVE", "simulated"))
    step("training request C initial", plat.request_training(ctx["C"], "C", ["b1"], "initial", "first model", P1))
    step("predict A", plat.predict(ctx["A"], "A", [{ACT: 12, SUB: 0}, {ACT: None, SUB: None}]))
    step("predict C (cold start)", plat.predict(ctx["C"], "C", [{ACT: 5, SUB: 1}]))
    # ---- period 3 and 4: A's outcome relation moves (eligible adaptation); B receives corrupted labels (candidate must be rejected) ----
    for p in (3, 4):
        step("ingest A p%d" % p, source_batch(plat, ctx, "A", "b%d" % p, gen("A", 600, p, seed, A_SHIFTED)))
        step("ingest B p%d%s" % (p, " (a faulty export flipped 25 percent of the labels)" if p == 3 else ""),
             source_batch(plat, ctx, "B", "b%d" % p, gen("B", 600, p, seed, INSTITUTIONS["B"], flip=0.25 if p == 3 else 0.0)))
    for t in "AB":
        r = step("retraining request %s" % t, plat.request_training(ctx[t], t, ["b3", "b4"], "retraining", "new mature labels", P2))
        if r["status"] == "PENDING_REVIEW":
            step("SIMULATED approval %s %s" % (t, r["candidate_version"]), plat.review(ctx[t], t, r["candidate_version"], "APPROVE", "simulated"))
    step("lifecycle A", plat.lifecycle_events(ctx["A"], "A"))
    # ---- evaluation reuse is refused; thin fresh data defers promotion ----
    step("ingest A late period-3 records", source_batch(plat, ctx, "A", "b5", gen("A", 400, 3, seed + 1, A_SHIFTED, start=1000)))
    step("retraining request A on the consumed evaluation window", plat.request_training(ctx["A"], "A", ["b3", "b4", "b5"], "retraining", "tuning attempt", P2))
    step("retraining request A, no fresh evaluation data yet", plat.request_training(ctx["A"], "A", ["b3", "b4", "b5"], "retraining", "fresh window empty", {"dev_cutoff": 490, "eval_from": 500, "eval_to": 590}))
    step("availability A after deferral", plat.model_availability(ctx["A"], "A"))
    step("ingest A p6 (drifted)", source_batch(plat, ctx, "A", "b6", gen("A", 300, 6, seed, A_SHIFTED, drift=6.0)))
    step("drift A", plat.monitor_drift(ctx["A"], "A"))
    # ---- rollback, then revocation by lineage ----
    step("SIMULATED rollback A", plat.review(ctx["platform:A"], "A", "v2", "ROLLBACK", "simulated"))
    step("availability A after rollback", plat.model_availability(ctx["A"], "A"))
    step("SIMULATED revocation A b3", plat.revoke_dataset(ctx["A"], "A", "b3", "RIGHTS_WITHDRAWN"))
    step("availability A after revoking b3 (v1 lineage unaffected)", plat.model_availability(ctx["A"], "A"))
    step("training on a revoked dataset A", _refusal(lambda: plat.request_training(ctx["A"], "A", ["b3", "b4"], "retraining", "x", P2)))
    step("retention dry run A", plat.apply_retention(ctx["platform:A"], "A", RETENTION, 700, dry_run=True))
    step("retention A", plat.apply_retention(ctx["platform:A"], "A", RETENTION, 700, dry_run=False))
    step("provenance A v2 after purge (tombstones keep it verifiable)", plat.verify_provenance(ctx["A"], "A", "v2"))
    step("SIMULATED revocation A b1", plat.revoke_dataset(ctx["A"], "A", "b1", "CONSENT_WITHDRAWN"))
    step("availability A after revoking b1", plat.model_availability(ctx["A"], "A"))
    step("predict A (revoked)", plat.predict(ctx["A"], "A", [{ACT: 12, SUB: 0}]))
    step("rollback onto a revoked model A", _refusal(lambda: plat.review(ctx["platform:A"], "A", "v2", "ROLLBACK", "simulated")))
    step("SIMULATED revocation B b3 (corrupted batch)", plat.revoke_dataset(ctx["platform:B"], "B", "b3", "DATA_QUALITY_RECALL"))
    step("availability B (v1 untouched)", plat.model_availability(ctx["B"], "B"))
    # ---- C: cold start, then eligibility once enough mature labels arrived ----
    for p in (2, 3, 4):
        step("ingest C p%d" % p, source_batch(plat, ctx, "C", "b%d" % p, gen("C", 160, p, seed, INSTITUTIONS["C"])))
    r = step("training request C initial (after more labels)", plat.request_training(ctx["C"], "C", ["b1", "b2", "b3", "b4"], "initial", "enough labels now", P2))
    if r["status"] == "PENDING_REVIEW":
        step("SIMULATED approval C", plat.review(ctx["C"], "C", r["candidate_version"], "APPROVE", "simulated"))
    step("availability C", plat.model_availability(ctx["C"], "C"))
    step("events chain valid", {t: plat.verify_events(ctx[t], t) for t in "ABC"})
    return {"label": LABEL, "mode": qale.MODE, "approvals": "ALL SIMULATED - never authorize production", "cross_tenant_learning": qale.CROSS_TENANT_LEARNING, "steps": log}


def _refusal(fn):
    try:
        fn()
        return {"refused": False}
    except (qale.Refused, qale.Denied) as err:
        return {"refused": True, "reason": str(err)}


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    d = demo(out)
    e = experiment(out)
    with open(os.path.join(out, "demo.json"), "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, default=str)
    with open(os.path.join(out, "experiment.json"), "w", encoding="utf-8") as f:
        json.dump(e, f, indent=1, default=str)
    print(json.dumps({"label": LABEL, "demo_steps": len(d["steps"]), "tenants": {t: (v["availability"]["state"], list(v["strategies"]) if isinstance(v["strategies"], dict) else v["strategies"]) for t, v in e["tenants"].items()}}, indent=1))
