"""v1.8 executable model pipelines (stdlib reference implementations) on SYNTHETIC data: preprocessing, M0-M5, selection, freeze, holdout route, tracking."""
import math
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import evaluate as ev  # noqa: E402
import gate  # noqa: E402
import models as md  # noqa: E402

SYN = {"evidence": {}, "ctx": {"dataset_id": "SYNTHETIC-TEST", "dataset_version": "t1"}, "request": {"mode": "SYNTHETIC_TEST"}}
FEATS = ["f1", "f2"]
SYNTHETIC_CONFIG = {"M2-logistic": [{"C": 1.0, "class_weight": None}, {"C": 1.0, "class_weight": "balanced"}],
                    "M3-tree": [{"max_depth": 2, "min_leaf": 5, "class_weight": None}, {"max_depth": 3, "min_leaf": 5, "class_weight": "balanced"}],
                    "M4-forest": [{"n_estimators": 15, "max_depth": 3, "min_leaf": 5, "class_weight": None}],
                    "M5-boosting": [{"n_estimators": 20, "max_depth": 2, "learning_rate": 0.3, "min_leaf": 5, "class_weight": None}]}


def make(n_learners=80, per=2, seed=3, informative=True, missing=0.15):
    rng = random.Random(seed)
    rows, y, learners, folds = [], [], [], []
    for L in range(n_learners):
        base = rng.gauss(0, 1)
        for _ in range(per):
            f1 = base + rng.gauss(0, 0.5)
            f2 = rng.gauss(0, 1)
            z = (1.6 * f1 - 0.8) if informative else -0.5
            lab = 1 if rng.random() < 1 / (1 + math.exp(-z)) else 0
            rows.append({"f1": None if rng.random() < missing else round(f1, 4), "f2": round(f2, 4)} if informative else {"f1": 1.0, "f2": 2.0})
            y.append(lab)
            learners.append("L%d" % L)
            folds.append(L % 4)
    return rows, y, learners, folds


class Preprocessing(unittest.TestCase):
    def test_fitted_on_training_rows_only_and_unknown_is_not_zero(self):
        rows = [{"f1": 1.0}, {"f1": 3.0}, {"f1": None}, {"f1": 5.0}]
        pre = md.fit_preprocessor(rows, ["f1"])
        c = pre["columns"][0]
        self.assertEqual((c["median"], c["indicator"], pre["n_fit_rows"]), (3.0, True, 4))
        X = md.transform(pre, [{"f1": None}, {"f1": 0.0}])
        self.assertEqual(X[0][1], 1.0)  # indicator marks the unknown
        self.assertEqual(X[1][1], 0.0)
        self.assertNotEqual(X[0][0], X[1][0])  # unknown (median) differs from a true zero
        before = md.canon(pre)
        md.transform(pre, [{"f1": 1e9}])
        self.assertEqual(md.canon(pre), before)  # transforming new rows never refits

    def test_invalid_values_refused(self):
        for bad in (True, "a", float("nan"), float("inf")):
            with self.assertRaises(md.Refused):
                md.fit_preprocessor([{"f1": bad}], ["f1"])

    def test_imbalance_report(self):
        r = md.imbalance_report([1, 0, 0, 0])
        self.assertEqual((r["positives"], r["prevalence"], r["minority"]), (1, 0.25, "positive"))


class Models(unittest.TestCase):
    def setUp(self):
        rows, self.y, _, _ = make()
        self.pre = md.fit_preprocessor(rows, FEATS)
        self.X = md.transform(self.pre, rows)

    def test_each_model_outputs_probabilities_and_learns_the_signal(self):
        for name, params in (("M2-logistic", SYNTHETIC_CONFIG["M2-logistic"][0]), ("M3-tree", SYNTHETIC_CONFIG["M3-tree"][0]), ("M4-forest", SYNTHETIC_CONFIG["M4-forest"][0]),
                             ("M5-boosting", SYNTHETIC_CONFIG["M5-boosting"][0])):
            m = md.fit_model(name, self.X, self.y, params, 7)
            p = md.predict_proba(m, self.X)
            self.assertTrue(all(0 <= v <= 1 for v in p), name)
            self.assertGreater(ev.roc_auc(self.y, p), 0.7, name)

    def test_determinism_and_seed_dependence(self):
        a = md.fit_model("M4-forest", self.X, self.y, SYNTHETIC_CONFIG["M4-forest"][0], 7)
        b = md.fit_model("M4-forest", self.X, self.y, SYNTHETIC_CONFIG["M4-forest"][0], 7)
        c = md.fit_model("M4-forest", self.X, self.y, SYNTHETIC_CONFIG["M4-forest"][0], 8)
        self.assertEqual(md.canon(a), md.canon(b))
        self.assertNotEqual(md.canon(a), md.canon(c))

    def test_class_weight_balanced_raises_minority_scores(self):
        un = md.fit_model("M2-logistic", self.X, self.y, {"C": 1.0, "class_weight": None}, 1)
        bal = md.fit_model("M2-logistic", self.X, self.y, {"C": 1.0, "class_weight": "balanced"}, 1)
        pos = sum(self.y) / len(self.y)
        if pos < 0.5:
            self.assertGreater(sum(md.predict_proba(bal, self.X)) / len(self.X), sum(md.predict_proba(un, self.X)) / len(self.X))

    def test_invalid_parameters_refused(self):
        for f in (lambda: md.fit_model("M2-logistic", self.X, self.y, {"C": 0, "class_weight": None}, 1),
                  lambda: md.fit_model("M3-tree", self.X, self.y, {"max_depth": 0, "min_leaf": 1, "class_weight": None}, 1),
                  lambda: md.fit_model("M4-forest", self.X, self.y, {"n_estimators": 0, "max_depth": 2, "min_leaf": 1, "class_weight": None}, 1),
                  lambda: md.fit_model("M5-boosting", self.X, self.y, {"n_estimators": 3, "max_depth": 2, "learning_rate": 2, "min_leaf": 1, "class_weight": None}, 1),
                  lambda: md.fit_model("M2-logistic", self.X, self.y, {"C": 1, "class_weight": "weird"}, 1),
                  lambda: md.fit_model("M9", self.X, self.y, {}, 1)):
            with self.assertRaises(md.Refused):
                f()

    def test_platt_calibration_repairs_a_miscalibrated_score_and_threshold_policy_is_explicit(self):
        rng = random.Random(2)
        y = [1 if rng.random() < 0.3 else 0 for _ in range(600)]
        raw = [min(0.999, max(0.001, 0.9 if v else 0.6)) if rng.random() < 0.8 else 0.7 for v in y]  # informative but overconfident
        cal = md.fit_platt(raw, y)
        self.assertLess(ev.brier(y, md.apply_calibration(cal, raw)), ev.brier(y, raw))
        with self.assertRaises(md.Refused):
            md.fit_platt(raw, [0] * len(raw))
        t = md.choose_threshold(y, raw, "max_f1_on_development_oof")
        self.assertIn(t["threshold"], raw)
        for bad in ("max_recall", None):
            with self.assertRaises(md.Refused):
                md.choose_threshold(y, raw, bad)
        with self.assertRaises(md.Refused):
            md.choose_threshold([0, 0], [0.1, 0.2], "max_f1_on_development_oof")


class Development(unittest.TestCase):
    def setUp(self):
        self.rows, self.y, self.L, self.F = make()

    def dev(self, **kw):
        a = dict(rows=self.rows, y=self.y, learners=self.L, fold_ids=self.F, features=FEATS, grid=SYNTHETIC_CONFIG,
                 rule={"feature": "f1", "op": ">=", "value": 0.5}, calibration="platt", threshold_policy="max_f1_on_development_oof", seed=5, run=SYN)
        a.update(kw)
        return md.develop(**a)

    def test_comparison_selects_only_by_the_declared_rule_and_beats_prevalence(self):
        out = self.dev()
        names = [r["model"] for r in out["results"]]
        self.assertEqual(names[:2], ["M0-prevalence", "M1-rule"])
        self.assertEqual(out["authorization"]["scope"], "SYNTHETIC_TEST_EVIDENCE")
        sel = out["selected"]
        self.assertIsNotNone(sel)
        self.assertGreater(sel["dev_oof_ap"], out["results"][0]["ap"])
        self.assertNotIn("holdout", md.canon(out).lower().replace("holdout_not", ""))
        self.assertTrue(all("oof" not in r for r in out["results"]))

    def test_no_model_is_selected_when_nothing_beats_the_baseline(self):
        rows, y, L, F = make(informative=False)
        out = self.dev(rows=rows, y=y, learners=L, fold_ids=F)
        self.assertIsNone(out["selected"])
        self.assertIn("NO_MODEL_SELECTED", out["note"])

    def test_missing_rule_predictions_are_unscored_not_zero(self):
        out = self.dev()
        m1 = [r for r in out["results"] if r["model"] == "M1-rule"][0]
        self.assertNotEqual(m1["ap"], 0)

    def test_authorization_is_required_to_develop(self):
        for bad in (None, {"stage": "S7_DEVELOPMENT_TRAINING", "may_start": True}, dict(SYN, request={"mode": "RESEARCH"})):
            with self.assertRaises(ev.Refused):
                self.dev(run=bad)

    def test_fold_and_length_validation(self):
        for kw in (dict(fold_ids=[0] * len(self.y)), dict(y=self.y[:-1]), dict(calibration="isotonic")):
            with self.assertRaises(md.Refused):
                self.dev(**kw)

    def test_experiment_log_is_hash_chained_and_tamper_evident(self):
        d = tempfile.mkdtemp(prefix="qtrk")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "runs.jsonl")
        tr = md.Tracker(path)
        self.dev(tracker=tr)
        self.assertTrue(md.verify_log(path))
        text = Path(path).read_text(encoding="utf-8")
        self.assertNotIn("L1", text.replace("M1-rule", ""))  # no learner ids
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.replace('"seed":5', '"seed":6', 1))
        self.assertFalse(md.verify_log(path))
        with self.assertRaises(md.Refused):
            md.Tracker(path)  # never overwrites an existing log

    def test_serialization_is_deterministic_and_carries_provenance(self):
        sel = self.dev()["selected"]
        a = md.serialize(sel, {"dataset_manifest_sha256": "a" * 64, "protocol_sha256": "b" * 64, "scope": "SYNTHETIC_TEST_EVIDENCE"})
        b = md.serialize(self.dev()["selected"], {"dataset_manifest_sha256": "a" * 64, "protocol_sha256": "b" * 64, "scope": "SYNTHETIC_TEST_EVIDENCE"})
        self.assertEqual(a, b)
        self.assertIn(b"SYNTHETIC_TEST_EVIDENCE", a[0])


class FrozenHoldoutRoute(unittest.TestCase):
    def test_freeze_then_evaluate_with_no_tuning_and_tamper_refusal(self):
        rows, y, L, F = make()
        sel = md.develop(rows, y, L, F, FEATS, SYNTHETIC_CONFIG, None, "platt", "max_f1_on_development_oof", 5, SYN)["selected"]
        fr = md.freeze(sel, "c" * 64, "2027-01-02", "d" * 64)
        hrows, hy, hl, _ = make(seed=99)
        rep = md.evaluate_frozen(fr, hrows, hy, hl, SYN, 5, 100, 4, 0.05)
        self.assertEqual(rep["selection_sha256"], fr["selection_sha256"])
        self.assertEqual(rep["authorization"]["scope"], "SYNTHETIC_TEST_EVIDENCE")
        self.assertEqual(rep["ap_interval"]["method"], "learner_clustered_percentile")
        self.assertEqual(rep["at_threshold"]["threshold"], sel["threshold"]["threshold"])  # the frozen threshold, not re-tuned
        bad = dict(fr, body=dict(fr["body"], threshold={"policy": "x", "threshold": 0.01}))
        with self.assertRaises(md.Refused):
            md.evaluate_frozen(bad, hrows, hy, hl, SYN, 5, 100, 4, 0.05)
        with self.assertRaises(md.Refused):
            md.evaluate_frozen(fr, hrows, hy, hl, dict(SYN, request={"mode": "RESEARCH"}), 5, 100, 4, 0.05)  # research mode without evidence

    def test_freeze_input_validation(self):
        for a in (None, {}, ):
            with self.assertRaises(md.Refused):
                md.freeze(a, "c" * 64, "2027-01-02", "d" * 64)


if __name__ == "__main__":
    unittest.main()
