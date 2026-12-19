"""S1-BL-027: provenance, reproducibility, stale propagation."""
import unittest
from fractions import Fraction

from qisha.modules.m06.engine import compute
from qisha.modules.m06.provenance import (
    CalculationRun, manifest_digest, reconcile, reproduce, mark_stale)


def snapshot(score="90"):
    return {"eligible": ["p1", "p2"],
            "observations": [
                {"member": "p1", "occasion": "pre", "score": "70",
                 "status": "accepted"},
                {"member": "p1", "occasion": "post", "score": score,
                 "status": "accepted"},
                {"member": "p2", "occasion": "post", "score": "60",
                 "status": "accepted"}],
            "target": "80", "bounds": ("0", "100"), "universal_applicability": True,
            "versions": {"roster": "r1", "definitions": "d1",
                         "instrument": "i1"}}


class ProvenanceTests(unittest.TestCase):
    def make_run(self, snap):
        result = compute(eligible=snap["eligible"],
                         observations=snap["observations"],
                         target=snap["target"], bounds=snap["bounds"],
                         universal_applicability=True)
        return CalculationRun.create(snapshot=snap, result=result)

    def test_manifest_order_independent_and_version_bound(self):
        a, b = snapshot(), snapshot()
        b["observations"] = list(reversed(b["observations"]))
        self.assertEqual(manifest_digest(a), manifest_digest(b))
        b["versions"] = {**b["versions"], "roster": "r2"}
        self.assertNotEqual(manifest_digest(a), manifest_digest(b))

    def test_reproduce_matches_exactly(self):
        snap = snapshot()
        run = self.make_run(snap)
        outcome = reproduce(run, snap)
        self.assertTrue(outcome["match"])
        self.assertEqual(outcome["result"]["improvement_pp"], Fraction(20))

    def test_correction_marks_run_and_dependents_stale(self):
        run = self.make_run(snapshot())
        dependent = {"id": "report-1", "run_id": run.id, "state": "current"}
        stale = mark_stale([run], [dependent], reason="source_corrected")
        self.assertEqual(run.state, "stale")
        new = self.make_run(snapshot(score="95"))
        reconcile(run, new, [dependent])
        self.assertEqual(run.state, "superseded")
        self.assertEqual(dependent["state"], "needs_re_review")
        self.assertEqual(dependent["run_id"], new.id)
        self.assertEqual(stale, [run.id])
        # Original result preserved, never overwritten.
        self.assertEqual(run.result["mean_post_pct"], Fraction(75))

    def test_mismatch_blocks_publication(self):
        run = self.make_run(snapshot())
        outcome = reproduce(run, snapshot(score="95"))
        self.assertFalse(outcome["match"])
        self.assertEqual(outcome["state"], "mismatch")


class ReviewRegressionTests(unittest.TestCase):
    """Permanent regressions for the five external review findings."""

    def setUp(self):
        self.helper = ProvenanceTests()
        self.snap = snapshot()
        self.run_record = self.helper.make_run(self.snap)

    def test_equal_metrics_preserve_approval(self):
        corrected = snapshot()
        corrected["versions"]["roster"] = "r2"
        new = self.helper.make_run(corrected)
        dep = {"run_id": self.run_record.id, "state": "approved"}
        mark_stale([self.run_record], [dep], reason="source_corrected")
        reconcile(self.run_record, new, [dep])
        self.assertEqual(dep["state"], "approved")
        self.assertEqual(dep["run_id"], new.id)
        self.assertFalse(dep["stale"])

    def test_reproducing_history_not_current(self):
        mark_stale([self.run_record], [], reason="source_corrected")
        outcome = reproduce(self.run_record, self.snap)
        self.assertTrue(outcome["match"])
        self.assertEqual(outcome["state"], "stale")

    def test_failed_audit_preserves_current(self):
        def fail(event):
            raise RuntimeError("synthetic")
        with self.assertRaises(RuntimeError):
            mark_stale([self.run_record], [], reason="x", record_event=fail)
        self.assertEqual(self.run_record.state, "current")

    def test_missing_versions_rejected(self):
        del self.snap["versions"]
        with self.assertRaises(ValueError):
            self.helper.make_run(self.snap)

    def test_result_protected(self):
        with self.assertRaises(TypeError):
            self.run_record.result["E"] = 100
