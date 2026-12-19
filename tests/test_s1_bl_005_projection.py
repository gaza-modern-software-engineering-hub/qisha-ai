"""S1-BL-005: safe E/K/V/A results projection (M11-style)."""
import unittest
from fractions import Fraction

from qisha.modules.m06.projection import project_metrics

RESULT = {"status": "OK", "E": 12, "K": 6, "V": 2, "A": 1,
          "improvement_pp": Fraction(10), "improvement_raw": None,
          "pair_coverage_pct": Fraction(50),
          "evidence_coverage_pct": Fraction(50, 3),
          "attainment_pct": Fraction(50), "mean_post_pct": Fraction(75),
          "mean_gap_pp": Fraction(5), "missing_or_insufficient": 10}


class ProjectionTests(unittest.TestCase):
    def test_denominators_only_and_withheld_state_only(self):
        out = project_metrics(RESULT)
        self.assertEqual(out["denominators"]["E"],
                         {"n": 12, "state": "available"})
        self.assertEqual(out["denominators"]["V"], {"state": "withheld"})
        self.assertEqual(out["metrics"]["attainment_pct"],
                         {"state": "withheld"})
        self.assertEqual(out["metrics"]["improvement_pp"]["exact"], "10")
        self.assertEqual(out["metrics"]["improvement_pp"]["display"],
                         "10.00")
        self.assertEqual(out["metrics"]["improvement_pp"]["unit"], "pp")
        # No alternate denominator copies anywhere.
        self.assertNotIn("eligible", str(out))

    def test_unavailable_is_text_not_zero(self):
        result = {**RESULT, "improvement_pp": None,
                  "pair_coverage_pct": Fraction(0)}
        out = project_metrics(result)
        self.assertEqual(out["metrics"]["improvement_pp"]["state"],
                         "unavailable")

    def test_coverages_separate(self):
        out = project_metrics(RESULT)
        self.assertIn("pair_coverage_pct", out["metrics"])
        self.assertIn("evidence_coverage_pct", out["metrics"])

    def test_ar_en_parity(self):
        ar = project_metrics(RESULT, language="ar")
        en = project_metrics(RESULT, language="en")
        self.assertEqual(ar["metrics"], en["metrics"])
        self.assertEqual(ar["denominators"], en["denominators"])
        self.assertNotEqual(ar["labels"], en["labels"])
