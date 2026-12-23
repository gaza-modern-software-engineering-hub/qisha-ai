"""v1.7 disclosure safety: complementary suppression, reconstruction attacks, premature-holdout access and report separation (SYNTHETIC)."""
import itertools
import json
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FULL, SUPPORT, ad, ms, run, run_full, season, synthetic, wf  # noqa: E402
import eda  # noqa: E402

S = eda.SUPPRESSED


def attack(cells, pub, relations):
    """Independent attacker (different algorithm from eda.determined): backtracking enumeration of integer assignments of the suppressed cells in
    [0, max cell] consistent with every relation and the published values; returns the suppressed cells with the SAME value in all solutions."""
    sup = sorted(n for n, v in pub.items() if v == S)
    if not sup:
        return set()
    top = max(cells.values())
    known = {n: v for n, v in pub.items() if v != S}
    sols = []

    def ok(val):
        for t, parts in relations:
            names = [t] + list(parts)
            if all(n in val for n in names) and val[t] != sum(val[p] for p in parts):
                return False
        return True

    def rec(i, val):
        if len(sols) > 5000:
            return
        if i == len(sup):
            sols.append(tuple(val[n] for n in sup))
            return
        for x in range(top + 1):
            val[sup[i]] = x
            if ok(val):
                rec(i + 1, val)
        del val[sup[i]]
    rec(0, dict(known))
    return {n for i, n in enumerate(sup) if len({c[i] for c in sols}) == 1}


class Publish(unittest.TestCase):
    def test_single_small_cell_forces_a_complementary_suppression(self):
        cells = {"n": 12, "pos": 2, "neg": 10}
        pub = eda.publish(cells, [("n", ["pos", "neg"])], 5)
        self.assertEqual(pub["pos"], S)
        self.assertEqual(pub["neg"], S)  # n - pos would otherwise reveal it
        self.assertEqual(pub["n"], 12)

    def test_zero_and_large_cells_are_kept(self):
        pub = eda.publish({"n": 20, "pos": 0, "neg": 20}, [("n", ["pos", "neg"])], 5)
        self.assertEqual(pub, {"n": 20, "neg": 20, "pos": 0})

    def test_totals_ratios_and_denominators_cannot_reconstruct_a_suppressed_cell(self):
        rng = random.Random(7)
        for _ in range(60):
            a, b, c = rng.randint(0, 9), rng.randint(0, 9), rng.randint(0, 9)
            cells = {"n": a + b + c, "a": a, "b": b, "c": c, "ab": a + b}
            rel = [("n", ["a", "b", "c"]), ("ab", ["a", "b"]), ("n", ["ab", "c"])]
            pub = eda.publish(cells, rel, 4)
            with self.subTest(cells=cells):
                self.assertEqual(attack(cells, pub, rel), set(), (cells, pub))
                self.assertEqual(eda.determined(cells, {n for n, v in pub.items() if v == S}, rel), set())

    def test_nested_tables_sharing_a_total_cannot_be_differenced(self):
        cells = {"all": 11, "s1": 2, "s2": 9, "lab": 9, "p": 6, "q": 3, "folds": 9, "f0": 5, "f1": 4}
        rel = [("all", ["s1", "s2"]), ("lab", ["p", "q"]), ("lab", ["folds"]), ("folds", ["f0", "f1"]), ("all", ["lab", "s1"])]
        pub = eda.publish(cells, rel, 3)
        self.assertEqual(attack(cells, pub, rel), set())
        self.assertIn(S, pub.values())

    def test_inconsistent_relations_are_rejected_not_published(self):
        with self.assertRaises(ValueError):
            eda.publish({"n": 5, "a": 1, "b": 1}, [("n", ["a", "b"])], 2)
        with self.assertRaises(ValueError):
            eda.publish({"n": 2, "a": 1}, [("n", ["a", "zz"])], 2)
        for bad in (0, -1, True, None, 1.5):
            with self.assertRaises(ValueError):
                eda.publish({"n": 1}, [], bad)


class Reports(unittest.TestCase):
    def setUp(self):
        self.d, self.r = run_full(self, min_cell=3)
        self.m = self.r["design"]

    def test_reports_are_built_from_development_rows_only(self):
        hold = {k for k in self.m["holdout_enrollments"]}
        rows = [r for r in self.r["rows"] if r["enrollment_key"] in hold]
        self.assertTrue(rows)
        snap = self.r["snapshot"]
        with self.assertRaises(eda.Refused):
            eda.quality_inspection(snap, rows, season.OULAD_FEATURES, 3, self.m["dev_presentation"])
        with self.assertRaises(eda.Refused):
            eda.development_eda(snap, rows, season.OULAD_FEATURES, 3, self.m["dev_presentation"], {}, ("ELIGIBLE_POSITIVE",))
        mixed = [r for r in self.r["rows"]]
        with self.assertRaises(eda.Refused):
            eda.quality_inspection(snap, mixed, season.OULAD_FEATURES, 3, self.m["dev_presentation"])

    def test_fold_keys_outside_development_rows_are_refused(self):
        dev = [r for r in self.r["rows"] if r["enrollment_key"] in set(self.m["dev_enrollments"])]
        with self.assertRaises(eda.Refused):
            eda.development_eda(self.r["snapshot"], dev, season.OULAD_FEATURES, 3, self.m["dev_presentation"],
                                {"0": [self.m["holdout_enrollments"][0]]}, ("ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE"))

    def test_shareable_files_carry_no_holdout_labels_counts_or_membership(self):
        files = {p.name: p.read_text(encoding="utf-8") for p in self.r["dir"].iterdir()}
        shareable = {n: t for n, t in files.items() if "RESTRICTED" not in n}
        summary = json.loads(shareable["design-manifest.json"])
        self.assertEqual(set(summary["holdout"]), {"membership_sha256", "labels_distributions_performance"})
        self.assertEqual(summary["holdout"]["labels_distributions_performance"], "WITHHELD_UNTIL_PROTOCOL_PERMITS")
        for banned in ("purged", "unassigned", "holdout_enrollments", "dev_enrollments", "AAA.", "learner"):
            self.assertFalse([n for n, t in shareable.items() if banned in t], banned)
        rec = json.loads(shareable["workflow-record.json"])
        self.assertEqual((rec["holdout_support_verification"], rec["holdout_distributions_labels_performance"]), ("NOT_RUN", "WITHHELD"))
        self.assertNotIn("holdout-support.RESTRICTED.json", files)

    def test_no_report_mentions_the_holdout_presentation_value_distributions(self):
        for name in ("eda-quality.json", "eda-development.json"):
            text = (self.r["dir"] / name).read_text(encoding="utf-8")
            self.assertNotIn(self.m["holdout_presentation"], text)
            self.assertIn("development_rows_only", text)

    def test_published_reports_resist_reconstruction_of_suppressed_cells(self):
        dev = [r for r in self.r["rows"] if r["enrollment_key"] in set(self.m["dev_enrollments"])]
        for mc in (2, 4, 6, 9):
            cells, rel = eda.development_cells(self.r["snapshot"], dev, season.OULAD_FEATURES, self.m["dev_presentation"], self.m["folds"], tuple(season.STATE_LABEL))
            pub = eda.publish(cells, rel, mc)
            sup = {n for n, v in pub.items() if v == S}
            with self.subTest(min_cell=mc, suppressed=len(sup)):
                self.assertEqual(eda.determined(cells, sup, rel), set())
                small = [n for n, v in cells.items() if 0 < v < mc]
                self.assertTrue(all(n in sup for n in small))

    def test_ratio_is_hidden_unless_numerator_and_denominator_are_published(self):
        dev = [r for r in self.r["rows"] if r["enrollment_key"] in set(self.m["dev_enrollments"])]
        big = eda.development_eda(self.r["snapshot"], dev, season.OULAD_FEATURES, 1, self.m["dev_presentation"], self.m["folds"], tuple(season.STATE_LABEL))
        self.assertRegex(big["prevalence"], r"^\d+/\d+$")
        huge = eda.development_eda(self.r["snapshot"], dev, season.OULAD_FEATURES, 10 ** 6, self.m["dev_presentation"], self.m["folds"], tuple(season.STATE_LABEL))
        self.assertEqual(huge["prevalence"], S)
        self.assertTrue(all(f["prevalence"] == S for f in huge["folds"].values()))

    def test_integrity_summary_hides_small_anomaly_counts(self):
        rep = dict(self.r["integrity"], orphans=dict(self.r["integrity"]["orphans"], studentVle_site=2))
        out = wf.integrity_summary(rep, 5)
        self.assertEqual(out["counts"]["orphans:studentVle_site"], S)
        self.assertNotIn("<ML_LOCAL>", json.dumps(out))


class HoldoutAccess(unittest.TestCase):
    def test_workflow_runs_the_holdout_support_check_only_with_a_valid_declaration(self):
        sup = dict(SUPPORT, min_holdout_positives=1, min_holdout_negatives=1)
        decl = season.make_holdout_declaration("analyst-A", "controller-B", sup)
        d, r = run_full(self, min_cell=3, support=sup, holdout_declaration=decl)
        self.assertEqual(set(r["holdout_support"]), {"declaration_sha256", "holdout_min_positives_met", "holdout_min_negatives_met"})
        self.assertTrue((r["dir"] / "holdout-support.RESTRICTED.json").exists())
        self.assertEqual(r["record"]["holdout_support_verification"], "RESTRICTED_RECORDED")
        with self.assertRaises(wf.Refused) as cm:
            run_full(self, min_cell=3, support=sup, holdout_declaration=season.make_holdout_declaration("same", "same", sup))
        self.assertEqual(str(cm.exception), "holdout_support_declaration_not_independently_controlled")

    def test_design_summary_is_the_only_design_view_and_has_no_holdout_label_fields(self):
        d, r = run_full(self, min_cell=3)
        text = json.dumps(wf.design_summary(r["design"], 3))
        self.assertNotIn('"positives"', text.split('"holdout"')[1].split("}")[0])


if __name__ == "__main__":
    unittest.main()
