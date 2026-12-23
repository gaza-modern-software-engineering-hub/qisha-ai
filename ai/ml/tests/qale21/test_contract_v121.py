"""v1.21: the Full-Stack contract is consistent with the prototype and its recorded examples replay (proposed contract; nothing is deployed)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from q21_testkit import Base, ROOT, pl  # noqa: E402
import q21_contract as qc  # noqa: E402

CONTRACT = ROOT / "contracts" / "integration"


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def shape(x):
    if isinstance(x, dict):
        return {k: shape(v) for k, v in sorted(x.items())}
    if isinstance(x, list):
        return [shape(x[0])] if x and not isinstance(x[0], str) else "list"
    return type(x).__name__ if not isinstance(x, str) or len(x) > 40 else x


class Contract(Base):
    def test_every_operation_maps_to_a_platform_method_and_no_body_carries_identity(self):
        for name, method, suffix, role, fn, fields, resp in qc.OPERATIONS:
            self.assertTrue(hasattr(pl.Platform, fn), name)
            for f in fields:
                self.assertNotIn(f.split("=")[0].rstrip("?"), ("tenant_id", "tenant", "principal", "roles", "role"), name)
        for op in qc.NOT_EXPOSED:
            self.assertTrue(hasattr(pl.Platform, op), op)
            self.assertFalse(any(o[4] == op for o in qc.OPERATIONS), op)

    def test_the_committed_openapi_is_the_generated_one_and_is_additive(self):
        self.assertEqual(load(CONTRACT / "qale21-api.openapi.json"), qc.openapi())
        old = load(CONTRACT / "ml-api.openapi.json")
        self.assertEqual(old["info"]["version"], "1.14.0-PROPOSED")  # the earlier contract is untouched
        self.assertFalse([p for p in old["paths"] if "/v121/" in p])
        new = load(CONTRACT / "qale21-api.openapi.json")
        self.assertIn("PROPOSED", new["info"]["version"])
        for name in ("requestTraining", "reviewModel", "getMonitoring", "predict", "revokeData", "getRetrainingEligibility", "compareCandidate"):
            self.assertTrue(any(op.get("operationId") == name for p in new["paths"].values() for op in p.values()), name)

    def test_the_recorded_walkthrough_replays(self):
        rec = load(CONTRACT / "examples" / "qale21_walkthrough.json")
        self.assertEqual(rec["evidence_class"], "SIMULATED")
        with tempfile.TemporaryDirectory() as d:
            now = qc.walkthrough(d)
        self.assertEqual(len(now), len(rec["steps"]))
        for a, b in zip(rec["steps"], now):
            self.assertEqual((a["operation"], a["status"], a["method"], a["path"], a["as_role"]), (b["operation"], b["status"], b["method"], b["path"], b["as_role"]))
            self.assertEqual(shape(a["response"]), shape(json.loads(json.dumps(b["response"], default=str))), a["operation"])
        ops = {s["operation"] for s in rec["steps"]}
        self.assertTrue({"requestTraining", "reviewModel", "predict", "revokeData", "getMonitoring"} <= ops)
        self.assertNotIn("C:\\Users", json.dumps(rec))
        # denials are part of the recorded behaviour
        self.assertIn(403, {s["status"] for s in rec["steps"]})
        pre = [s for s in rec["steps"] if s["operation"] == "predict"]
        self.assertIsNotNone(pre[0]["response"]["prediction"]["score"])
        self.assertIsNone(pre[-1]["response"]["prediction"]["score"])  # after the revocation there is no score


if __name__ == "__main__":
    unittest.main()
