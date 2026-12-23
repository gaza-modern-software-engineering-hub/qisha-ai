"""v1.20: paired skill analytics and the synthetic multi-domain demonstration."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for sub in ("canonical", "xai", "skill"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
import canon_demo as demo  # noqa: E402
import paired as sk  # noqa: E402

INSTR = ("I1", "1", "single")


class Paired(unittest.TestCase):
    def test_comparable_pairs(self):
        r = sk.check_pairs({"a": 1.0, "b": 2.0}, {"a": 2.0, "b": 4.0}, INSTR, INSTR, 0.0, 10.0)
        self.assertTrue(r["comparable"])
        self.assertEqual(r["paired"], 2)

    def test_different_instrument_is_not_comparable(self):
        r = sk.check_pairs({"a": 1.0}, {"a": 2.0}, INSTR, ("I2", "1", "single"), 0.0, 10.0)
        self.assertFalse(r["comparable"])
        self.assertIn("instrument_or_assessor_basis_differs_between_occasions", r["problems"])

    def test_different_assessor_basis_is_not_comparable(self):
        self.assertFalse(sk.check_pairs({"a": 1.0}, {"a": 2.0}, INSTR, ("I1", "1", "two assessors"), 0.0, 10.0)["comparable"])

    def test_out_of_scale_nan_bool_and_empty_pairs(self):
        self.assertIn("score_outside_declared_scale:post", sk.check_pairs({"a": 1.0}, {"a": 11.0}, INSTR, INSTR, 0.0, 10.0)["problems"])
        self.assertIn("non_numeric_score:pre", sk.check_pairs({"a": float("nan")}, {"a": 1.0}, INSTR, INSTR, 0.0, 10.0)["problems"])
        self.assertIn("non_numeric_score:pre", sk.check_pairs({"a": True}, {"a": 1.0}, INSTR, INSTR, 0.0, 10.0)["problems"])
        self.assertIn("no_paired_learners", sk.check_pairs({"a": 1.0}, {"b": 1.0}, INSTR, INSTR, 0.0, 10.0)["problems"])

    def test_unpaired_learners_are_counted_not_imputed(self):
        r = sk.check_pairs({"a": 1.0, "b": 2.0}, {"a": 3.0, "c": 4.0}, INSTR, INSTR, 0.0, 10.0)
        self.assertEqual((r["paired"], r["only_pre"], r["only_post"]), (1, 1, 1))
        self.assertEqual(sk.gains({"a": 1.0, "b": 2.0}, {"a": 3.0, "c": 4.0}), {"a": 2.0})

    def test_normalized_gain_needs_the_documented_maximum(self):
        with self.assertRaises(sk.Unavailable):
            sk.normalized_gain({"a": 1.0}, {"a": 2.0}, None)
        out = sk.normalized_gain({"a": 5.0, "b": 10.0}, {"a": 7.5, "b": 10.0}, 10.0)
        self.assertAlmostEqual(out["a"], 0.5)
        self.assertIsNone(out["b"])  # already at the maximum: no room, undefined, not zero

    def test_cohort_gain_counts_and_interval(self):
        pre = {str(i): float(i % 5) for i in range(40)}
        post = {k: v + 1.0 for k, v in pre.items()}
        c = sk.cohort_gain(pre, post, 300, 1)
        self.assertEqual((c["improved"], c["unchanged"], c["declined"]), (40, 0, 0))
        self.assertEqual(c["mean_gain"], 1.0)
        self.assertEqual(c["ci95_bootstrap"], [1.0, 1.0])
        self.assertEqual(c["evidence_level"], "OBSERVED_IMPROVEMENT")

    def test_too_few_pairs_is_unavailable(self):
        with self.assertRaises(sk.Unavailable):
            sk.cohort_gain({"a": 1.0}, {"a": 2.0})

    def test_group_difference_is_an_association_and_flags_non_randomisation(self):
        pa = {str(i): 2.0 + (i % 3) * 0.1 for i in range(20)}
        qa = {k: v + 1.5 + (int(k) % 4) * 0.1 for k, v in pa.items()}
        pb = {"b%d" % i: 2.0 + (i % 3) * 0.1 for i in range(20)}
        qb = {k: v + 0.5 + (i % 4) * 0.1 for i, (k, v) in enumerate(pb.items())}
        d = sk.group_difference(pa, qa, pb, qb, 400, 3)
        self.assertGreater(d["difference"], 0.8)
        self.assertEqual(d["evidence_level"], "STATISTICAL_ASSOCIATION")
        self.assertTrue(d["not_randomised"])
        self.assertLess(d["permutation_p"], 0.05)
        self.assertGreater(d["ci95_bootstrap"][0], 0.0)

    def test_no_difference_when_groups_are_alike(self):
        pa = {str(i): float(i % 5) for i in range(30)}
        qa = {k: v + (1.0 if int(k) % 2 else 0.0) for k, v in pa.items()}
        pb = {"b" + k: v for k, v in pa.items()}
        qb = {"b" + k: v for k, v in qa.items()}
        d = sk.group_difference(pa, qa, pb, qb, 300, 4)
        self.assertAlmostEqual(d["difference"], 0.0)
        self.assertGreater(d["permutation_p"], 0.5)

    def test_pretest_adjustment_recovers_a_known_group_effect(self):
        pa = {str(i): 1.0 + i * 0.1 for i in range(30)}
        pb = {"b%d" % i: 1.0 + i * 0.1 for i in range(30)}
        qa = {k: 0.5 + 1.2 * v + 2.0 for k, v in pa.items()}
        qb = {k: 0.5 + 1.2 * v for k, v in pb.items()}
        r = sk.pretest_adjusted_difference(pa, qa, pb, qb, 200, 5)
        self.assertAlmostEqual(r["adjusted_group_difference_in_post"], 2.0, places=6)
        self.assertAlmostEqual(r["pre_slope"], 1.2, places=6)
        self.assertEqual(r["evidence_level"], "STATISTICAL_ASSOCIATION")

    def test_no_causal_evidence_level_is_ever_produced(self):
        self.assertNotIn("CAUSAL_TRAINING_IMPACT", sk.PRODUCED)
        self.assertNotIn("PREDICTED_IMPROVEMENT", sk.PRODUCED)

    def test_skill_gap_needs_an_institution_reference(self):
        with self.assertRaises(sk.Unavailable):
            sk.skill_gap(5.0, None)
        self.assertEqual(sk.skill_gap(5.0, 7.0), 2.0)

    def test_passport_evidence_unavailable_when_not_comparable(self):
        bad = sk.check_pairs({"a": 1.0}, {"a": 2.0}, INSTR, ("I2", "1", "single"), 0.0, 10.0)
        self.assertEqual(sk.passport_evidence("a", "K", INSTR, 1.0, 2.0, bad)["status"], "UNAVAILABLE")
        good = sk.check_pairs({"a": 1.0}, {"a": 2.0}, INSTR, INSTR, 0.0, 10.0)
        p = sk.passport_evidence("a", "K", INSTR, 1.0, 3.0, good, scale_max=5.0)
        self.assertEqual(p["status"], "EVIDENCE_PREPARED")
        self.assertAlmostEqual(p["normalized_gain"], 0.5)
        self.assertTrue(any("does not show that the training caused it" in x for x in p["limitations"]))

    def test_frozen_w03_measurement_contract_is_untouched(self):
        text = (ROOT / "contracts" / "measurement-contract.md").read_text(encoding="utf-8")
        self.assertNotIn("skill/paired", text)  # the research module is separate from the frozen contract


class Demo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = demo.run_demo()

    def test_labelled_synthetic(self):
        self.assertIn("SYNTHETIC", self.result["label"])
        self.assertEqual(set(self.result["tenants"]), {"T-UNI", "T-VOC", "T-F2F", "T-ONL"})

    def test_deterministic(self):
        self.assertEqual(demo.run_demo()["tenants"]["T-VOC"]["ingestion"], self.result["tenants"]["T-VOC"]["ingestion"])

    def test_injected_quality_events_are_handled(self):
        for t in self.result["tenants"].values():
            self.assertEqual(t["ingestion"]["DUPLICATE_IGNORED"], 1)
            self.assertEqual(t["ingestion"]["INVALID_QUARANTINED"], 1)
        self.assertEqual(self.result["tenants"]["T-VOC"]["ingestion"]["CONFLICT_QUARANTINED"], 1)

    def test_no_value_for_missing_features_anywhere(self):
        for t in self.result["tenants"].values():
            self.assertTrue(t["no_value_for_unknown_or_unavailable"])

    def test_profiles_follow_domains(self):
        t = self.result["tenants"]
        self.assertIn("O-ONLINE-SUBMISSIONS", t["T-UNI"]["unavailable_features"])  # in-person exams are not online submissions
        self.assertEqual(t["T-VOC"]["unavailable_features"], {})
        self.assertIn("C-ASSESSMENT-PARTICIPATION", t["T-F2F"]["unavailable_features"])
        self.assertFalse(any(f.startswith("F-") for f in t["T-ONL"].get("example_snapshot_features", {})))

    def test_no_unresolved_or_unqualified_model_returns_a_score(self):
        for t in self.result["tenants"].values():
            for name, m in t["models"].items():
                if "UPV" in name or "OULAD" in name:
                    self.assertFalse(m["score_returned"], name)
                    self.assertFalse(m["explanation_available"], name)
        self.assertEqual(self.result["tenants"]["T-UNI"]["models"]["UPV research logistic (v1.19)"]["state"], "UNRESOLVED_SEMANTICS")

    def test_explanation_available_only_with_a_score(self):
        for t in self.result["tenants"].values():
            for m in t["models"].values():
                self.assertEqual(m["explanation_available"], m["score_returned"])

    def test_cold_start_without_a_usable_model(self):
        q = self.result["tenants"]["T-VOC"]["qale"]
        self.assertTrue(q["cold_start"])
        self.assertFalse(q["automatic_activation"])
        self.assertFalse(q["cross_tenant_learning"])

    def test_skill_measurement_only_where_assessed(self):
        self.assertTrue(self.result["tenants"]["T-VOC"]["measurement"]["skill_paired"]["comparable"])
        self.assertEqual(self.result["tenants"]["T-ONL"]["measurement"]["skill_paired"]["status"], "UNAVAILABLE")

    def test_isolation(self):
        iso = self.result["isolation"]
        self.assertEqual((iso["cross_tenant_read"], iso["cross_tenant_ingest"]), ("REFUSED", "REFUSED"))
        self.assertTrue(iso["same_learner_id_in_several_tenants_without_mixing"])
        self.assertFalse(iso["cross_tenant_learning"])

    def test_unknown_source_row_kind_is_refused(self):
        with self.assertRaises(ValueError):
            demo.adapt("T-UNI", "telepathy", {})


if __name__ == "__main__":
    unittest.main()
