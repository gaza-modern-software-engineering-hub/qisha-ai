"""v1.19: within-module ranks carry no module level. SYNTHETIC values only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "oulad"))
import within_module as wm  # noqa: E402


class Ranks(unittest.TestCase):
    def test_a_module_level_shift_disappears(self):
        v, m = [1, 2, 3, 101, 102, 103], ["a"] * 3 + ["b"] * 3
        r = wm.rank_within(v, m)
        self.assertEqual(r[:3], r[3:])
        self.assertAlmostEqual(sum(r), 0.0)

    def test_ties_share_a_rank_and_row_order_does_not_matter(self):
        self.assertEqual(wm.rank_within([5, 5, 5], ["a"] * 3), [0.0, 0.0, 0.0])
        a = wm.rank_within([3, 1, 2], ["a"] * 3)
        self.assertEqual(wm.rank_within([1, 2, 3], ["a"] * 3), [a[1], a[2], a[0]])

    def test_missing_is_neutral_and_a_module_with_nothing_due_looks_like_the_middle(self):
        self.assertEqual(wm.rank_within([None, None, 1, 2], ["x", "x", "y", "y"])[:2], [0.0, 0.0])
        with self.assertRaises(ValueError):
            wm.rank_within([1], ["a", "b"])

    def test_weighting(self):
        self.assertAlmostEqual(wm.weighted_by_positives({"a": (0.2, 10), "b": (0.4, 30)}), 0.35)
        with self.assertRaises(ValueError):
            wm.weighted_by_positives({"a": (0.5, 0)})


if __name__ == "__main__":
    unittest.main()
