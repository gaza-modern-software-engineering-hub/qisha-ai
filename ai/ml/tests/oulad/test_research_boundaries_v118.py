"""v1.18: nested learner-grouped folds, capacity alerting and the protocol freeze. SYNTHETIC only."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "oulad"))
import research_v118 as rv  # noqa: E402

G = ["L%d" % (i % 70) for i in range(200)]
Y = [1 if i % 5 == 0 else 0 for i in range(200)]


class Nested(unittest.TestCase):
    def test_learners_never_cross_outer_or_inner_boundaries(self):
        splits = rv.nested_splits(G, Y, 5, 3, 7)
        self.assertEqual(sorted(i for _tr, te, _p in splits for i in te), list(range(200)))
        for train, test, pairs in splits:
            self.assertFalse({G[i] for i in train} & {G[i] for i in test})
            for a, b in pairs:
                self.assertFalse({G[i] for i in a} & {G[i] for i in b})
                self.assertTrue(set(a) | set(b) <= set(train))
            self.assertEqual(sorted(i for _a, b in pairs for i in b), sorted(train))

    def test_folds_are_deterministic_and_impossible_designs_are_refused(self):
        self.assertEqual(rv.grouped_folds(G, Y, 5, 1), rv.grouped_folds(G, Y, 5, 1))
        with self.assertRaises(rv.Refused):
            rv.grouped_folds(["a", "a", "b"], [1, 0, 0], 3, 1)


class Label(unittest.TestCase):
    def test_a_withdrawal_dated_after_the_presentation_ends_is_not_a_positive(self):
        self.assertEqual([rv.label(u, 268, u is not None) for u in (None, 29, 268, 269, 444)], [0, 1, 1, 0, 0])

    def test_contradictions_and_unknown_horizon_stay_unknown(self):
        self.assertEqual((rv.label(40, 268, False), rv.label(None, 268, True), rv.label(40, None, True)), (None, None, None))


class Budget(unittest.TestCase):
    def test_precision_recall_and_burden_at_a_budget(self):
        r = rv.at_budget([0.9, 0.8, 0.2, 0.1], [1, 0, 1, 0], 0.5)
        self.assertEqual((r["alerts"], r["precision"], r["recall"], r["false_positives"], r["false_negatives"]), (2, 0.5, 0.5, 1.0, 1.0))

    def test_ties_do_not_depend_on_row_order(self):
        a = rv.at_budget([0.5, 0.5, 0.5, 0.5], [1, 0, 0, 0], 0.5)
        b = rv.at_budget([0.5, 0.5, 0.5, 0.5], [0, 0, 0, 1], 0.5)
        self.assertEqual((a, a["precision"]), (b, 0.25))


class Freeze(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        for n in ("protocol.md", "config.json"):
            (self.d / n).write_text(n, encoding="utf-8")
        self.files, self.rec = ["protocol.md", "config.json"], self.d / "freeze.json"

    def test_no_run_without_a_freeze_and_none_after_a_change(self):
        with self.assertRaisesRegex(rv.Refused, "not_frozen"):
            rv.require_frozen(self.d, self.files, self.rec)
        rv.freeze(self.d, self.files, self.rec, "t0")
        self.assertEqual(rv.require_frozen(self.d, self.files, self.rec)["decision"], "PROTOCOL_FROZEN")
        (self.d / "config.json").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(rv.Refused, "changed_after_freeze:config.json"):
            rv.require_frozen(self.d, self.files, self.rec)

    def test_a_freeze_is_never_overwritten(self):
        rv.freeze(self.d, self.files, self.rec, "t0")
        with self.assertRaisesRegex(rv.Refused, "already_frozen"):
            rv.freeze(self.d, self.files, self.rec, "t1")


if __name__ == "__main__":
    unittest.main()
