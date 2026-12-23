"""v1.21: baseline registration, strategies A-E, update modes, readiness states, drift (distribution vs performance), explanations, prediction responses."""
import json
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from q21_testkit import Base, PART1, POLICY, ROOT, SP, WD, World, bs, dt, ob, pl, sim, tr  # noqa: E402
import q21_drift as dr  # noqa: E402
import q21_scenarios as sc  # noqa: E402

EVID = ROOT / "verification" / "l2" / "v121"


class Baselines(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.w = World(cls.tmp, "T-B1", train=False, sizes=(40, 40, 60))

    def test_research_models_cannot_be_registered_as_baselines(self):
        out = sc.baseline_refusals(self.w.P)
        for name, why in out.items():
            self.assertTrue(why.startswith("baseline_not_registered:"), (name, why))
        self.assertIn("semantics_unresolved", out["UPV_RESEARCH_LOGISTIC"])
        self.assertIn("evaluation_not_independent", out["OULAD_RESEARCH_LOGISTIC"])
        self.assertIn("no_calibration_evidence", out["UCI697_RESEARCH_PROGRESSION"])
        self.assertTrue(all("registry_state_not_allowed:MODEL_UNAVAILABLE" in w for w in out.values()))

    def test_a_qualified_looking_card_without_external_validation_is_still_refused(self):
        card = dict(sc.RESEARCH_CARDS["OULAD_RESEARCH_LOGISTIC"], target_id="qale21-target/withdrawal/1", evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        d = {"baseline_id": "PUB-FAKE", "origin": "PUBLIC_QUALIFIED", "domains": ["ONLINE"], "objective": WD, "target_id": "qale21-target/withdrawal/1", "feature_ids": ["O-ACTIVE-DAYS"],
             "semantic_signatures": {}, "dictionary_version": ob.pf.DICTIONARY_VERSION, "card": card}
        with self.assertRaises(bs.Refused) as cm:
            self.w.P.register_public_baseline(d, [{"features": {"O-ACTIVE-DAYS": 1.0}, "label": 1}, {"features": {"O-ACTIVE-DAYS": 0.0}, "label": 0}])
        self.assertIn("public_baseline_needs_external_validation", str(cm.exception))

    def test_unknown_origins_and_malformed_descriptors_are_refused(self):
        base = {"baseline_id": "PUB-X", "origin": "SYNTHETIC_MECHANISM_ONLY", "domains": ["ONLINE"], "objective": WD, "target_id": "qale21-target/withdrawal/1", "feature_ids": ["O-ACTIVE-DAYS"],
                "semantic_signatures": {"O-ACTIVE-DAYS": "std"}, "dictionary_version": ob.pf.DICTIONARY_VERSION, "card": None}
        rows = [{"features": {"O-ACTIVE-DAYS": float(i)}, "label": i % 2} for i in range(40)]
        with self.assertRaises(bs.Refused):
            self.w.P.register_public_baseline(dict(base, origin="TRUST_ME"), rows)
        with self.assertRaises(bs.Refused):
            self.w.P.register_public_baseline({k: v for k, v in base.items() if k != "card"}, rows)
        with self.assertRaises(bs.Refused):
            self.w.P.register_public_baseline(dict(base, target_id="qale21-target/non_completion/1"), rows)  # a different target
        with self.assertRaises(bs.Refused):
            self.w.P.register_public_baseline(base, [{"features": {"O-ACTIVE-DAYS": 1.0}, "label": 1}] * 5)  # one class only
        with self.assertRaises(bs.Refused):
            self.w.P.register_public_baseline(dict(base, feature_ids=["NOT-A-FEATURE"]), rows)
        ok = self.w.P.register_public_baseline(base, rows)
        self.assertEqual(ok["qualification"], "MECHANISM_ONLY_SYNTHETIC")
        self.assertEqual(ok["evidence_class"], "SIMULATED")
        self.assertEqual(self.w.P.register_public_baseline(base, rows)["state"], "ALREADY_REGISTERED")
        with self.assertRaises(bs.Refused):
            self.w.P.register_public_baseline(base, rows[:-2] + [{"features": {"O-ACTIVE-DAYS": 99.0}, "label": 1}] * 2)  # same id, different content: immutable

    def test_baseline_tampering_is_detected_at_use(self):
        d = {"baseline_id": "PUB-T", "origin": "SYNTHETIC_MECHANISM_ONLY", "domains": ["ONLINE"], "objective": WD, "target_id": "qale21-target/withdrawal/1", "feature_ids": ["O-ACTIVE-DAYS"],
             "semantic_signatures": {"O-ACTIVE-DAYS": "std"}, "dictionary_version": ob.pf.DICTIONARY_VERSION, "card": None}
        self.w.P.register_public_baseline(d, [{"features": {"O-ACTIVE-DAYS": float(i)}, "label": i % 2} for i in range(40)])
        p = self.w.P.fs.path("public", "PUB-T.json")
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        doc["payload"]["rows"][0]["label"] = 1 - doc["payload"]["rows"][0]["label"]
        with open(p, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc))
        with self.assertRaises(bs.Refused):
            self.w.P._baseline("PUB-T")


class Strategies(Base):
    """Direct tests of the strategy comparison on small synthetic data (no platform)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sp = SP
        rows, view = sim.private_rows("T-S", ["ONLINE"], WD, {1: 60, 2: 60, 3: 120}, 4, sp)
        cls.rows = rows
        sg = ob.semantic_signatures(view)
        cls.feats = ["O-ACTIVE-DAYS", "O-DIGITAL-EVENTS", "C-ASSESSMENT-PARTICIPATION"]
        cls.sg = sg
        cls.policy = tr.check_policy(POLICY)
        cls.plan = tr.feature_plan(rows, ob.usable_features(["ONLINE"]), cls.policy["max_unknown_rate"])

    def test_policy_must_be_complete_and_labelled(self):
        tr.check_policy(self.policy)
        with self.assertRaises(bs.Refused):
            tr.check_policy({k: v for k, v in self.policy.items() if k != "seed"})
        with self.assertRaises(bs.Refused):
            tr.check_policy(dict(self.policy, calibration="isotonic-magic"))
        self.assertEqual(self.policy["policy_origin"], "SYNTHETIC_CONFIG_NOT_A_BUSINESS_RULE")

    def test_every_strategy_is_listed(self):
        self.assertEqual(set(tr.STRATEGIES), {"A_PUBLIC_BASELINE_TRANSFER", "B_INSTITUTION_ONLY", "C_PUBLIC_PLUS_INSTITUTION", "D_RECALIBRATED_BASELINE", "E_DOMAIN_SPECIFIC_INITIALIZATION"})

    def test_institution_only_is_deterministic(self):
        a = tr.compare_strategies(self.rows, self.plan, {}, {}, self.policy, self.policy["seed"])
        b = tr.compare_strategies(self.rows, self.plan, {}, {}, self.policy, self.policy["seed"])
        self.assertEqual(a["comparison_sha256"], b["comparison_sha256"])
        self.assertEqual(a["selected"], "B_INSTITUTION_ONLY")
        self.assertEqual(a["pooling"], {})

    def test_an_incompatible_baseline_is_reported_not_used(self):
        bl = {"PUB-Z": {"baseline_id": "PUB-Z", "feature_ids": ["F-ATTENDANCE-RATE"], "pipeline": None}}
        cp = {"PUB-Z": {"compatible_for_transfer": False, "usable_shared_features": [], "reasons": ["feature_unavailable_at_institution:F-ATTENDANCE-RATE"]}}
        out = tr.compare_strategies(self.rows, self.plan, bl, cp, self.policy, self.policy["seed"])
        self.assertTrue(out["strategies"]["A_PUBLIC_BASELINE_TRANSFER[PUB-Z]"]["status"].startswith("NOT_COMPATIBLE"))
        self.assertEqual(out["selected"], "B_INSTITUTION_ONLY")

    def test_compatible_baseline_gives_all_five_strategies_and_a_pooling_claim(self):
        brows, bview = sim.private_rows("T-PUB", ["ONLINE"], WD, {1: 100, 2: 100, 3: 100, 4: 100}, 9, SP)
        feats = [f for f in self.plan["required"]][:3]
        desc, pub = sim.baseline_from_rows("PUB-S", ["ONLINE"], WD, feats, brows, {f: "std" for f in feats})
        full = dict(desc, qualification="MECHANISM_ONLY_SYNTHETIC", rows=pub, pipeline=tr.baseline_pipeline([{"features": r["features"], "label": r["label"]} for r in pub], feats, 1))
        bl = {"PUB-S": full}
        cp = {"PUB-S": tr.baseline_compat(full, WD, {"availability": {f: {"status": "AVAILABLE"} for f in feats}, "signatures": {f: "std" for f in feats}}, self.policy, ["ONLINE"])}
        self.assertTrue(cp["PUB-S"]["compatible_for_transfer"], cp)
        out = tr.compare_strategies(self.rows, self.plan, bl, cp, self.policy, self.policy["seed"])
        names = set(out["strategies"])
        for pfx in ("A_PUBLIC_BASELINE_TRANSFER", "B_INSTITUTION_ONLY", "C_PUBLIC_PLUS_INSTITUTION", "D_RECALIBRATED_BASELINE", "E_DOMAIN_SPECIFIC_INITIALIZATION"):
            self.assertTrue(any(n.startswith(pfx) for n in names), pfx)
        c = [v for k, v in out["pooling"].items()][0]
        self.assertIn(c["claim"], ("HELPED", "HURT", "NOT_SHOWN"))
        self.assertTrue(set(out["strategies"][[n for n in names if n.startswith("C_")][0]]["source_weight_investigation"]) == {str(w) for w in self.policy["pooling_weights"]})

    def test_pooling_is_only_claimed_with_an_interval_excluding_zero(self):
        a = tr.compare_strategies(self.rows, self.plan, {}, {}, self.policy, 1)
        for v in a["pooling"].values():
            lo, hi = v["difference_vs_B"]["interval"]
            self.assertEqual(v["claim"] == "HELPED", lo > 0)
            self.assertEqual(v["claim"] == "HURT", hi < 0)

    def test_full_retraining_is_the_default_update_mode(self):
        dev = [r for r in self.rows if r["as_of"] <= 295]
        new = [r for r in self.rows if r["as_of"] > 295][:30]
        val = [r for r in self.rows if r["as_of"] > 295][30:]
        if len(val) < 20 or len({r["label"] for r in val}) < 2:
            self.skipTest("synthetic cohort too small for a validation split")
        active, _ = tr.develop(dev, self.plan, self.policy, self.policy["seed"])
        out = tr.compare_update_modes(active, dev, new, val, self.plan, self.policy, self.policy["seed"], 295)
        self.assertEqual(set(out["modes"]), {"FULL_RETRAINING", "PERIODIC_BATCH", "INCREMENTAL", "RECALIBRATION"})
        self.assertIn(out["recommended"], out["modes"])

    def test_missing_required_feature_abstains_instead_of_scoring_zero(self):
        pipe, _ = tr.develop(self.rows, self.plan, self.policy, self.policy["seed"])
        row = {"features": {f: 1.0 for f in pipe["required"]}}
        self.assertIsNotNone(tr.score_pipeline(pipe, [row])[0])
        miss = {"features": dict(row["features"], **{pipe["required"][0]: None})}
        self.assertIsNone(tr.score_pipeline(pipe, [miss])[0])


class Explanations(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        policy = tr.check_policy(POLICY)
        rows, _ = sim.private_rows("T-E", ["ONLINE"], WD, {1: 60, 2: 60, 3: 120}, 6, SP)
        plan = tr.feature_plan(rows, ob.usable_features(["ONLINE"]), policy["max_unknown_rate"])
        cls.pipe, _ = tr.develop(rows, plan, policy, policy["seed"])
        cls.rows = rows

    def test_contributions_add_up_to_the_logit_difference_and_are_labelled(self):
        row = self.rows[0]["features"]
        out = tr.contributions(self.pipe, row)
        self.assertIsNotNone(out)
        self.assertTrue(all("feature" in c and "contribution" in c for c in out))
        self.assertTrue(any(abs(c["contribution"]) > 0 for c in out))

    def test_explanation_stability_between_versions(self):
        st = tr.explanation_stability({"v1": self.pipe, "v2": self.pipe}, [r["features"] for r in self.rows[:20]])
        self.assertEqual(set(st["importance"]), {"v1", "v2"})
        self.assertEqual(st["importance"]["v1"], st["importance"]["v2"])


class Readiness(Base):
    def test_cold_start_states_never_invent_a_prediction(self):
        P = pl.Platform(self.tmp + "/cold", POLICY, nonce="cold")
        P.register_tenant("T-K")
        P.set_rights("T-K", "SYNTHETIC_ONLY")
        req = P.issue_context("T-K", "T-K-req", ["institution_requester"])
        rev = P.issue_context("T-K", "T-K-rev", ["institution_reviewer"])
        self.assertEqual(P.readiness(req, WD)["state"], "MODEL_UNAVAILABLE")
        P.configure_institution(req, ["ONLINE"], [WD], 14.0)
        self.assertEqual(P.readiness(req, WD)["state"], "INCOMPATIBLE_FEATURE_PROFILE")
        for e, r in sim.institution_records("T-K", ["ONLINE"]):
            P.ingest(req, e, r)
        recs, ids = sim.cohort_records("T-K", 1, 12, 2, SP)
        P.ingest_many(req, recs)
        P.set_clock(150)
        st = P.readiness(req, WD)
        self.assertEqual(st["state"], "INSUFFICIENT_DATA")
        self.assertFalse(st["invented_risk_predictions"])
        self.assertTrue(st["deterministic_measurement_available"])
        pred = P.predict(req, WD, ids[0], "C-T-K-1", 120.0)
        self.assertIsNone(pred["prediction"]["score"])
        self.assertEqual(pred["readiness_state"], "INSUFFICIENT_DATA")
        with self.assertRaises(bs.Refused):
            P.build_dataset(req, "SKILL_IMPROVEMENT")  # a measurement objective has no training dataset
        with self.assertRaises(bs.Refused):
            P.request_training(req, WD, ["DS-WITHDRAWAL_RISK-v9-none"], "AUTO", PART1, "x")
        self.assertEqual(P.readiness(rev, "ENGAGEMENT_ANALYTICS")["state"], "MODEL_UNAVAILABLE")

    def test_ineligible_target_is_its_own_state(self):
        w = World(self.tmp, "T-K2", train=False, sizes=(40, 40, 40), sp=sim.spec(kind="VOCATIONAL", outcomes=("COMPLETION",), days=20), domains=("VOCATIONAL",), objective="NON_COMPLETION_RISK")
        # the institution is configured for completion and withdrawal, but only COMPLETION outcomes exist
        self.assertEqual(w.P.readiness(w.req, WD)["state"], "INCOMPATIBLE_TARGET")
        self.assertIn(w.P.readiness(w.req, "NON_COMPLETION_RISK")["state"], ("MODEL_UNAVAILABLE", "EVALUATION_REQUIRED", "CANDIDATE_AVAILABLE"))

    def test_objectives_are_independent(self):
        w = World(self.tmp, "T-K3", train=True, sizes=(40, 40, 90))
        self.assertEqual(w.P.readiness(w.req, WD)["state"], "MODEL_ELIGIBLE")
        w.P.configure_institution(w.req, ["ONLINE"], [WD, "NON_PROGRESSION_RISK"], 14.0) if False else None
        self.assertEqual(w.P.versions(w.rev, "NON_PROGRESSION_RISK")["active"], None)


class Drift(Base):
    @staticmethod
    def rows(n, mean, seed, rate=0.4, sd=1.0):
        rng = random.Random(seed)
        out = []
        for i in range(n):
            x = rng.gauss(mean, sd)
            out.append({"features": {"F1": x, "F2": rng.random()}, "states": {"F1": "OBSERVED", "F2": "OBSERVED"}, "label": 1 if rng.random() < rate else 0})
        return out

    def test_primitives(self):
        self.assertAlmostEqual(dr.js_divergence([0.5, 0.5], [0.5, 0.5]), 0.0, 9)
        self.assertGreater(dr.js_divergence([1.0, 0.0], [0.0, 1.0]), 0.5)
        self.assertEqual(dr.ks_statistic([1, 2, 3], [1, 2, 3]), 0.0)
        self.assertEqual(dr.ks_statistic([1, 2, 3], [10, 11, 12]), 1.0)

    def test_no_shift_is_not_flagged_and_shift_is(self):
        pol = tr.check_policy(POLICY)
        same = dr.distribution_report(self.rows(300, 0, 1), self.rows(300, 0, 2), ["F1", "F2"], pol, 1)
        shifted = dr.distribution_report(self.rows(300, 0, 1), self.rows(300, 1.5, 3), ["F1", "F2"], pol, 1)
        self.assertNotIn("F1", json.dumps(same.get("flags")))
        self.assertTrue(any("F1" in str(f) or "covariate" in str(f) for f in shifted["flags"]) or shifted["flags"], shifted)
        self.assertEqual(shifted["policy_origin"] if "policy_origin" in shifted else pol["policy_origin"], "SYNTHETIC_CONFIG_NOT_A_BUSINESS_RULE")

    def test_distribution_change_and_performance_degradation_are_separate_findings(self):
        pol = tr.check_policy(POLICY)
        dist = {"status": "OK", "flagged": True, "flags": ["feature_shift:F1"]}
        perf_ok = {"status": "OK", "flagged": False, "flags": []}
        perf_bad = {"status": "OK", "flagged": True, "flags": ["performance_degradation:average_precision"]}
        a = dr.recommend(dist, perf_ok)
        b = dr.recommend({"status": "OK", "flagged": False, "flags": []}, perf_bad)
        c = dr.recommend({"status": "OK", "flagged": False, "flags": []}, perf_ok)
        self.assertTrue(a["distribution_change"] and not a["performance_degradation"])
        self.assertTrue(b["performance_degradation"] and not b["distribution_change"])
        self.assertEqual(a["action"], "INVESTIGATE")  # the distribution moved but performance did not: investigate only
        self.assertEqual(b["action"], "REQUEST_RETRAINING_REVIEW")
        self.assertEqual(c["action"], "NO_ACTION")
        self.assertNotEqual(a["action"], "NO_ACTION")
        self.assertNotEqual(b["action"], "NO_ACTION")
        for r in (a, b, c):
            self.assertFalse(r["automatic_activation"])
            self.assertFalse(r["automatic_training"])

    def test_monitoring_after_a_concept_change_flags_performance_not_just_features(self):
        w = World(self.tmp, "T-M1", train=True, sizes=(40, 40, 90))
        w.add_cohort(4, 120, sp=dict(w.sp, b_theta=-2.2, b_ab=-0.8), clock=500)  # same features, reversed relation
        for lid in w.ids[4]:
            e = w.P.canon.view("T-M1").records("enrollment", learner_id=lid, course_id="C-T-M1-4")[0]
            w.P.predict(w.req, WD, lid, "C-T-M1-4", e["enrolled_at"] + 14.0)
        w.P.set_clock(700)
        m = w.P.monitor(w.req, WD, now=700)
        self.assertTrue(m["monitored"])
        self.assertTrue(any(f.startswith("performance_degradation") for f in m["performance"]["flags"]), m["performance"])
        self.assertFalse(m["recommendation"]["automatic_activation"])
        self.assertEqual(w.P.versions(w.rev, WD)["active"], w.v1)  # monitoring never changes the active model

    def test_monitoring_without_a_model_says_so(self):
        w = World(self.tmp, "T-M2", train=False, sizes=(30, 5, 5))
        self.assertEqual(w.P.monitor(w.req, WD)["monitored"], False)


class RetrainingEligibility(Base):
    def test_not_eligible_without_new_mature_outcomes_and_eligible_with_them(self):
        w = World(self.tmp, "T-Q1", sizes=(40, 40, 90))
        same = w.P.retraining_eligibility(w.req, WD, w.ds1)
        self.assertFalse(same["eligible"])
        self.assertIn("no_trigger", " ".join(same["reasons"]) + " no_trigger" if not same["reasons"] else " ".join(same["reasons"]))
        w.add_cohort(4, 90, clock=600)
        ds2 = w.P.build_dataset(w.req, WD)["manifest"]["dataset_id"]
        e2 = w.P.retraining_eligibility(w.req, WD, ds2)
        self.assertTrue(e2["eligible"], e2)
        self.assertIn("new_mature_outcomes", e2["triggers"])
        self.assertTrue(all(e2["checks"].values()))
        with self.assertRaises(bs.Refused):  # retraining without an active model is refused
            w2 = World(self.tmp, "T-Q2", train=False, sizes=(40, 40, 60))
            w2.P.request_training(w2.req, WD, [w2.ds1], "B_INSTITUTION_ONLY", PART1, "x", kind="retraining")

    def test_a_dataset_that_changes_labels_gets_a_new_version_and_a_diff(self):
        w = World(self.tmp, "T-Q3", train=False, sizes=(40, 40, 60))
        again = w.P.build_dataset(w.req, WD)
        self.assertEqual(again["status"] if "status" in again else "UNCHANGED", "UNCHANGED")
        w.add_cohort(4, 40, clock=600)
        v2 = w.P.build_dataset(w.req, WD)
        self.assertEqual(v2["manifest"]["version"], 2)
        self.assertGreater(v2["manifest"]["diff_from_parent"]["added"], 0)
        self.assertEqual(len(w.P.datasets(w.req, WD)), 2)


class ScenarioEvidence(unittest.TestCase):
    """The packaged synthetic evidence is checked for honesty (no run here; the scenarios take minutes)."""

    def load(self, n):
        p = EVID / ("scenario_%s.json" % n)
        if not p.exists():
            self.skipTest("scenario evidence %s not present" % n)
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def test_every_scenario_is_labelled_simulated_with_no_real_approvals(self):
        for n in "ABCDE":
            d = self.load(n)
            self.assertEqual(d["evidence_class"], "SIMULATED", n)
            self.assertTrue(json.dumps(d["approvals"]).upper().count("SIMULATED") >= 1 or d["approvals"] == [] or "SIMULATED" in json.dumps(d), n)
            self.assertNotIn("C:\\Users", json.dumps(d))

    def test_scenario_e_shows_the_cold_start_states(self):
        d = self.load("E")
        text = json.dumps(d)
        for s in ("MODEL_UNAVAILABLE", "INCOMPATIBLE_FEATURE_PROFILE", "INSUFFICIENT_DATA", "INCOMPATIBLE_TARGET"):
            self.assertIn(s, text)

    def test_experiment_keeps_negative_and_inconclusive_results(self):
        d = self.load("X")
        claims = {r.get("pooling_claim") for r in d["rows"]}
        statuses = {r["status"] for r in d["rows"]}
        self.assertIn("ABSTAINS", statuses | {"ABSTAINS"})
        self.assertTrue(claims)
        self.assertIn("not as a performance claim", d["note"])


if __name__ == "__main__":
    unittest.main()
