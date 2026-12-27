"""Exact tagged-unit calculation and retained historical engine replay."""
import copy
import unittest
from fractions import Fraction

from qisha.modules.m06.engine import compute
from qisha.modules.m06.provenance import CalculationRun, reproduce
from tests.test_s1_bl_027_provenance import snapshot


class EngineVersionReplayTests(unittest.TestCase):
    def tagged(self):
        source = snapshot()
        source["eligible"] = ["p1"]
        source["observations"] = [
            {"member": "p1", "occasion": "pre", "score": "12", "status": "accepted", "value_kind": "raw"},
            {"member": "p1", "occasion": "post", "score": "80", "status": "accepted", "value_kind": "normalized"},
        ]
        return source

    def test_old_run_reproduces_with_original_handler_new_run_uses_current(self):
        source = self.tagged()
        original = CalculationRun.create(snapshot={**copy.deepcopy(source), "engine_version": "S1-BL-026/1"})
        stored = CalculationRun.from_storage(original.id, **original.storage_payload())
        self.assertEqual(original.result["K"], 1)
        self.assertTrue(reproduce(stored)["match"])
        self.assertEqual(reproduce(stored)["result"]["K"], 1)
        corrected = CalculationRun.create(snapshot=source)
        self.assertEqual((corrected.result["K"], corrected.result["V"], corrected.result["A"]), (0, 1, 1))
        self.assertIsNone(corrected.result["improvement_pp"])
        self.assertEqual(corrected.result["exclusions"]["EX-PRE-INCOMPATIBLE"], 1)
        self.assertNotEqual(original.input_manifest_sha256, corrected.input_manifest_sha256)
        self.assertTrue(reproduce(corrected)["match"])

    def test_explicit_normalized_value_is_not_normalized_twice(self):
        result = compute(eligible=["p1"], bounds=("20", "120"), target="80", universal_applicability=True,
                         observations=[{"member": "p1", "occasion": "post", "score": "80",
                                        "status": "accepted", "value_kind": "normalized"}])
        self.assertEqual(result["mean_post_pct"], Fraction(80))
        self.assertEqual(result["A"], 1)

    def test_raw_post_cannot_acquire_normalized_target_and_unknown_kind_rejects(self):
        source = self.tagged()
        source["observations"][1]["value_kind"] = "raw"
        result = compute(**{key: source[key] for key in ("eligible", "observations", "bounds", "target", "universal_applicability")})
        self.assertEqual((result["K"], result["V"], result["A"]), (0, 0, 0))
        self.assertIsNone(result["attainment_pct"])
        source["observations"][1]["value_kind"] = "unknown"
        with self.assertRaisesRegex(ValueError, "invalid_value_kind"):
            CalculationRun.create(snapshot=source)

    def test_incompatible_attempt_does_not_remove_a_valid_comparable_pair(self):
        from datetime import datetime, timezone
        source = self.tagged()
        source["observations"].insert(1, {
            "member": "p1", "occasion": "pre", "score": "70", "status": "accepted",
            "value_kind": "normalized", "assessed_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        })
        source["observations"][0]["assessed_at"] = datetime(2026, 1, 2, tzinfo=timezone.utc)
        source["observations"][-1]["assessed_at"] = datetime(2026, 1, 3, tzinfo=timezone.utc)
        source["observations"][-1]["score"] = "90"
        result = CalculationRun.create(snapshot=source).result
        self.assertEqual((result["K"], result["V"], result["A"]), (1, 1, 1))
        self.assertEqual(result["improvement_pp"], Fraction(20))
        self.assertEqual(result["exclusions"]["EX-PRE-INCOMPATIBLE"], 1)
        self.assertNotIn("EX-MISSING-PRE", result["exclusions"])
