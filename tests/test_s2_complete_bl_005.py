import unittest
from fractions import Fraction

from qisha.modules.m06.dashboard import completeness_dashboard


class DashboardTests(unittest.TestCase):
    def test_withheld_without_proof(self):
        self.assertEqual(
            completeness_dashboard({"E": 10, "V": 8}, tenant_id="t", cohort_id="c", run_id="r", proof_key=b"k")["state"],
            "withheld")

    def test_authorized_completeness(self):
        result = completeness_dashboard(
            {"E": 10, "V": 8}, tenant_id="t", cohort_id="c", run_id="r", proof_key=b"k",
            disclosure_proof=lambda scope: True)
        self.assertEqual(result["evidence_coverage"],
                         Fraction(4, 5))


if __name__ == "__main__":
    unittest.main()
