"""S1-BL-026 S1: deterministic exact improvement/gap (EX worked examples)."""
import unittest
from fractions import Fraction


def run(members, target="80", bounds=("0", "100"), **options):
    from qisha.modules.m06.engine import compute
    options = {"universal_applicability": True,
               "compatibility": ("tenant", "program", "instrument-v1", "skill-v1"), **options}
    return compute(eligible=[m[0] for m in members],
                   observations=[{"member": m[0], "occasion": occ,
                                  "score": score, "status": "accepted"}
                                 for m in members
                                 for occ, score in (("pre", m[1]), ("post", m[2]))
                                 if score is not None],
                   target=target, bounds=bounds,
                   **options)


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
        self.assertEqual(r["evidence_coverage_pct"], Fraction(0))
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
        r = run([("p1", "12", "18"), ("p2", "10", "11")],
                bounds=None, raw_unit="SYN-RAW-POINTS")
        self.assertEqual(r["status"], "RAW_UNITS_ONLY")
        self.assertEqual(r["improvement_raw"], Fraction(7, 2))
        self.assertEqual(r["raw_unit"], "SYN-RAW-POINTS")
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
    def test_ex04_and_ex11_applicability_keeps_pairs(self):
        members = [("p1", "70", "100"), ("p2", "70", "60")]
        r = run(members, applicability={"p1": False, "p2": True})
        self.assertEqual((r["K"], r["V"], r["A"], r["mean_gap_pp"]), (2, 1, 0, 20))
        self.assertEqual(r["exclusions"], {"EX-APPLICABILITY-INVALID": 1})
        r = run(members, universal_applicability=False)
        self.assertEqual((r["K"], r["V"], r["evidence_coverage_pct"]), (2, 0, 0))
        self.assertEqual(r["exclusions"], {"EX-APPLICABILITY-MISSING": 2})

    def test_ex15_and_ex16_incompatible_populations(self):
        from qisha.modules.m06.engine import aggregate
        a = run([("p1", "60", "80")])
        with self.assertRaisesRegex(ValueError, "EX-OVERLAPPING-GROUPS"):
            aggregate([a, a])
        with self.assertRaisesRegex(ValueError, "INCOMPATIBLE_GROUPS"):
            aggregate([a, run([("p2", "60", "80")], target="70")])
        with self.assertRaisesRegex(ValueError, "INCOMPATIBLE_GROUPS"):
            aggregate([a, run([("p2", "60", "80")], compatibility=("different tenant",))])

    def test_attempt_policy_and_ties(self):
        from datetime import datetime
        from qisha.modules.m06.engine import compute
        earlier = datetime.fromisoformat("2030-01-01T00:00:00+00:00")
        later = datetime.fromisoformat("2030-01-02T00:00:00+00:00")
        approved = datetime.fromisoformat("2029-12-31T00:00:00+00:00")
        obs = dict(member="p", occasion="post", status="accepted")
        one = dict(obs, score="60", attempt_seq=1, assessed_at=earlier)
        two = dict(obs, score="99", attempt_seq=2, assessed_at=later)
        for policy in (None, earlier):
            r = compute(eligible=["p"], observations=[two, one], target="80",
                        universal_applicability=True, policy_approved_at=policy)
            self.assertEqual(r["V"], 0)
            self.assertEqual(r["exclusions"]["EX-NO-POLICY-MULTI-ATTEMPT"], 1)
        r = compute(eligible=["p"], observations=[two, one], target="80",
                    universal_applicability=True, policy_approved_at=approved)
        self.assertEqual(r["mean_post_pct"], Fraction(60))
        r = compute(eligible=["p"], observations=[one, dict(one, score="80")],
                    target="80", universal_applicability=True, policy_approved_at=approved)
        self.assertEqual(r["V"], 0)
        self.assertEqual(r["exclusions"]["EX-ATTEMPT-TIE-SUSPENDED"], 1)

    def test_ex21_small_cells_and_complement(self):
        from qisha.modules.m06.engine import project
        r = run([(str(i), "50", "90" if i < 5 else "70") for i in range(12)],
                applicability={str(i): i < 11 for i in range(12)})
        shown = project(r)
        self.assertEqual(shown["E"], 12)
        for key in ("V", "attainment_pct", "evidence_coverage_pct", "mean_post_pct"):
            self.assertEqual(shown[key], {"state": "withheld"})
        self.assertEqual(project(run([("p", None, "90")]))["improvement_pp"],
                         {"state": "unavailable"})
        with self.assertRaisesRegex(ValueError, "floor_below_5_refused"):
            project(r, min_cell=4)

    def test_reject_float_score_and_unbounded_fraction(self):
        with self.assertRaises(TypeError):
            run([("p", 0.0, "80")])
        with self.assertRaises(ValueError):
            run([("p", Fraction(1, 10**100), "80")])
