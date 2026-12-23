"""ML-060-A: reference metric definitions on hand-checkable synthetic cases (definitions only; no model, no data)."""
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "evaluation"))
import metrics_reference as m  # noqa: E402


class Definitions(unittest.TestCase):
    def test_average_precision_documented_examples(self):
        # y=[0,0,1,1], s=[.1,.4,.35,.8]: published library documentation example, AP = 5/6 (0.83) and ROC-AUC = 3/4
        y, s = [0, 0, 1, 1], ["1/10", "2/5", "7/20", "4/5"]
        self.assertEqual(m.average_precision(y, s), F(5, 6))
        self.assertEqual(m.roc_auc(y, s), F(3, 4))
        self.assertEqual(m.average_precision([1, 0, 1, 0], ["9/10", "4/5", "7/10", "1/10"]), F(5, 6))
        self.assertEqual(m.average_precision([1, 1, 0, 0], [4, 3, 2, 1]), 1)  # perfect ranking
        self.assertEqual(m.average_precision([0, 0, 1, 1], [4, 3, 2, 1]), F(1, 2) * F(1, 3) + F(1, 2) * F(1, 2))  # 1/6 + 1/4 = 5/12

    def test_ties_form_one_threshold_and_count_half_in_auc(self):
        y, s = [1, 0, 1, 0], [1, 1, 1, 1]
        self.assertEqual(m.average_precision(y, s), F(1, 2))  # one threshold: precision = prevalence, recall jumps 0 -> 1
        self.assertEqual(m.roc_auc(y, s), F(1, 2))
        self.assertEqual(m.roc_auc([1, 0], [2, 1]), 1)
        self.assertEqual(m.roc_auc([0, 1], [2, 1]), 0)

    def test_brier_documented_example_and_range_checks(self):
        self.assertEqual(m.brier([0, 1, 1, 0], ["1/10", "9/10", "4/5", "3/10"]), F(3, 80))  # 0.0375, library documentation example
        self.assertEqual(m.brier([1, 0], [1, 0]), 0)
        self.assertEqual(m.brier([1, 0], [0, 1]), 1)
        with self.assertRaises(m.Refused):
            m.brier([1], ["3/2"])

    def test_confusion_precision_recall_f1(self):
        y, pr = [1, 1, 0, 0, 1, 0], [1, 0, 1, 0, 1, 0]
        self.assertEqual(m.confusion(y, pr), {"tp": 2, "fp": 1, "fn": 1, "tn": 2})
        r = m.precision_recall_f1(y, pr)
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (F(2, 3), F(2, 3), F(2, 3)))
        self.assertEqual(m.prevalence(y), F(1, 2))

    def test_non_estimable_cases_are_reported_not_invented(self):
        self.assertEqual(m.average_precision([0, 0], [1, 2]), m.NOT_ESTIMABLE)
        self.assertEqual(m.roc_auc([1, 1], [1, 2]), m.NOT_ESTIMABLE)  # single class
        self.assertEqual(m.roc_auc([0, 0], [1, 2]), m.NOT_ESTIMABLE)
        r = m.precision_recall_f1([1, 1, 0], [0, 0, 0])
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (m.NOT_ESTIMABLE, F(0), m.NOT_ESTIMABLE))
        r = m.precision_recall_f1([0, 0], [1, 0])
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (F(0), m.NOT_ESTIMABLE, m.NOT_ESTIMABLE))
        self.assertEqual(m.precision_recall_f1([1, 0], [0, 1])["f1"], 0)

    def test_inputs_are_strict(self):
        for bad in (([1.0], [1]), ([True], [1]), (["1"], [1]), ([2], [1]), ([], []), ([1], [0.5]), ([1], [True]), ([1, 0], [1]), ([1], [None]), ([1], ["x"])):
            with self.subTest(bad):
                with self.assertRaises(m.Refused):
                    m.average_precision(*bad)

    def test_calibration_table_needs_explicit_bins_and_support(self):
        y, p = [0, 0, 1, 1, 1], ["1/10", "3/10", "6/10", "9/10", "1"]
        t = m.calibration_table(y, p, [0, "1/2", 1], 2)
        self.assertEqual([r["n"] for r in t], [2, 3])
        self.assertEqual(t[0]["mean_pred"], "1/5")
        self.assertEqual(t[0]["observed_rate"], "0")
        self.assertEqual(t[1]["observed_rate"], "1")
        self.assertEqual([r["support"] for r in t], ["SUPPORTED", "SUPPORTED"])
        self.assertEqual([r["support"] for r in m.calibration_table(y, p, [0, "1/2", 1], 3)], ["INSUFFICIENT", "SUPPORTED"])
        for bad in ([0, 1, 1], [0.0, 1], [0, "1/2"], [1, 0], [0], [0, "1/2", "1/2", 1]):
            with self.assertRaises(m.Refused):
                m.calibration_table(y, p, bad, 1)
        for bad in (None, 0, True):
            with self.assertRaises(m.Refused):
                m.calibration_table(y, p, [0, 1], bad)


class Protocolish(unittest.TestCase):
    def test_same_cohort_required_across_models(self):
        self.assertTrue(m.same_cohort({"A": ["a", "b"], "B": ["b", "a"]}))
        for bad in ({"A": ["a", "b"], "B": ["a"]}, {"A": ["a", "b"], "B": ["a", "c"]}, {"A": ["a", "a"], "B": ["a", "a"]}, {"A": ["a"]}, None):
            with self.assertRaises(m.Refused):
                m.same_cohort(bad)

    def test_summary_withholds_metrics_when_support_is_below_the_caller_limits(self):
        y, s = [1, 0, 0, 0], [4, 3, 2, 1]
        pred, prob = [1, 0, 0, 0], ["9/10", "1/5", "1/10", "1/20"]
        low = m.summarize(y, s, pred, prob, [0, "1/2", 1], 1, min_positive=2, min_negative=2)
        self.assertFalse(low["support_sufficient"])
        for k in ("precision", "recall", "f1", "average_precision", "roc_auc"):
            self.assertEqual(low[k], m.NOT_ESTIMABLE)
        self.assertEqual(low["confusion"], {"tp": 1, "fp": 0, "fn": 0, "tn": 3})  # counts are still reported honestly
        ok = m.summarize(y, s, pred, prob, [0, "1/2", 1], 1, min_positive=1, min_negative=1)
        self.assertEqual((ok["average_precision"], ok["roc_auc"], ok["precision"]), ("1", "1", "1"))
        for bad in ((0, 1), (True, 1), (1, None)):
            with self.assertRaises(m.Refused):
                m.summarize(y, s, pred, prob, [0, 1], 1, *bad)

    def test_uncertainty_requires_clusters(self):
        rows = [{"learner": "L1"}, {"learner": "L1"}, {"learner": "L2"}]
        self.assertEqual(m.cluster_ids_valid(rows, "learner"), {"L1": 2, "L2": 1})
        for bad in ([{"learner": "L1"}], [{"learner": "L1"}, {}], [{"learner": ""}, {"learner": "L2"}], [{"learner": 5}, {"learner": "L2"}]):
            with self.assertRaises(m.Refused):
                m.cluster_ids_valid(bad, "learner")


if __name__ == "__main__":
    unittest.main()
