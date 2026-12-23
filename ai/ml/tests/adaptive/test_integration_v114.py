"""v1.14 integration contract fixes: embedded tenant identity, lifecycle event enum, active-model comparison, replayable request bodies."""
import hashlib
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
sys.path.insert(0, str(ROOT / "contracts" / "integration"))
import example_check as xc  # noqa: E402
import make_examples as mk  # noqa: E402
import qale  # noqa: E402
import sim  # noqa: E402

SPEC = json.loads((ROOT / "contracts" / "integration" / "ml-api.openapi.json").read_text(encoding="utf-8"))


class EmbeddedTenant(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="q114")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.plat, self.ctx = sim.platform(self.tmp, sim.POLICY, ("A", "B"))

    def test_a_prediction_record_naming_another_tenant_is_denied(self):
        feats = {sim.ACT: 1, sim.SUB: 0}
        with self.assertRaises(qale.Denied):
            self.plat.predict(self.ctx["A"], "A", [{"tenant_id": "B", "features": feats}])
        self.assertTrue(self.plat.predict(self.ctx["A"], "A", [{"tenant_id": "A", "features": feats}])["state"])

    def test_a_source_row_naming_another_tenant_denies_the_whole_batch(self):
        a = self.ctx["A"]
        self.plat.register_source_mapping(a, "A", sim.SCHEMAS["A"])
        rows = sim.to_source("A", sim.gen("A", 5, 1, 5, sim.INSTITUTIONS["A"]))
        rows[3] = dict(rows[3], tenant_id="B")
        with self.assertRaises(qale.Denied):
            self.plat.ingest_source(a, "A", "b1", "inst-a-sis", 1, rows)


class LifecycleEnum(unittest.TestCase):
    def test_every_event_type_the_prototype_can_write_is_in_the_contract(self):
        code = (ROOT / "pipeline" / "l2" / "adaptive" / "qale.py").read_text(encoding="utf-8")
        emitted = set(re.findall(r'self\._event\([^\n"]*?"([A-Z][A-Z_]+)"', code))
        allowed = set(SPEC["components"]["schemas"]["LifecycleEvents"]["properties"]["events"]["items"]["properties"]["type"]["enum"])
        self.assertGreater(len(emitted), 10)
        self.assertEqual(emitted - allowed, set())


class ComparisonAndReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="q114")
        cls.bodies = {}
        cls.walk = mk.build(cls.tmp, full=cls.bodies)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_every_request_body_can_be_replayed_in_full(self):
        sent = [c for c in self.walk["calls"] if "request" in c]
        self.assertEqual(set(self.bodies), {c["name"] for c in sent})
        for c in sent:
            full = json.dumps(self.bodies[c["name"]], sort_keys=True)
            self.assertEqual(hashlib.sha256(full.encode("utf-8")).hexdigest(), c["request_sha256"], c["name"])

    def test_a_retrained_candidate_reports_its_interval_against_the_active_model(self):
        plat, ctx = sim.platform(tempfile.mkdtemp(dir=self.tmp), sim.POLICY, ("A", "B"))
        a = ctx["A"]
        plat.register_source_mapping(a, "A", sim.SCHEMAS["A"])
        for b, period, n, dist in (("b1", 1, 450, sim.INSTITUTIONS["A"]), ("b2", 2, 450, sim.INSTITUTIONS["A"]), ("b3", 3, 600, sim.A_SHIFTED), ("b4", 4, 600, sim.A_SHIFTED)):
            plat.ingest_source(a, "A", b, "inst-a-sis", 1, sim.to_source("A", sim.gen("A", n, period, 5, dist)))
        plat.request_training(a, "A", ["b1", "b2"], "initial", "first", mk.P1)
        self.assertNotIn("comparison_to_active", plat.model_version(a, "A", "v1"))
        plat.review(a, "A", "v1", "APPROVE", "SIMULATED review")
        plat.request_training(a, "A", ["b3", "b4"], "retraining", "new labels", mk.P2)
        got = plat.model_version(a, "A", "v2")
        self.assertEqual(got["comparison_to_active"]["compared_version"], "v1")
        low, high = got["comparison_to_active"]["interval"]
        self.assertLessEqual(low, high)
        self.assertEqual(xc.validate(got, {"$ref": "#/components/schemas/ModelVersion"}, SPEC), [])


if __name__ == "__main__":
    unittest.main()
