"""v1.13 QALE regression tests, items 1-8 of the remediation list. SYNTHETIC tenants only; every approval is SIMULATED.
Scenario base = test_qale_hardening.Scenario (tenant A: v1 retired, v2 active; tenant B: v1 active)."""
import copy
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
import qale  # noqa: E402
import sim  # noqa: E402
import strategy as strat  # noqa: E402
import test_qale_hardening as th  # noqa: E402
import test_qale_v112 as tv  # noqa: E402  (module only: its test classes are not re-exported here)


def tearDownModule():
    tv.tearDownModule()


class Active(th.Scenario):
    def version(self, v):
        return next(x for x in self.reg("A")["versions"] if x["version"] == v)

    def eligible(self, v):
        return self.p.verify_provenance(self.c["A"], "A", v)["eligible_for_use"]


class Item1OutcomeRevocation(Active):
    def test_revoking_an_outcome_a_model_was_trained_on_withdraws_serving_and_eligibility(self):
        self.assertTrue(self.eligible("v2"))
        man = json.loads(self.td("A", "manifests", self.version("v2")["train_manifest_sha256"] + ".json").read_text(encoding="utf-8"))
        rid = man["members"][0][0]
        used = {r: ver for r, ver, _s in man.get("outcomes", [])}
        rev = {"tenant_id": "A", "record_id": rid, "version": used.get(rid, 0) + 1, "status": "REVOKED", "label": None, "label_source": None,
               "label_observed_tick": None, "label_mature": None}
        self.assertEqual(self.p.ingest_outcomes(self.c["A"], "A", "rev1", [rev])["accepted"], 1)
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "MODEL_UNAVAILABLE")
        self.assertFalse(self.eligible("v2"))


class Item2LogicalSnapshot(Active):
    def test_the_same_learner_period_snapshot_under_another_record_id_is_not_stored_twice(self):
        recs = sim.stamp(self.p, self.c, "A", sim.gen("A", 20, 3, 9, sim.INSTITUTIONS["A"]))
        self.p.ingest(self.c["A"], "A", "n1", recs)
        d = self.p._scope(self.c["A"], "A")
        before = len(self.p._records(d, "A"))
        again = [dict(copy.deepcopy(r), record_id=r["record_id"] + "-other") for r in recs]
        self.p.ingest(self.c["A"], "A", "n2", again)
        self.assertEqual(len(self.p._records(d, "A")), before)


class Item3FrozenPolicy(Active):
    def test_neither_the_effective_policy_nor_the_callers_copy_can_change_it(self):
        mine = copy.deepcopy(sim.POLICY)
        p = qale.Platform(self.root, mine, nonce=sim.NONCE)
        mine["min_positives"] = 0
        mine["grid"].clear()
        self.assertEqual(qale.sha(p.policy), p.policy_sha256)
        with self.assertRaises(Exception):
            p.policy["min_positives"] = 0
        with self.assertRaises(Exception):
            p.policy["grid"].clear()


class Item4DecisionReverified(Active):
    def alter(self, v):
        f = self.td("A", "evaluations", self.version(v)["cohort_sha256"] + ".json")
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["verdict"] = "ALTERED"
        f.write_text(json.dumps(doc), encoding="utf-8")

    def test_an_altered_decision_stops_serving_the_active_model(self):
        self.alter("v2")
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "MODEL_UNAVAILABLE")
        self.assertFalse(self.eligible("v2"))

    def test_an_altered_decision_stops_a_rollback_to_that_version(self):
        self.alter("v1")
        with self.assertRaises(qale.Refused) as cm:
            self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertIn("evaluation_decision_unverified", str(cm.exception))


class Item6Eligibility(tv.Pending):
    def eligible(self):
        return self.p.verify_provenance(self.c["A"], "A", "v1")

    def test_a_pending_candidate_is_verified_but_not_eligible_until_it_is_approved(self):
        r = self.eligible()
        self.assertEqual((r["verified"], r["eligible_for_use"]), (True, False))
        self.p.review(self.c["A"], "A", "v1", "APPROVE", "simulated")
        self.assertTrue(self.eligible()["eligible_for_use"])

    def test_a_rejected_candidate_is_never_eligible(self):
        self.p.review(self.c["A"], "A", "v1", "REJECT", "simulated")
        self.assertFalse(self.eligible()["eligible_for_use"])


class PublicStrategy(unittest.TestCase):
    """Items 5 and 7: a candidate fitted through the strategy interface."""

    setUpClass = classmethod(tv.Strategies.setUpClass.__func__)
    tearDownClass = classmethod(tv.Strategies.tearDownClass.__func__)

    def setUp(self):
        self.copy = os.path.join(self.tmp, "copy-" + self.id().rsplit(".", 1)[-1])
        shutil.copytree(self.root, self.copy)
        self.q = qale.Platform(self.copy, sim.POLICY, nonce=sim.NONCE)
        self.k = sim.contexts(self.q)
        self.reg_path = Path(self.copy, "tenants", "S", "registry.json")
        self.assertEqual(json.loads(self.reg_path.read_text(encoding="utf-8"))["versions"][0]["state"], "PENDING_REVIEW")

    def approve(self):
        return self.q.review(self.k["S"], "S", "v1", "APPROVE", "simulated")

    def test_a_missing_public_baseline_refuses_approval(self):
        os.unlink(os.path.join(self.copy, "public", "pub-synth.json"))
        with self.assertRaises(qale.Refused) as cm:
            self.approve()
        self.assertIn("public_baseline_unverifiable", str(cm.exception))

    def test_a_public_baseline_lost_after_approval_stops_serving(self):
        self.approve()
        os.unlink(os.path.join(self.copy, "public", "pub-synth.json"))
        self.assertEqual(self.q.model_availability(self.k["S"], "S")["state"], "MODEL_UNAVAILABLE")
        self.assertFalse(self.q.verify_provenance(self.k["S"], "S", "v1")["eligible_for_use"])

    def test_altered_comparison_evidence_refuses_approval(self):
        reg = json.loads(self.reg_path.read_text(encoding="utf-8"))
        reg["versions"][0]["pooling_assessment"]["claim"] = "ALTERED"
        self.reg_path.write_text(qale.canon(reg) + chr(10), encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            self.approve()
        self.assertIn("strategy_evidence", str(cm.exception))

    def test_item8_a_feature_unknown_in_the_public_rows_blocks_transfer(self):
        feats = sorted(self.rows[0]["features"])
        rows = [dict(r, features=dict(r["features"], **{feats[0]: None})) for r in self.rows]
        out = strat.compatibility(self.desc, rows, sim.POLICY, feats)
        self.assertFalse(out["compatible"])
        self.assertIn("feature_unavailable_in_public_baseline:" + feats[0], out["reasons"])


if __name__ == "__main__":
    unittest.main()
