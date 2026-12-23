"""v1.10 QALE synthetic prototype: lifecycle, temporal retraining with independent evaluation, promotion/rejection/rollback/revocation, cold start, drift, strategy
experiments, tenant isolation (adversarial) and alignment of every response with the proposed OpenAPI contract. All data is synthetic; all approvals are SIMULATED."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
sys.path.insert(0, str(ROOT / "contracts" / "integration"))
import example_check as xc  # noqa: E402
import numeric_compare as nc  # noqa: E402
import qale  # noqa: E402
import sim  # noqa: E402

SPEC = json.loads((ROOT / "contracts" / "integration" / "ml-api.openapi.json").read_text(encoding="utf-8"))
ACT, SUB = sim.ACT, sim.SUB


def valid(test, name, value):
    test.assertEqual(xc.validate(value, {"$ref": "#/components/schemas/" + name}, SPEC), [], name)


def reopen(root):
    """A fresh Platform object over an existing synthetic root (same nonce), with a context per registered tenant."""
    p = qale.Platform(root, sim.POLICY, nonce=sim.NONCE)
    return p, sim.contexts(p)


class Lifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qdemo")
        cls.d = sim.demo(cls.tmp)
        cls.steps = {s["step"]: s["result"] for s in cls.d["steps"]}
        cls.p, cls.c = reopen(os.path.join(cls.tmp, "demo"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def tdir(self, t, *a):
        return Path(self.tmp, "demo", "tenants", t, *a)

    def reg(self, t):
        return json.loads(self.tdir(t, "registry.json").read_text(encoding="utf-8"))

    def test_the_demonstration_is_reproduced_exactly_by_the_committed_evidence(self):
        committed = json.loads((ROOT / "verification" / "l2" / "qale-demo" / "demo" / "demo.json").read_text(encoding="utf-8"))
        nc.assert_evidence_equal(self, json.loads(json.dumps(self.d, default=str)), committed)

    def test_everything_is_labelled_synthetic_and_every_approval_is_simulated(self):
        self.assertEqual((self.d["label"], self.d["mode"]), (sim.LABEL, qale.MODE))
        self.assertIn("SIMULATED", self.d["approvals"])
        self.assertIs(self.d["cross_tenant_learning"], False)
        for k, v in self.steps.items():
            if k.startswith("SIMULATED"):
                self.assertTrue(v["simulated"], k)
        for t in "ABC":
            for e in self.p.lifecycle_events(self.c[t], t)["events"]:
                self.assertIn(e["actor_role"], ("system", "institution_requester", "institution_reviewer", "platform_reviewer"))
        for v in self.reg("A")["versions"]:
            prov = json.loads(self.tdir("A", "models", v["version"] + ".json").read_text(encoding="utf-8"))["provenance"]
            self.assertIn("NOT_PRODUCTION", json.dumps(prov))

    def test_each_institution_has_its_own_model_bound_to_its_tenant(self):
        for t in "ABC":
            prov = json.loads(self.tdir(t, "models", "v1.json").read_text(encoding="utf-8"))["provenance"]
            self.assertEqual(prov["tenant"], t)
            self.assertTrue(self.p.verify_provenance(self.c[t], t, "v1")["verified"])  # manifests and artifact bind to the tenant
        self.assertFalse(self.p.verify_provenance(self.c["A"], "A", "v1")["eligible_for_use"])  # A's batch b1 was revoked later in the demo: verifiable but not eligible
        self.assertTrue(self.p.verify_provenance(self.c["B"], "B", "v1")["eligible_for_use"])

    def test_improved_candidate_is_proposed_worse_candidate_is_rejected_on_fresh_evaluation(self):
        self.assertEqual(self.steps["retraining request A"]["status"], "PENDING_REVIEW")
        rb = self.steps["retraining request B"]
        self.assertEqual((rb["status"], rb["candidate_version"]), ("REJECTED", "v2"))
        v2 = next(v for v in self.reg("B")["versions"] if v["version"] == "v2")
        self.assertEqual((v2["state"], v2["reject_reason"]), ("REJECTED", "WORSE_OR_NOT_IMPROVED"))
        self.assertEqual(self.reg("B")["active"], "v1")  # the worse candidate never became active
        self.assertLess(v2["metrics"]["average_precision"], v2["current_metrics"]["average_precision"])

    def test_candidate_and_current_model_are_compared_on_the_same_independent_cohort(self):
        for t in "AB":
            v2 = next(v for v in self.reg(t)["versions"] if v["version"] == "v2")
            self.assertEqual(v2["metrics"]["n"], v2["current_metrics"]["n"])
            self.assertEqual(v2["partition"], {"dev_cutoff": 390, "eval_from": 400, "eval_to": 490})
            dec = json.loads(self.tdir(t, "evaluations", [f for f in os.listdir(self.tdir(t, "evaluations")) if f.endswith(".json") and not f.endswith(".reservation.json")][-1]).read_text(encoding="utf-8"))
            self.assertTrue(dec["single_use"])
        v1 = self.reg("A")["versions"][0]
        self.assertEqual(v1["partition"], {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290})

    def test_a_candidate_is_never_activated_without_a_review_and_previous_versions_stay_recoverable(self):
        self.assertEqual(self.steps["SIMULATED approval A v2"]["state"], "ACTIVE")
        self.assertEqual(self.steps["SIMULATED rollback A"]["state"], "ROLLED_BACK")
        self.assertEqual(self.steps["availability A after rollback"], {"state": "ACTIVE", "model_version": "v1", "reason": None})
        ev = [e["type"] for e in self.p.lifecycle_events(self.c["A"], "A")["events"]]
        self.assertLess(ev.index("CANDIDATE_FROZEN"), ev.index("CANDIDATE_TRAINED"))
        self.assertLess(ev.index("CANDIDATE_TRAINED"), ev.index("EVALUATION_RECORDED"))
        self.assertLess(ev.index("EVALUATION_RECORDED"), ev.index("REVIEW_APPROVED"))

    def test_evaluation_reuse_is_refused_and_thin_fresh_data_defers_promotion(self):
        r = self.steps["retraining request A on the consumed evaluation window"]
        self.assertEqual((r["status"], r["candidate_version"]), ("REFUSED_EVALUATION_REUSE", None))
        d = self.steps["retraining request A, no fresh evaluation data yet"]
        self.assertEqual((d["status"], d["candidate_version"]), ("DEFERRED_INSUFFICIENT_EVALUATION_DATA", None))
        self.assertEqual(self.steps["availability A after deferral"]["model_version"], "v2")  # the current approved model stays
        self.assertEqual(len(self.reg("A")["versions"]), 2)

    def test_cold_start_is_model_unavailable_until_eligible(self):
        self.assertEqual(self.steps["availability C"]["state"], "ACTIVE")
        self.assertEqual(self.steps["predict C (cold start)"], {"available": False, "state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "no_approved_model", "predictions": []})
        self.assertEqual(self.steps["training request C initial"]["status"], "REFUSED_NOT_ELIGIBLE")
        self.assertIn("insufficient_mature_labels", self.steps["training request C initial"]["eligibility"]["reasons"])
        self.assertFalse(self.steps["readiness C"]["ready"])
        self.assertEqual(self.steps["readiness C"]["scope"], "BATCH")

    def test_revocation_identifies_models_by_lineage_and_blocks_serving_and_rollback(self):
        self.assertEqual(self.steps["SIMULATED revocation A b3"]["affected_models"], [{"model_version": "v2", "state": "REVOKED_DATA"}])
        self.assertEqual(self.steps["availability A after revoking b3 (v1 lineage unaffected)"]["model_version"], "v1")
        self.assertEqual(self.steps["training on a revoked dataset A"], {"refused": True, "reason": "dataset_revoked"})
        self.assertEqual(self.steps["availability A after revoking b1"], {"state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "model_revoked"})
        self.assertFalse(self.steps["predict A (revoked)"]["available"])
        self.assertTrue(self.steps["rollback onto a revoked model A"]["refused"])
        self.assertEqual(self.steps["SIMULATED revocation B b3 (corrupted batch)"]["affected_models"], [{"model_version": "v2", "state": "REJECTED"}])
        self.assertEqual(self.steps["availability B (v1 untouched)"]["model_version"], "v1")

    def test_retention_is_dry_run_first_and_leaves_verifiable_tombstones(self):
        self.assertEqual(self.steps["retention dry run A"]["would_purge"], self.steps["retention A"]["purged"])
        self.assertTrue(self.steps["provenance A v2 after purge (tombstones keep it verifiable)"]["verified"])
        ev = [e["type"] for e in self.p.lifecycle_events(self.c["A"], "A")["events"]]
        self.assertIn("RETENTION_PURGE", ev)
        self.assertIn("DATASET_REVOKED", ev)
        self.assertIn("MODEL_REVOKED", ev)

    def test_drift_is_flagged_on_aggregates_only(self):
        dr = self.steps["drift A"]
        self.assertEqual(dr["flagged_features"], [ACT])
        self.assertIn("DRIFT_FLAGGED", [e["type"] for e in self.p.lifecycle_events(self.c["A"], "A")["events"]])
        self.assertNotIn("A-L", json.dumps(dr))

    def test_event_logs_are_hash_chained_and_tamper_evident(self):
        self.assertEqual(self.steps["events chain valid"], {"A": True, "B": True, "C": True})
        path = self.tdir("A", "events.jsonl")
        raw = path.read_text(encoding="utf-8")
        try:
            lines = raw.splitlines()
            e = json.loads(lines[1])
            e["type"] = "REVIEW_APPROVED"
            lines[1] = qale.canon(e)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertFalse(self.p.verify_events(self.c["A"], "A"))
        finally:
            path.write_text(raw, encoding="utf-8")

    def test_all_api_responses_match_the_proposed_openapi_schemas(self):
        valid(self, "SourceMappingResult", self.p.register_source_mapping(self.c["A"], "A", sim.SCHEMAS["A"]))
        valid(self, "DatasetAccepted", self.steps["ingest A p1"])
        valid(self, "DatasetReadiness", self.steps["readiness A"])
        valid(self, "DatasetReadiness", self.steps["readiness C"])
        valid(self, "DatasetReadiness", self.steps["tenant readiness A"])
        valid(self, "ModelAvailability", self.steps["availability A"])
        valid(self, "ModelAvailability", self.steps["availability C"])
        for k in ("training request A initial", "training request C initial", "retraining request B", "retraining request A on the consumed evaluation window",
                  "retraining request A, no fresh evaluation data yet"):
            valid(self, "TrainingRequestStatus", self.steps[k])
        valid(self, "ReviewResult", self.steps["SIMULATED approval A v2"])
        valid(self, "ReviewResult", self.steps["SIMULATED rollback A"])
        valid(self, "PredictionResult", self.steps["predict A"])
        valid(self, "PredictionResult", self.steps["predict C (cold start)"])
        valid(self, "LifecycleEvents", self.steps["lifecycle A"])
        valid(self, "RevocationResult", self.steps["SIMULATED revocation A b3"])
        valid(self, "RetentionResult", self.steps["retention dry run A"])
        valid(self, "RetentionResult", self.steps["retention A"])
        valid(self, "ProvenanceVerification", self.steps["provenance A v2 after purge (tombstones keep it verifiable)"])
        valid(self, "ModelVersion", self.p.model_version(self.c["A"], "A", "v1"))
        valid(self, "ModelVersion", self.p.model_version(self.c["B"], "B", "v2"))
        valid(self, "TrainingRequestStatus", self.p.training_status(self.c["A"], "A", "tr-001"))
        valid(self, "LifecycleEvents", self.p.lifecycle_events(self.c["A"], "A"))


class Experiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qexp")
        cls.e = sim.experiment(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_strategy_experiment_is_reproduced_exactly_by_the_committed_evidence(self):
        committed = json.loads((ROOT / "verification" / "l2" / "qale-demo" / "experiment" / "experiment.json").read_text(encoding="utf-8"))
        nc.assert_evidence_equal(self, json.loads(json.dumps(self.e, default=str)), committed)

    def test_four_strategies_are_compared_per_institution_with_intervals_and_no_improvement_claim(self):
        for t in "AB":
            s = self.e["tenants"][t]["strategies"]
            self.assertEqual(set(s), {"A_shared_baseline_transfer", "B_institution_only", "C_surrogate_plus_institution", "D_recalibrated_baseline", "prevalence_baseline_ap"})
            for k, v in s.items():
                if k != "prevalence_baseline_ap":
                    self.assertEqual(len(v["ap_interval"]), 2)
        self.assertEqual(self.e["label"], sim.LABEL)
        self.assertIn("No claim", self.e["note"])

    def test_institution_c_gets_no_strategy_run_because_no_model_is_available(self):
        c = self.e["tenants"]["C"]
        self.assertEqual(c["availability"]["state"], "MODEL_UNAVAILABLE")
        self.assertTrue(c["strategies"].startswith("NOT_RUN_MODEL_UNAVAILABLE"))

    def test_evaluation_cohorts_are_later_independent_and_disjoint_from_development(self):
        p, c = reopen(os.path.join(self.tmp, "experiment"))
        sets = {}
        for t in "AB":
            d = p._scope(c[t], t)
            rows, _ = p._usable_rows(d, t, ["b1", "b2"])
            tr, evl, _ = p._plan(rows, self.e["partition"])
            self.assertFalse({r["learner_key"] for r in tr} & {r["learner_key"] for r in evl})
            self.assertLess(max(r["label_observed_tick"] for r in tr), min(r["features_as_of"] for r in evl))
            self.assertTrue(all(r["tenant_id"] == t for r in tr + evl))
            sets[t] = {r["record_id"] for r in evl}
        self.assertFalse(sets["A"] & sets["B"])

    def test_recalibration_does_not_change_the_ranking_of_the_baseline(self):
        for t in "AB":
            s = self.e["tenants"][t]["strategies"]
            self.assertAlmostEqual(s["A_shared_baseline_transfer"]["roc_auc"], s["D_recalibrated_baseline"]["roc_auc"], places=9)

    def test_no_strategy_is_reported_as_an_improvement_unless_it_is_outside_the_baseline_interval(self):
        for t in "AB":
            s = self.e["tenants"][t]["strategies"]
            base = s["A_shared_baseline_transfer"]["ap_interval"]
            inside = [k for k in ("B_institution_only", "C_surrogate_plus_institution", "D_recalibrated_baseline") if base[0] <= s[k]["average_precision"] <= base[1]]
            self.assertEqual(len(inside), 3, "synthetic strategies are not distinguishable here; the report must not claim otherwise: " + t)


class Eligibility(unittest.TestCase):
    P1 = {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290}

    def test_retraining_needs_new_mature_labels_and_blocks_while_a_candidate_awaits_review(self):
        tmp = tempfile.mkdtemp(prefix="qel")
        self.addCleanup(shutil.rmtree, tmp, True)
        p, c = sim.platform(os.path.join(tmp, "p"), sim.POLICY, ("A",))
        ca = c["A"]
        p.register_source_mapping(ca, "A", sim.SCHEMAS["A"])
        sim.source_batch(p, c, "A", "b1", sim.gen("A", 300, 1, 3, sim.INSTITUTIONS["A"]))
        sim.source_batch(p, c, "A", "b2", sim.gen("A", 300, 2, 3, sim.INSTITUTIONS["A"]))
        self.assertEqual(p.eligibility(ca, "A", "retraining", ["b1", "b2"], self.P1)["reasons"][0], "no_active_model_to_retrain")
        r = p.request_training(ca, "A", ["b1", "b2"], "initial", "t", self.P1)
        self.assertEqual(r["status"], "PENDING_REVIEW")
        again = p.request_training(ca, "A", ["b1", "b2"], "initial", "t", self.P1)
        self.assertIn("candidate_awaiting_review", again["eligibility"]["reasons"])
        p.review(ca, "A", "v1", "APPROVE", "")
        sim.source_batch(p, c, "A", "b3", sim.gen("A", 40, 3, 3, sim.INSTITUTIONS["A"]))
        few = p.request_training(ca, "A", ["b1", "b3"], "retraining", "t", {"dev_cutoff": 390, "eval_from": 400, "eval_to": 490})
        self.assertEqual(few["status"], "REFUSED_NOT_ELIGIBLE")
        self.assertIn("insufficient_new_mature_labels", few["eligibility"]["reasons"])

    def test_the_synthetic_pipeline_is_reproducible_bit_for_bit(self):
        hashes = []
        for i in (1, 2):
            tmp = tempfile.mkdtemp(prefix="qrep")
            self.addCleanup(shutil.rmtree, tmp, True)
            p, c = sim.platform(os.path.join(tmp, "p"), sim.POLICY, ("A",))
            p.register_source_mapping(c["A"], "A", sim.SCHEMAS["A"])
            sim.source_batch(p, c, "A", "b1", sim.gen("A", 300, 1, 3, sim.INSTITUTIONS["A"]))
            sim.source_batch(p, c, "A", "b2", sim.gen("A", 300, 2, 3, sim.INSTITUTIONS["A"]))
            p.request_training(c["A"], "A", ["b1", "b2"], "initial", "t", self.P1)
            v = p._registry(p._scope(c["A"], "A"), "A")["versions"][0]
            hashes.append((v["artifact_sha256"], v["train_manifest_sha256"], v["eval_manifest_sha256"], v["training_config_sha256"]))
        self.assertEqual(hashes[0], hashes[1])


if __name__ == "__main__":
    unittest.main()
