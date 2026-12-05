"""F05-01: Modular monolith structure tests."""

import json
import unittest
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
MODULES_ROOT = REPOSITORY_ROOT / "backend" / "qisha" / "modules"

EXPECTED_MODULES = {
    f"m{number:02d}"
    for number in range(16)
}


class ModuleStructureTests(unittest.TestCase):

    def test_all_sixteen_modules_exist(self):
        actual = (
            {path.name for path in MODULES_ROOT.iterdir()
             if path.is_dir() and path.name != "__pycache__"}
            if MODULES_ROOT.is_dir()
            else set()
        )

        self.assertEqual(
            actual,
            EXPECTED_MODULES,
            "F05-01 requires exactly M00 through M15.",
        )

    def test_modules_are_python_packages(self):
        for module in sorted(EXPECTED_MODULES):
            with self.subTest(module=module):
                package_file = MODULES_ROOT / module / "__init__.py"
                self.assertTrue(
                    package_file.is_file(),
                    f"{module} must be a Python package.",
                )


class RuntimeBoundaryTests(unittest.TestCase):
    def test_runtime_contract_matches_module_map(self):
        architecture = MODULES_ROOT.parent / "architecture"
        runtime = json.loads((architecture / "runtime_boundaries.json").read_text(encoding="utf-8"))
        modules = json.loads((architecture / "module_map.json").read_text(encoding="utf-8"))["modules"]
        server = runtime["application_server"]
        worker = runtime["background_worker"]
        job = runtime["job_contract"]
        self.assertEqual(runtime["status"], "DESIGN_ONLY")
        self.assertCountEqual(server["modules"], modules)
        self.assertEqual((server["authorization_owner"], server["audit_owner"]), ("m02", "m12"))
        self.assertFalse(worker["inbound_network_listener"])
        self.assertEqual(server["implementation_status"], "NOT_IMPLEMENTED")
        self.assertEqual(worker["implementation_status"], "NOT_IMPLEMENTED")
        self.assertEqual(job["implementation_status"], "CONTRACT_ONLY")
        owner = modules[job["owner"]]
        self.assertIn(job["logical_record"], owner["owned_logical_records"])
        self.assertIn(job["published_capability"], owner["published_capabilities"])
        self.assertEqual(job["idempotency_scope"], ["tenant_id", "type", "idempotency_key"])
        self.assertTrue({"type", "lease_epoch"} <= set(job["processing_fields"]))

    def test_worker_contract_requires_current_fenced_authority_at_effects_and_completion(self):
        architecture = MODULES_ROOT.parent / "architecture"
        runtime = json.loads((architecture / "runtime_boundaries.json").read_text(encoding="utf-8"))
        lease = runtime["job_contract"]["lease_contract"]
        self.assertCountEqual(lease["binding_fields"], [
            "lease_owner", "tenant_id", "job_id", "lease_epoch", "lease_expires_at",
        ])
        self.assertEqual(lease["context_source"], "VERIFIED_DISPATCHER_LEASE")
        self.assertEqual(lease["epoch_rule"], "MONOTONIC_PER_CLAIM")
        self.assertCountEqual(lease["validate_before"], ["effects", "completion"])
        self.assertCountEqual(lease["current_authority_sources"],
                              ["job", "actor", "approval", "policy", "source_state"])
        self.assertTrue(lease["commit_atomically_fenced"])
        self.assertFalse(lease["stale_worker_can_commit"])
        self.assertTrue(lease["sanitized_denial_required"])


if __name__ == "__main__":
    unittest.main()
