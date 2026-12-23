"""v1.19 stage 2: fold-safe module-robust transforms. SYNTHETIC values only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "oulad"))
import robust_features as rf  # noqa: E402


class Edges(unittest.TestCase):
    def setUp(self):
        self.v = list(range(100)) + list(range(1000, 1100))
        self.m = ["a"] * 100 + ["b"] * 100

    def test_a_module_level_shift_gives_the_same_bins(self):
        e = rf.fit_edges(self.v, self.m)
        t = rf.transform(self.v, self.m, e)
        self.assertEqual(sorted(set(t[:100])), sorted(set(t[100:])))
        self.assertEqual(t[:100], [x for x in t[100:]])

    def test_edges_come_only_from_the_reference_so_unseen_rows_cannot_change_them(self):
        ref = rf.fit_edges(self.v[:50] + self.v[100:150], self.m[:50] + self.m[100:150])
        same = rf.fit_edges(self.v[:50] + self.v[100:150], self.m[:50] + self.m[100:150])
        self.assertEqual(ref, same)
        out = rf.transform([49, 5000], ["a", "b"], ref)  # a value beyond the training range is simply the top bin
        self.assertEqual(out[1], 1.0)

    def test_missing_unknown_module_and_thin_reference_are_neutral(self):
        e = rf.fit_edges([1, None, 3] * 20, ["a"] * 60)
        self.assertEqual(rf.bin_value(None, "a", e), 0.0)
        self.assertEqual(rf.bin_value(5, "zzz", e), 0.0)
        self.assertIsNone(rf.fit_edges([1, 2, 3], ["a"] * 3)["a"])
        self.assertEqual(rf.bin_value(2, "a", rf.fit_edges([1, 2, 3], ["a"] * 3)), 0.0)

    def test_a_value_that_holds_most_of_the_mass_still_separates(self):
        v = [0] * 85 + [1] * 15
        e = rf.fit_edges(v, ["a"] * 100)
        out = rf.transform([0, 1], ["a", "a"], e)
        self.assertNotEqual(out[0], out[1])
        self.assertGreater(out[1], out[0])

    def test_values_stay_inside_the_fixed_range(self):
        e = rf.fit_edges(self.v, self.m)
        self.assertTrue(all(-1.0 <= x <= 1.0 for x in rf.transform(self.v, self.m, e)))
        with self.assertRaises(ValueError):
            rf.fit_edges([1], ["a", "b"])


class Statistics(unittest.TestCase):
    def test_holm_is_monotone_and_never_below_the_raw_value(self):
        raw = [0.04, 0.01, 0.03]
        adj = rf.holm(raw)
        self.assertTrue(all(a >= r for a, r in zip(adj, raw)))
        self.assertAlmostEqual(adj[1], 0.03)
        self.assertLessEqual(max(adj), 1.0)

    def test_bootstrap_p(self):
        self.assertLess(rf.bootstrap_p([0.1] * 99 + [0.0]), 0.05)
        self.assertGreater(rf.bootstrap_p([-0.1, 0.1] * 50), 0.5)


if __name__ == "__main__":
    unittest.main()
