"""Regressions for measurement provenance and stale propagation."""
import hashlib
import unittest
from datetime import datetime, timezone
from fractions import Fraction
from uuid import UUID

from qisha.modules.m06 import provenance
from qisha.modules.m06.provenance import (
    CalculationRun, manifest_digest, mark_stale, project_current,
    reconcile, register_dependent, reproduce,
)


def snapshot(score="90"):
    scope = {field: str(UUID(int=n))
             for n, field in enumerate(("tenant_id", "program_id", "cohort_id",
                                        "group_id", "roster_version_id"), 1)}
    definitions = {kind: {"id": str(UUID(int=n)), "sha256": "a" * 64}
                   for n, kind in enumerate(
                       ("skills", "skill-maps", "instruments", "targets", "attempt-policies"), 10)}
    instrument = definitions["instruments"]
    return {
        "eligible": ["p1", "p2"],
        "observations": [
            {"member": "p1", "occasion": "pre", "score": "70", "status": "accepted"},
            {"member": "p1", "occasion": "post", "score": score, "status": "accepted"},
            {"member": "p2", "occasion": "post", "score": "60", "status": "accepted"},
        ],
        "scope": scope,
        "source": {"batch": str(UUID(int=6)), "destination_sha256": "b" * 64},
        "target": "80", "bounds": ("0", "100"), "universal_applicability": True,
        "versions": {"roster": scope["roster_version_id"],
                     "definitions": definitions, "instrument": instrument},
        "compatibility": ("tenant", "program"),
    }


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot()
        self.run_record = CalculationRun.create(snapshot=self.snap)

    def test_unordered_inputs_keep_identity_and_ordered_fields_do_not(self):
        other = snapshot()
        other["eligible"].reverse()
        other["observations"].reverse()
        self.assertEqual(manifest_digest(self.snap), manifest_digest(other))
        self.assertTrue(reproduce(self.run_record, other)["match"])
        other["bounds"] = ("100", "0")
        self.assertNotEqual(manifest_digest(self.snap), manifest_digest(other))

    def test_source_and_versions_bound(self):
        other = snapshot()
        other["versions"]["instrument"]["id"] = str(UUID(int=20))
        self.assertNotEqual(manifest_digest(self.snap), manifest_digest(other))
        other = snapshot()
        other["source"]["batch"] = str(UUID(int=8))
        self.assertNotEqual(manifest_digest(self.snap), manifest_digest(other))

    def test_invalid_manifest_rejected(self):
        for field, value in (("versions", {}), ("applicability", {"p1": 1}),
                             ("target", 80.0), ("compatibility", {1: "ambiguous"})):
            with self.subTest(field=field), self.assertRaises((TypeError, ValueError)):
                CalculationRun.create(snapshot={**self.snap, field: value})

    def test_pinned_inputs_and_result_are_immutable(self):
        self.snap["observations"][0]["score"] = "0"
        self.run_record.result["exclusions"]["EX-A"] = 5
        self.run_record.versions["instrument"]["id"] = "altered"
        self.assertNotIn("EX-A", self.run_record.result["exclusions"])
        self.assertEqual(self.run_record.versions["instrument"]["id"], str(UUID(int=12)))
        self.assertTrue(reproduce(self.run_record)["match"])
        self.assertEqual(reproduce(self.run_record)["result"]["improvement_pp"], Fraction(20))

    def test_approval_and_attempt_timestamps_reproduced(self):
        first = datetime(2026, 1, 3, tzinfo=timezone.utc)
        second = datetime(2026, 1, 4, tzinfo=timezone.utc)
        self.snap["policy_approved_at"] = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.snap["observations"][1]["assessed_at"] = first
        self.snap["observations"].append({
            **self.snap["observations"][1], "score": "81", "assessed_at": second,
        })
        run = CalculationRun.create(snapshot=self.snap)
        self.assertEqual(run.result["mean_post_pct"], Fraction(75))
        self.assertTrue(reproduce(run)["match"])

    def test_storage_round_trip_and_exact_result_mismatch(self):
        row = self.run_record.storage_payload()
        stored = CalculationRun.from_storage(self.run_record.id, **row)
        self.assertTrue(reproduce(stored)["match"])
        altered = CalculationRun.from_storage(
            self.run_record.id, **{**row, "result_payload": row["result_payload"].replace(
                '["E",2]', '["E",true]')})
        self.assertEqual(reproduce(altered)["reason"], "exact_result_changed")
        with self.assertRaisesRegex(ValueError, "current_reproduction_required"):
            project_current(altered)
        projection = project_current(stored)
        self.assertEqual(set(projection), {"status", "denominators", "metrics", "labels"})
        self.assertEqual(projection["denominators"], dict.fromkeys(
            ("E", "K", "V", "A"), {"state": "withheld"}))
        self.assertEqual(projection["metrics"], project_current(stored, language="ar")["metrics"])
        malformed = CalculationRun.from_storage(self.run_record.id, **{
            **row, "snapshot_payload": None,
        })
        self.assertEqual(reproduce(malformed)["state"], "unavailable")
        newer_engine = row["snapshot_payload"].replace(
            provenance._ENGINE_VERSION, "S1-BL-026/999")
        self.assertNotEqual(newer_engine, row["snapshot_payload"])
        unsupported = CalculationRun.from_storage(self.run_record.id, **{
            **row, "snapshot_payload": newer_engine,
            "manifest_sha256": hashlib.sha256(newer_engine.encode()).hexdigest(),
        })
        self.assertEqual(reproduce(unsupported)["state"], "unavailable")

    def test_stale_windows_and_late_dependents_preserve_history(self):
        run = self.run_record
        dependent = {"run_id": run.id, "state": "approved", "decision": "retain"}
        self.assertEqual(mark_stale(iter([run]), [dependent], reason="source_corrected"),
                         [run.id])
        self.assertTrue(dependent["stale"])
        self.assertEqual(mark_stale([run], [], reason="source_corrected"), [])
        with self.assertRaisesRegex(ValueError, "current_reproduction_required"):
            project_current(run)
        late = {"run_id": run.id, "state": "approved"}
        register_dependent(run, late)
        self.assertTrue(late["stale"])
        new = CalculationRun.create(snapshot=snapshot("95"))
        self.assertTrue(reconcile(run, new, [dependent])["metrics_differ"])
        self.assertEqual(dependent["decision"], "retain")
        self.assertEqual(dependent["original_state"], "approved")
        self.assertEqual(dependent["original_run_id"], run.id)
        self.assertEqual(run.result["mean_post_pct"], Fraction(75))
        register_dependent(run, late)
        self.assertEqual(late["state"], "needs_re_review")
        self.assertEqual(late["run_id"], new.id)

    def test_equal_metrics_preserve_approval(self):
        corrected = snapshot()
        corrected["source"]["batch"] = str(UUID(int=9))
        corrected["scope"]["roster_version_id"] = str(UUID(int=44))
        corrected["versions"]["roster"] = corrected["scope"]["roster_version_id"]
        new = CalculationRun.create(snapshot=corrected)
        dep = {"run_id": self.run_record.id, "state": "approved"}
        mark_stale([self.run_record], [dep], reason="source_corrected")
        self.assertFalse(reconcile(self.run_record, new, [dep])["metrics_differ"])
        self.assertEqual(dep["state"], "approved")
        self.assertEqual(dep["run_id"], new.id)
        self.assertFalse(dep["stale"])

    def test_failed_audit_leaves_entire_batch_and_dependents_current(self):
        first = self.run_record
        second = CalculationRun.create(snapshot=snapshot("92"))
        dependent = {"run_id": first.id, "state": "approved"}

        def fail(event):
            if event["run_id"] == second.id:
                raise RuntimeError("synthetic")

        with self.assertRaises(RuntimeError):
            mark_stale([first, second], [dependent], reason="source_corrected",
                       record_event=fail)
        self.assertEqual((first.state, second.state), ("current", "current"))
        self.assertNotIn("stale", dependent)
