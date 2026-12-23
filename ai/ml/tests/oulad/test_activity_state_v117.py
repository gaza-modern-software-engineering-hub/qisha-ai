"""v1.17: the five proposed activity states. SYNTHETIC values only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "oulad"))
import activity_state as st  # noqa: E402


class States(unittest.TestCase):
    def test_positive_activity_keeps_its_count_even_without_a_coverage_statement(self):
        self.assertEqual(st.activity_state(True, 4, None, 0.5), (st.POSITIVE, 4))

    def test_zero_needs_a_module_that_demonstrably_logs_activity(self):
        self.assertEqual(st.activity_state(True, 0, 0.9, 0.5), (st.ZERO, 0))
        self.assertEqual(st.activity_state(True, 0, 0.5, 0.5), (st.ZERO, 0))

    def test_unproven_coverage_is_never_converted_to_zero(self):
        for coverage in (None, 0.0, 0.49):
            self.assertEqual(st.activity_state(True, 0, coverage, 0.5), (st.UNCERTAIN, None))

    def test_not_eligible_is_not_applicable_even_with_activity(self):
        self.assertEqual(st.activity_state(False, 3, 1.0, 0.5), (st.NOT_APPLICABLE, None))

    def test_missing_registration_or_source_is_unknown(self):
        self.assertEqual(st.activity_state(None, 0, 1.0, 0.5), (st.UNKNOWN, None))
        self.assertEqual(st.activity_state(True, None, 1.0, 0.5), (st.UNKNOWN, None))

    def test_impossible_counts_are_refused_and_the_level_has_no_default(self):
        with self.assertRaises(ValueError):
            st.activity_state(True, -1, 1.0, 0.5)
        with self.assertRaises(TypeError):
            st.activity_state(True, 0, 1.0)


if __name__ == "__main__":
    unittest.main()
