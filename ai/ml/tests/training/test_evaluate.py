"""v1.8 evaluation: independent reference implementations, validation, clustering, missing predictions. SYNTHETIC values only."""
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import evaluate as ev  # noqa: E402


def naive_ap(y, s):
    """Independent O(n^2) reference: for each distinct threshold t, precision/recall of {score >= t}; AP = sum (R_k - R_{k-1}) P_k."""
    pos = sum(y)
    ap, prev = 0.0, 0.0
    for t in sorted(set(s), reverse=True):
        tp = sum(1 for a, b in zip(y, s) if b >= t and a == 1)
        n = sum(1 for b in s if b >= t)
        r = tp / pos
        ap += (r - prev) * (tp / n)
        prev = r
    return ap


def naive_auc(y, s):
    P = [b for a, b in zip(y, s) if a == 1]
    N = [b for a, b in zip(y, s) if a == 0]
    return sum((1.0 if p > n else 0.5 if p == n else 0.0) for p in P for n in N) / (len(P) * len(N))


class Metrics(unittest.TestCase):
    def test_hand_computed_references(self):
        self.assertAlmostEqual(ev.average_precision([1, 0, 1, 0], [0.9, 0.8, 0.7, 0.6]), 0.5 + 0.5 * 2 / 3)
        self.assertEqual(ev.average_precision([1, 1], [0.5, 0.5]), 1.0)
        self.assertEqual(ev.average_precision([0, 0], [0.1, 0.2]), ev.NOT_ESTIMABLE)
        self.assertEqual(ev.roc_auc([1, 0, 1, 0], [0.9, 0.8, 0.7, 0.6]), 0.75)
        self.assertEqual(ev.roc_auc([1, 0], [0.5, 0.5]), 0.5)
        self.assertEqual(ev.roc_auc([1, 1], [0.1, 0.2]), ev.NOT_ESTIMABLE)
        self.assertEqual(ev.roc_auc([0, 0], [0.1, 0.2]), ev.NOT_ESTIMABLE)

    def test_matches_independent_naive_implementations_on_random_data_with_ties(self):
        rng = random.Random(11)
        for _ in range(150):
            n = rng.randint(2, 40)
            y = [rng.randint(0, 1) for _ in range(n)]
            s = [rng.choice([0.1, 0.2, 0.2, 0.5, 0.7, 0.9, rng.random()]) for _ in range(n)]
            if 0 < sum(y) < n:
                self.assertAlmostEqual(ev.average_precision(y, s), naive_ap(y, s), places=12)
                self.assertAlmostEqual(ev.roc_auc(y, s), naive_auc(y, s), places=12)

    def test_linearithmic_speed_on_a_large_input(self):
        rng = random.Random(1)
        y = [rng.randint(0, 1) for _ in range(200000)]
        s = [rng.random() for _ in y]
        import time
        t = time.perf_counter()
        a, b = ev.average_precision(y, s), ev.roc_auc(y, s)
        self.assertLess(time.perf_counter() - t, 10)
        self.assertTrue(0 < a < 1 and 0.45 < b < 0.55)

    def test_threshold_metrics_and_validation(self):
        m = ev.threshold_metrics([1, 0, 1, 0], [0.9, 0.8, 0.7, 0.6], 0.75)
        self.assertEqual(m["confusion"], {"tp": 1, "fp": 1, "fn": 1, "tn": 1})
        self.assertEqual((m["precision"], m["recall"], m["f1"]), (0.5, 0.5, 0.5))
        z = ev.threshold_metrics([0, 0], [0.1, 0.2], 0.9)
        self.assertEqual((z["precision"], z["recall"], z["f1"]), (ev.NOT_ESTIMABLE,) * 3)
        for bad in (None, "0.5", True, float("nan"), float("inf")):
            with self.assertRaises(ev.Refused):
                ev.threshold_metrics([1, 0], [0.9, 0.1], bad)

    def test_brier_calibration_and_range_validation(self):
        self.assertAlmostEqual(ev.brier([1, 0], [0.8, 0.3]), (0.04 + 0.09) / 2)
        cc = ev.calibration_curve([1, 0, 1, 0], [0.1, 0.1, 0.9, 1.0], 2)
        self.assertEqual((cc[0]["n"], cc[0]["observed_rate"], cc[1]["n"], cc[1]["observed_rate"]), (2, 0.5, 2, 0.5))
        self.assertEqual(ev.calibration_curve([1], [0.9], 4)[0]["mean_predicted"], ev.NOT_ESTIMABLE)
        for bad in (0, True, None, 1.5, -2):
            with self.assertRaises(ev.Refused):
                ev.calibration_curve([1], [0.5], bad)
        for f in (lambda: ev.brier([1], [1.5]), lambda: ev.brier([1], [-0.1]), lambda: ev.calibration_curve([1], [2.0], 3)):
            with self.assertRaises(ev.Refused):
                f()

    def test_malformed_inputs_refused(self):
        for y, s in (([], []), ([1], [0.1, 0.2]), ([2], [0.1]), ([True], [0.1]), ([1], [float("nan")]), ([1], ["a"]), ([1], [True]), ("ab", [1, 2]), ([1], [math.inf])):
            with self.assertRaises(ev.Refused):
                ev.average_precision(y, s)


class MissingPredictions(unittest.TestCase):
    def test_missing_scores_are_refused_by_default_and_never_imputed(self):
        y, s = [1, 0, 1, 0], [0.9, None, 0.7, 0.2]
        for f in (ev.average_precision, ev.roc_auc, ev.brier):
            with self.assertRaises(ev.Refused):
                f(y, s)
        with self.assertRaises(ev.Refused):
            ev.average_precision(y, s, missing="impute")

    def test_drop_policy_reports_coverage_and_scores_only_scored_rows(self):
        y, s = [1, 0, 1, 0], [0.9, None, 0.7, 0.2]
        self.assertAlmostEqual(ev.average_precision(y, s, missing="drop"), ev.average_precision([1, 1, 0], [0.9, 0.7, 0.2]))
        r = ev.full_report(y, s, 0.5, 2, missing="drop")
        self.assertEqual((r["coverage"], r["unscored"], r["n"]), (0.75, 1, 3))

    def test_all_missing_is_not_estimable_not_a_crash(self):
        self.assertEqual(ev.roc_auc([1, 0], [None, None], missing="drop"), ev.NOT_ESTIMABLE)


class ClusteredBootstrap(unittest.TestCase):
    Y = [1, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 0]
    S = [0.9, 0.2, 0.8, 0.4, 0.3, 0.7, 0.1, 0.5, 0.6, 0.35, 0.25, 0.15]
    C = ["L1", "L1", "L2", "L2", "L3", "L3", "L4", "L4", "L5", "L5", "L6", "L6"]

    def test_deterministic_and_reports_clusters(self):
        a = ev.cluster_bootstrap(ev.roc_auc, self.Y, self.S, self.C, 300, 3, 0.05)
        self.assertEqual(a, ev.cluster_bootstrap(ev.roc_auc, self.Y, self.S, self.C, 300, 3, 0.05))
        self.assertEqual((a["clusters"], a["method"]), (6, "learner_clustered_percentile"))
        self.assertLessEqual(a["interval"][0], a["interval"][1])

    def test_whole_learners_are_resampled_together(self):
        seen = []

        def metric(y, s):
            seen.append(list(zip(y, s)))
            return 0.5
        ev.cluster_bootstrap(metric, self.Y, self.S, self.C, 50, 1, 0.05)
        pairs = {c: [(self.Y[i], self.S[i]) for i in range(len(self.C)) if self.C[i] == c] for c in set(self.C)}
        for sample in seen:
            self.assertEqual(len(sample) % 2, 0)
            for k in range(0, len(sample), 2):  # each learner contributes both its rows contiguously
                self.assertIn([sample[k], sample[k + 1]], list(pairs.values()))

    def test_wider_than_row_bootstrap_when_learners_repeat(self):
        rng = random.Random(5)
        y, s, c = [], [], []
        for learner in range(30):
            base = rng.random()
            lab = 1 if rng.random() < 0.4 else 0
            for _ in range(8):
                y.append(lab)
                s.append(min(1, max(0, base * 0.5 + 0.3 * lab + 0.1 * rng.random())))
                c.append(learner)
        cl = ev.cluster_bootstrap(ev.roc_auc, y, s, c, 400, 2, 0.025)["interval"]
        rw = ev.cluster_bootstrap(ev.roc_auc, y, s, list(range(len(y))), 400, 2, 0.025)["interval"]
        self.assertGreater(cl[1] - cl[0], rw[1] - rw[0])  # repeated rows of one learner are not independent

    def test_invalid_parameters_and_non_estimable_resamples(self):
        for kw in (dict(resamples=0), dict(resamples=True), dict(seed=1.5), dict(tail=0.5), dict(tail=0), dict(tail="a")):
            base = dict(resamples=10, seed=1, tail=0.05)
            base.update(kw)
            with self.assertRaises(ev.Refused):
                ev.cluster_bootstrap(ev.roc_auc, self.Y, self.S, self.C, **base)
        with self.assertRaises(ev.Refused):
            ev.cluster_bootstrap(ev.roc_auc, self.Y, self.S, self.C[:-1], 10, 1, 0.05)
        with self.assertRaises(ev.Refused):
            ev.cluster_bootstrap(ev.roc_auc, self.Y, self.S[:-1] + [None], self.C, 10, 1, 0.05)
        out = ev.cluster_bootstrap(ev.roc_auc, [1, 1, 0], [0.9, 0.8, 0.1], ["a", "a", "b"], 60, 1, 0.05)
        self.assertGreater(out["not_estimable_resamples"], 0)
        self.assertEqual(ev.cluster_bootstrap(ev.roc_auc, [1, 1], [0.1, 0.2], ["a", "b"], 10, 1, 0.05)["interval"], ev.NOT_ESTIMABLE)


class Static(unittest.TestCase):
    def test_full_report_labels_scope(self):
        r = ev.full_report([1, 0, 1, 0], [0.9, 0.8, 0.7, 0.6], 0.5, 2)
        self.assertEqual(r["scope"], "SYNTHETIC_OR_RETROSPECTIVE_NOT_PRODUCTION_VALIDATED")

    def test_no_caller_supplied_permission_flag_exists(self):
        src = (ROOT / "pipeline" / "l2" / "training" / "evaluate.py").read_text(encoding="utf-8")
        self.assertNotIn('"may_start"', src)
        self.assertNotIn("import sklearn", src)


if __name__ == "__main__":
    unittest.main()
