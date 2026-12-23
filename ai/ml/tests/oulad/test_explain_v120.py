"""v1.20: explainability layer. SYNTHETIC values only."""
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "xai"))
import explain as xp  # noqa: E402


def logit_model(coef, intercept):
    return lambda rows: [intercept + sum(c * v for c, v in zip(coef, r)) for r in rows]


def corr_metric(y, s):  # higher is better: negative squared error to the target
    return -sum((a - b) ** 2 for a, b in zip(y, s)) / len(y)


class Shapley(unittest.TestCase):
    def test_contributions_add_up_to_the_logit_difference(self):
        coef, mean, z = [0.5, -1.2, 0.0], [0.1, 0.2, 0.3], [1.0, -2.0, 5.0]
        phi = xp.linear_contributions(coef, z, mean)
        self.assertAlmostEqual(sum(phi), sum(c * a for c, a in zip(coef, z)) - sum(c * m for c, m in zip(coef, mean)))
        self.assertEqual(phi[2], 0.0)  # a zero coefficient contributes nothing whatever its value

    def test_probability_effect_differs_from_the_coefficient(self):
        rows = [[0.0], [0.5], [-0.5]]
        eff = xp.coefficient_to_probability_effect([2.0], -3.0, rows)[0]
        self.assertLess(eff, 2.0 / 4)  # at most coef/4 (the steepest point of the sigmoid); the coefficient is not a probability change
        self.assertGreater(eff, 0)


class Permutation(unittest.TestCase):
    def setUp(self):
        rng = random.Random(1)
        self.rows = [[rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)] for _ in range(300)]
        self.y = [2 * r[0] for r in self.rows]
        self.predict = logit_model([2.0, 0.0, 0.0], 0.0)

    def test_used_column_matters_unused_does_not(self):
        out = xp.permutation_importance(self.predict, self.rows, self.y, corr_metric, {"a": [0], "b": [1], "c": [2]}, repeats=3)
        self.assertGreater(out["a"]["drop"], 1.0)
        self.assertEqual(out["b"]["drop"], 0.0)
        self.assertEqual(out["c"]["drop"], 0.0)

    def test_reproducible(self):
        a = xp.permutation_importance(self.predict, self.rows, self.y, corr_metric, {"a": [0]}, seed=5)
        b = xp.permutation_importance(self.predict, self.rows, self.y, corr_metric, {"a": [0]}, seed=5)
        self.assertEqual(a, b)

    def test_does_not_change_the_input_rows(self):
        before = [list(r) for r in self.rows]
        xp.permutation_importance(self.predict, self.rows, self.y, corr_metric, {"a": [0]})
        self.assertEqual(before, self.rows)

    def test_within_stratum_shuffle_keeps_stratum_information(self):
        # the feature is a pure stratum label: shuffling inside a stratum changes nothing, shuffling globally destroys it
        rows = [[float(i % 3)] for i in range(300)]
        y = [r[0] for r in rows]
        strata = [i % 3 for i in range(300)]
        predict = logit_model([1.0], 0.0)
        within = xp.permutation_importance(predict, rows, y, corr_metric, {"s": [0]}, strata=strata)["s"]["drop"]
        glob = xp.permutation_importance(predict, rows, y, corr_metric, {"s": [0]})["s"]["drop"]
        self.assertEqual(within, 0.0)
        self.assertGreater(glob, 0.5)

    def test_grouped_columns_move_together(self):
        rows = [[float(i), float(i)] for i in range(100)]  # two copies of one signal
        y = [r[0] for r in rows]
        predict = logit_model([0.5, 0.5], 0.0)
        single = xp.permutation_importance(predict, rows, y, corr_metric, {"first": [0]}, repeats=2)["first"]["drop"]
        both = xp.permutation_importance(predict, rows, y, corr_metric, {"pair": [0, 1]}, repeats=2)["pair"]["drop"]
        self.assertGreater(both, single)  # correlated copies share the credit: shuffling one is partly covered by the other


class Stability(unittest.TestCase):
    def test_identical_vectors_are_stable(self):
        s = xp.stability([[3, 2, 1, 0], [3, 2, 1, 0]], k=2)
        self.assertAlmostEqual(s["mean_rank_correlation"], 1.0)
        self.assertEqual(s["mean_top_k_overlap"], 1.0)

    def test_reversed_vectors_are_unstable(self):
        s = xp.stability([[3, 2, 1, 0], [0, 1, 2, 3]], k=2)
        self.assertAlmostEqual(s["mean_rank_correlation"], -1.0)
        self.assertEqual(s["mean_top_k_overlap"], 0.0)

    def test_constant_vector_has_no_rank_correlation(self):
        s = xp.stability([[1, 1, 1], [1, 2, 3]], k=2)
        self.assertIsNone(s["mean_rank_correlation"])
        self.assertEqual(s["pairs_without_rank_correlation"], 1)

    def test_sign_flip_is_reported(self):
        out = xp.sign_stability([[1.0, 0.5], [2.0, -0.4], [1.5, 0.6]])
        self.assertFalse(out[0]["unstable"])
        self.assertTrue(out[1]["unstable"])
        self.assertAlmostEqual(out[1]["agreement"], 2 / 3)


class Correlated(unittest.TestCase):
    def test_duplicate_columns_are_grouped(self):
        rng = random.Random(2)
        a = [rng.random() for _ in range(80)]
        cols = [a, [2 * v + 1 for v in a], [rng.random() for _ in range(80)]]
        g = xp.correlated_groups(cols, ["a", "a2", "noise"], 0.8)
        self.assertEqual(g["groups"][0], ["a", "a2"])
        self.assertIn(["noise"], g["groups"])

    def test_missing_values_are_skipped_not_zero_filled(self):
        a = [float(i) for i in range(50)]
        b = [None if i % 2 else float(i) for i in range(50)]
        g = xp.correlated_groups([a, b], ["a", "b"], 0.9)
        self.assertEqual(g["groups"][0], ["a", "b"])


class Response(unittest.TestCase):
    def test_no_prediction_means_no_explanation(self):
        r = xp.explanation_response("MODEL_UNAVAILABLE", None, "dict-1.2")
        self.assertFalse(r["available"])
        self.assertEqual(r["top_factors"], [])
        self.assertEqual(r["reason"], "prediction_unavailable")

    def test_unresolved_semantics_never_explained(self):
        r = xp.explanation_response("UNRESOLVED_SEMANTICS", 0.4, "dict-1.2", "linear_shapley", [{"feature": "x", "contribution": 1.0}])
        self.assertFalse(r["available"])
        self.assertEqual(r["top_factors"], [])

    def test_research_explanation_is_marked(self):
        r = xp.explanation_response("RESEARCH_ONLY", 0.4, "dict-1.2", "linear_shapley", [{"feature": "x", "contribution": 1.0}, {"feature": "y", "contribution": -3.0}])
        self.assertTrue(r["available"])
        self.assertEqual(r["audience"], "RESEARCH_ONLY")
        self.assertEqual(r["top_factors"][0]["feature"], "y")
        self.assertTrue(any("causal" in s for s in r["limitations"]))

    def test_unknown_method_refused(self):
        r = xp.explanation_response("ELIGIBLE", 0.4, "dict-1.2", "magic")
        self.assertFalse(r["available"])
        self.assertEqual(r["reason"], "unknown_method")

    def test_top_factors_capped_at_five(self):
        f = [{"feature": str(i), "contribution": float(i)} for i in range(9)]
        self.assertEqual(len(xp.explanation_response("ELIGIBLE", 0.4, "d", "linear_shapley", f)["top_factors"]), 5)


if __name__ == "__main__":
    unittest.main()
