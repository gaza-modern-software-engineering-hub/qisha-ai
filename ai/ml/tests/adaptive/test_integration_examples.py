"""v1.10 Full-Stack integration examples: every request/response pair in contracts/integration/examples/walkthrough.json is regenerated from the synthetic prototype,
must equal the committed file (deterministic) and must validate against the PROPOSED OpenAPI schema of its operation. Nothing is deployed."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "contracts" / "integration"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
import numeric_compare as nc  # noqa: E402
import example_check as xc  # noqa: E402
import make_examples as mk  # noqa: E402

SPEC = json.loads((ROOT / "contracts" / "integration" / "ml-api.openapi.json").read_text(encoding="utf-8"))
COMMITTED = json.loads((ROOT / "contracts" / "integration" / "examples" / "walkthrough.json").read_text(encoding="utf-8"))
SURFACES = ("submit institutional data", "batch validation", "tenant-level readiness", "model availability", "initial training request", "retraining request", "model version lookup",
            "candidate review", "rollback", "dataset revocation", "retention dry run", "lifecycle events", "tenant mismatch", "consumed evaluation window", "deferred")


class Walkthrough(unittest.TestCase):
    def test_the_committed_examples_are_reproduced_exactly_by_the_prototype(self):
        tmp = tempfile.mkdtemp(prefix="qex")
        self.addCleanup(shutil.rmtree, tmp, True)
        nc.assert_evidence_equal(self, json.loads(json.dumps(mk.build(tmp), sort_keys=True)), COMMITTED)

    def test_every_call_matches_an_operation_of_the_contract_and_validates(self):
        for c in COMMITTED["calls"]:
            op = SPEC["paths"][c["path"]][c["method"].lower()]
            self.assertEqual(xc.validate(c["response"], {"$ref": "#/components/schemas/" + c["response_schema"]}, SPEC), [], c["name"])
            if "request" in c:
                req = op["requestBody"]["content"]["application/json"]["schema"]
                self.assertEqual(xc.validate(c["request"], req, SPEC), [], c["name"])
            else:
                self.assertNotIn("requestBody", op, c["name"])
            self.assertIn(str(c["response_status"]), op["responses"], c["name"])
            for p in c["path_params"]:
                self.assertIn("{%s}" % p, c["path"], c["name"])
            if c["response_status"] < 400:
                code = [k for k in op["responses"] if k.startswith("2")][0]
                self.assertEqual(code, str(c["response_status"]), c["name"])

    def test_all_requested_integration_surfaces_are_demonstrated(self):
        names = " | ".join(c["name"] for c in COMMITTED["calls"])
        for s in SURFACES:
            self.assertIn(s, names)

    def test_examples_are_synthetic_simulated_and_free_of_secrets_or_real_identifiers(self):
        text = json.dumps(COMMITTED)
        self.assertEqual(COMMITTED["label"], "SYNTHETIC_DEMONSTRATION_NOT_A_RESEARCH_RESULT")
        for banned in ("password", "secret", "Bearer ", "C:" + chr(92) + "Users", "C:" + "/Users", "@gmail", "token"):
            self.assertNotIn(banned, text)
        for c in COMMITTED["calls"]:
            if "review" in c["path"] or "revocation" in c["path"] or "retention" in c["path"]:
                if c["response_status"] == 200:
                    self.assertTrue(c["response"]["simulated"], c["name"])
        self.assertTrue(all(len(c.get("request", {}).get("rows", [])) <= 2 for c in COMMITTED["calls"]))


if __name__ == "__main__":
    unittest.main()
