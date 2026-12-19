"""S1-BL-026 S1: deterministic exact improvement/gap (EX worked examples)."""
import unittest
from fractions import Fraction


def run(members, target="80", bounds=("0", "100")):
    from qisha.modules.m06.engine import compute
    return compute(eligible=[m[0] for m in members],
                   observations=[{"member": m[0], "occasion": occ,
                                  "score": score, "status": "accepted"}
                                 for m in members
                                 for occ, score in (("pre", m[1]), ("post", m[2]))
                                 if score is not None],
                   target=target, bounds=bounds,
                   universal_applicability=True)


class EngineTests(unittest.TestCase):
    def test_ex01_base(self):
        r = run([("p1", "70", "100"), ("p2", "70", "60"), ("p3", "70", None)])
        self.assertEqual((r["E"], r["K"], r["V"], r["A"]), (3, 2, 2, 1))
        self.assertEqual(r["improvement_pp"], Fraction(10))
        self.assertEqual(r["pair_coverage_pct"], Fraction(200, 3))
        self.assertEqual(r["mean_post_pct"], Fraction(80))
        self.assertEqual(r["mean_gap_pp"], Fraction(10))
        self.assertEqual(r["exclusions"], {"EX-MISSING-POST": 1})

    def test_ex02_missing_pre_post_counts_in_v(self):
        r = run([("p1", None, "100"), ("p2", "70", "60"), ("p3", "70", None)])
        self.assertEqual((r["K"], r["V"], r["A"]), (1, 2, 1))
        self.assertEqual(r["improvement_pp"], Fraction(-10))

    def test_ex03_post_only_improvement_unavailable(self):
        r = run([("p1", None, "90")])
        self.assertEqual(r["improvement_pp"], None)
        self.assertEqual(r["pair_coverage_pct"], Fraction(0))
        self.assertEqual(r["attainment_pct"], Fraction(100))

    def test_ex07_e_zero_unavailable_not_zero(self):
        r = run([])
        self.assertIsNone(r["pair_coverage_pct"])
        self.assertIsNone(r["evidence_coverage_pct"])

    def test_ex09_no_target_keeps_improvement(self):
        r = run([("p1", "60", "80"), ("p2", "70", "70")], target=None)
        self.assertEqual(r["status"], "NO_APPROVED_TARGET")
        self.assertEqual(r["improvement_pp"], Fraction(10))
        self.assertEqual(r["V"], 0)
        self.assertIsNone(r["mean_gap_pp"])

    def test_ex17_79995_below_80_display_8000(self):
        from qisha.modules.m15.numbers import format_exact
        from qisha.modules.m00.contracts import ExactNumber
        r = run([("p1", None, "79.995")])
        self.assertEqual(r["A"], 0)
        self.assertEqual(r["mean_gap_pp"], Fraction(1, 200))
        shown = format_exact(ExactNumber(15999, 200), "pct", "en")
        self.assertEqual(shown["display"], "80.00")

    def test_ex18_raw_units_only(self):
        r = run([("p1", "12", "18"), ("p2", "10", "11")], bounds=None)
        self.assertEqual(r["status"], "RAW_UNITS_ONLY")
        self.assertEqual(r["improvement_raw"], Fraction(7, 2))
        self.assertIsNone(r["improvement_pp"])

    def test_true_zero_is_observed_missing_is_not(self):
        r = run([("p1", "0", "0"), ("p2", None, None)])
        self.assertEqual((r["K"], r["V"]), (1, 1))
        self.assertEqual(r["improvement_pp"], Fraction(0))

    def test_float_refused(self):
        from qisha.modules.m06.engine import compute
        with self.assertRaises((TypeError, ValueError)):
            compute(eligible=["p1"], target=80.0, bounds=("0", "100"),
                    observations=[{"member": "p1", "occasion": "post",
                                   "score": 90.0, "status": "accepted"}])

    def test_ex14_aggregation_sums_not_averages(self):
        from qisha.modules.m06.engine import aggregate
        g1 = run([("p1", "60", "100")])
        g2 = run([("q1", "50", "60"), ("q2", "50", "60"), ("q3", "50", "90")])
        total = aggregate([g1, g2])
        self.assertEqual(total["attainment_pct"], Fraction(50))
        self.assertEqual(total["improvement_pp"], Fraction(25))
        self.assertEqual(total["mean_post_pct"], Fraction(155, 2))
        self.assertEqual(total["mean_gap_pp"], Fraction(10))
