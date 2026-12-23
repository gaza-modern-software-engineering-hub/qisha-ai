import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "contracts" / "integration"))
import example_check as xc  # noqa: E402

SPEC = json.loads((ROOT / "contracts" / "integration" / "ml-api.openapi.json").read_text(encoding="utf-8"))
REQUIRED_SURFACES = ("datasets", "readiness", "model", "training-requests", "models/{model_version}", "review", "predictions", "lifecycle-events")


class Contract(unittest.TestCase):
    def test_every_path_is_tenant_scoped_authenticated_and_tenant_mismatch_is_denied(self):
        for path, ops in SPEC["paths"].items():
            self.assertTrue(path.startswith("/tenants/{tenant_id}/"), path)
            for op in ops.values():
                self.assertEqual(op["security"], [{"bearerAuth": []}])
                self.assertIn("403", op["responses"])
                self.assertIn("tenant_id", [p["name"] for p in op["parameters"]])
                names = [p["name"] for p in op["parameters"]]
                self.assertEqual(sorted(n for n in names if "{%s}" % n in path), sorted(n for n in names), path)  # every declared parameter is in the path

    def test_all_requested_integration_surfaces_exist(self):
        paths = " ".join(SPEC["paths"])
        for s in REQUIRED_SURFACES:
            self.assertIn(s, paths)

    def test_every_request_and_response_example_validates_against_its_schema(self):
        n = 0
        for p, m, kind, ex, schema in xc.examples(SPEC):
            self.assertEqual(xc.validate(ex, schema, SPEC), [], "%s %s %s" % (m, p, kind))
            n += 1
        self.assertGreaterEqual(n, 25)

    def test_the_validator_rejects_bad_examples(self):
        sch = {"$ref": "#/components/schemas/ModelAvailability"}
        for bad in ({"state": "ACTIVE"}, {"state": "NOPE", "model_version": None, "reason": None}, {"state": "ACTIVE", "model_version": "3", "reason": None},
                    {"state": "ACTIVE", "model_version": None, "reason": None, "extra": 1}):
            self.assertTrue(xc.validate(bad, sch, SPEC), bad)

    def test_cold_start_state_is_explicit_and_no_cross_tenant_surface_exists(self):
        self.assertIn("MODEL_UNAVAILABLE", SPEC["components"]["schemas"]["LifecycleState"]["enum"])
        text = json.dumps(SPEC).lower()
        self.assertNotIn("cross-tenant-learning", text)
        self.assertEqual([p for p in SPEC["paths"] if "pooled" in p or "all-tenants" in p], [])

    def test_the_committed_json_matches_the_generator(self):
        sys.path.insert(0, str(ROOT / "contracts" / "integration"))
        import generate_openapi as g
        self.assertEqual(json.loads(json.dumps(g.spec)), SPEC)


if __name__ == "__main__":
    unittest.main()
