"""Demonstrated security properties AND limits of the lifecycle gates (audit of 2026-12-24). Synthetic data. A limit test failing means the behaviour changed: update the report."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import security_ml_probes as probes  # noqa: E402
import q21_testkit as kit  # noqa: E402


class PoisonedOutcomes(kit.Base):
    def test_labels_inverted_only_in_training_data_are_rejected_by_the_later_cohort(self):
        w = probes.world(self.tmp, 3, 1.0, (1, 2))
        self.assertEqual(w.result.get("decision"), "REJECT")

    def test_limit_labels_inverted_at_the_source_pass_the_gate(self):
        w = probes.world(self.tmp, 3, 1.0, (1, 2, 3))
        self.assertEqual(w.result.get("decision"), "PASS")  # OPEN-08: evaluation cannot see what its own labels hide
        self.assertEqual(w.P.readiness(w.req, kit.WD)["state"] == "MODEL_ELIGIBLE", False)  # and nothing serves without a human approval

    def test_hostile_values_are_quarantined_or_refused(self):
        out = probes.hostile_values(self.tmp)
        for name in ("count_negative", "count_nan", "count_text", "event_after_availability"):
            self.assertEqual(out[name], "INVALID_QUARANTINED", name)
        self.assertEqual(out["other_tenant"], "REFUSED:Denied")

    def test_an_absurd_activity_count_is_quarantined(self):
        self.assertEqual(probes.hostile_values(self.tmp)["count_1e12"], "INVALID_QUARANTINED")


if __name__ == "__main__":
    unittest.main()
