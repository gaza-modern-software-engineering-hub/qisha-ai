"""v1.6 OULAD season design: two temporal presentations only; learner-group isolation; support, learner isolation and maturity enforced."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SUPPORT, season  # noqa: E402

CAL = {"2013B": {"origin": 0, "horizon_day": 240, "label_available_day": 240}, "2014B": {"origin": 365, "horizon_day": 240, "label_available_day": 240},
       "2013J": {"origin": 243, "horizon_day": 260, "label_available_day": 260}, "2014J": {"origin": 608, "horizon_day": 260, "label_available_day": 260}}


def rows(n_dev=40, n_hold=30, shared=0):
    out = []
    for i in range(n_dev):
        pos = i % 4 == 0
        out.append({"enrollment_key": "d%d" % i, "learner_key": "L%d" % i, "presentation_key": "2013B",
                    "state": "ELIGIBLE_POSITIVE" if pos else "ELIGIBLE_NEGATIVE", "label": 1 if pos else 0, "label_available_day": 240})
    for i in range(n_hold):
        pos = i % 3 == 0
        out.append({"enrollment_key": "h%d" % i, "learner_key": ("L%d" % i) if i < shared else "H%d" % i, "presentation_key": "2014B",
                    "state": "ELIGIBLE_POSITIVE" if pos else "ELIGIBLE_NEGATIVE", "label": 1 if pos else 0, "label_available_day": 240})
    return out


def vd_of(rs=None, k=3, seed=5):
    rs = rs or rows()
    return season.validate_design(season.design(rs, CAL, "B", k, seed), rs, CAL, "B", k, seed)


TL = {"fit_day": 250, "lock_day": 300, "eval_day": 700}
MODEL_CONFIG = {"candidate_grid": {"M2-logistic": [{"C": 1.0, "class_weight": None}, {"C": 1.0, "class_weight": "balanced"}],
                                   "M3-tree": [{"max_depth": 2, "min_leaf": 5, "class_weight": "balanced"}]},  # SYNTHETIC_CONFIG
                "rule": {"feature": "F-T01-ACT-DAYS", "op": "<=", "value": 3}, "calibration": "platt", "threshold_rule": "max_f1_on_development_oof",
                "bootstrap": {"dev_resamples": 40, "dev_tail": 0.05, "eval_resamples": 60, "eval_tail": 0.05, "eval_bins": 5, "seed": 4},
                "comparison_criteria": "highest_dev_oof_ap_with_clustered_interval_above_prevalence"}


def protocol(vd, **kw):
    p = {"mode": "retrospective_portability", "season": "B", "hypothesis_id": "H-OULAD-B", "baseline_id": "M0-prevalence", "metrics": ["average_precision", "brier"],
         "threshold_policy": "fixed_on_validation_fold_before_lock", "calibration_set": "validation_fold", "selection_set": "validation_fold",
         "feature_allowlist": list(season.OULAD_FEATURES), "excluded_features": list(season.OULAD_EXCLUDED), "seed": 5, "timeline": dict(TL),
         "design_sha256": vd.manifest["design_sha256"], "support": dict(SUPPORT, min_fold_positives=1, min_fold_negatives=2, min_dev_positives=5, min_dev_negatives=5,
                                                                     min_holdout_positives=5, min_holdout_negatives=5),
         "availability_policy_sha256": "a" * 64, "stopping_rules": ["stop_if_support_not_met"], "model_config": copy.deepcopy(MODEL_CONFIG)}
    p.update(kw)
    return p


class Design(unittest.TestCase):
    def test_two_presentations_only_and_deterministic(self):
        m = season.design(rows(), CAL, "B", 3, 5)
        self.assertEqual((m["dev_presentation"], m["holdout_presentation"], m["independent_temporal_presentations"]), ("2013B", "2014B", 2))
        self.assertEqual(m, season.design(list(reversed(rows())), CAL, "B", 3, 5))
        self.assertEqual(len(m["dev_enrollments"]) + len(m["purged"]), 40)
        self.assertNotIn("test", m)
        self.assertNotIn("dev_roles", m)

    def test_other_presentations_or_seasons_are_refused(self):
        r = rows()
        r.append(dict(r[0], enrollment_key="x", learner_key="Lx", presentation_key="2013J"))
        with self.assertRaises(season.Refused):
            season.design(r, CAL, "B", 3, 5)
        for bad in ("X", "BJ", None):
            with self.assertRaises(season.Refused):
                season.design(rows(), CAL, bad, 3, 5)
        with self.assertRaises(season.Refused):
            season.design(rows(), {k: v for k, v in CAL.items() if k != "2014B"}, "B", 3, 5)

    def test_learner_isolation_inside_development_and_against_the_holdout(self):
        rs = rows(shared=6)  # six learners also appear in the 2014 holdout
        m = season.design(rs, CAL, "B", 3, 5)
        self.assertEqual({p["enrollment_key"] for p in m["purged"]}, {"d%d" % i for i in range(6)})
        seen = {}
        for f, keys in m["folds"].items():
            for k in keys:
                lk = next(r["learner_key"] for r in rs if r["enrollment_key"] == k)
                self.assertEqual(seen.setdefault(lk, f), f)
        self.assertFalse(set(m["dev_enrollments"]) & set(m["holdout_enrollments"]))
        dev_l = {r["learner_key"] for r in rs if r["enrollment_key"] in m["dev_enrollments"]}
        hold_l = {r["learner_key"] for r in rs if r["enrollment_key"] in m["holdout_enrollments"]}
        self.assertFalse(dev_l & hold_l)

    def test_a_learner_with_two_dev_enrollments_stays_in_one_fold(self):
        rs = rows()
        rs.append(dict(rs[0], enrollment_key="dup"))  # same learner, second enrollment
        m = season.design(rs, CAL, "B", 4, 9)
        where = [f for f, keys in m["folds"].items() if "d0" in keys or "dup" in keys]
        self.assertEqual(len(where), 1)

    def test_calendar_order_and_maturity_must_be_established(self):
        for bad in (dict(CAL, **{"2014B": dict(CAL["2014B"], origin=0)}), dict(CAL, **{"2014B": dict(CAL["2014B"], label_available_day=100)}),
                    dict(CAL, **{"2014B": {"origin": 365, "horizon_day": 240}})):
            with self.assertRaises(season.Refused):
                season.design(rows(), bad, "B", 3, 5)
        r = rows()
        r[0]["label_available_day"] = 500
        with self.assertRaises(season.Refused):
            season.design(r, CAL, "B", 3, 5)
        vd = vd_of()
        with self.assertRaises(season.Refused):
            season.check_timeline(vd.calendar, vd.manifest, dict(TL, eval_day=500))  # holdout labels (365+240) not yet available
        with self.assertRaises(season.Refused):
            season.check_timeline(vd.calendar, vd.manifest, dict(TL, lock_day=400))  # lock after the holdout origin
        with self.assertRaises(season.Refused):
            season.check_timeline(vd.calendar, vd.manifest, dict(TL, fit_day=200))  # development labels not yet available
        self.assertTrue(season.check_timeline(vd.calendar, vd.manifest, TL))


class Support(unittest.TestCase):
    def test_support_limits_must_be_set_and_met(self):
        m = vd_of().manifest
        for bad in (None, {}, dict(SUPPORT, min_dev_positives=0), {k: v for k, v in SUPPORT.items() if k != "min_holdout_positives"}):
            with self.assertRaises(season.Refused) as cm:
                season.check_support(m, bad)
            self.assertEqual(str(cm.exception), "support_limits_not_set")
        with self.assertRaises(season.Refused):
            season.check_support(m, dict(SUPPORT, min_dev_positives=500))
        with self.assertRaises(season.Refused):
            season.check_support(m, dict(SUPPORT, min_fold_positives=50))
        self.assertTrue(season.check_support(m, dict(SUPPORT, min_fold_negatives=2, min_holdout_negatives=500)))  # holdout is NOT read by check_support


class HoldoutSupport(unittest.TestCase):
    def setUp(self):
        self.m = vd_of().manifest
        self.sup = dict(SUPPORT, min_holdout_positives=5, min_holdout_negatives=5)
        self.decl = season.make_holdout_declaration("analyst-A", "controller-B", self.sup)

    def test_only_two_predeclared_booleans_are_returned(self):
        out = season.verify_holdout_support(self.m, self.sup, self.decl)
        self.assertEqual(set(out), {"declaration_sha256", "holdout_min_positives_met", "holdout_min_negatives_met"})
        self.assertEqual((out["holdout_min_positives_met"], out["holdout_min_negatives_met"]), (True, True))
        text = repr(out)
        self.assertFalse([k for k in self.m["holdout_enrollments"] if k in text])

    def test_unmet_limits_are_reported_as_false_not_as_counts(self):
        sup = dict(self.sup, min_holdout_negatives=500)
        out = season.verify_holdout_support(self.m, sup, season.make_holdout_declaration("analyst-A", "controller-B", sup))
        self.assertEqual((out["holdout_min_positives_met"], out["holdout_min_negatives_met"]), (True, False))

    def test_declaration_must_be_present_independent_predeclared_and_untampered(self):
        for bad, why in ((None, "holdout_support_declaration_required"), ({}, "holdout_support_declaration_required"),
                         (dict(self.decl, purpose="evaluation"), "holdout_support_declaration_scope_invalid"),
                         (dict(self.decl, output_fields=["holdout_positive_count"]), "holdout_support_declaration_scope_invalid"),
                         (season.make_holdout_declaration("same", "same", self.sup), "holdout_support_declaration_not_independently_controlled"),
                         (season.make_holdout_declaration("TO_BE_SET_BY_OWNER", "c", self.sup), "holdout_support_declaration_party_not_named"),
                         (season.make_holdout_declaration("a", "", self.sup), "holdout_support_declaration_party_not_named"),
                         (season.make_holdout_declaration("a", "c", dict(self.sup, min_holdout_positives=1)), "holdout_support_limits_not_predeclared"),
                         (dict(self.decl, analyst="other"), "holdout_support_declaration_hash_mismatch")):
            with self.subTest(why):
                with self.assertRaises(season.Refused) as cm:
                    season.verify_holdout_support(self.m, self.sup, bad)
                self.assertEqual(str(cm.exception), why)


class UsageAndLock(unittest.TestCase):
    def setUp(self):
        self.vd = vd_of()
        self.m = self.vd.manifest

    def test_usage_rules(self):
        val = set(self.m["folds"]["1"])
        train = set(self.m["dev_enrollments"]) - val
        hold = set(self.m["holdout_enrollments"])
        self.assertTrue(season.check_usage(self.vd, "fit", train, validation_fold=1))
        for purpose in ("calibration", "selection", "threshold"):
            self.assertTrue(season.check_usage(self.vd, purpose, val, validation_fold=1))
        self.assertTrue(season.check_usage(self.vd, "scoring", hold))
        for purpose, keys in (("fit", val), ("fit", hold), ("calibration", train), ("selection", hold), ("threshold", hold), ("scoring", val), ("scoring", train | val)):
            with self.subTest(purpose):
                with self.assertRaises(season.Refused):
                    season.check_usage(self.vd, purpose, keys, validation_fold=1)
        with self.assertRaises(season.Refused):
            season.check_usage(self.vd, "fit", train)  # fold required
        with self.assertRaises(season.Refused):
            season.check_usage(self.vd, "evaluate", hold)

    def test_immutability_and_tamper_detection(self):
        self.vd.manifest["holdout_enrollments"].append("zz")
        self.assertNotIn("zz", self.vd.manifest["holdout_enrollments"])
        with self.assertRaises(season.Refused):
            self.vd.x = 1
        object.__setattr__(self.vd, "_sets", dict(self.vd._sets, holdout=self.vd._sets["holdout"] | {"d0"}))
        with self.assertRaises(season.Refused):
            season.check_usage(self.vd, "scoring", {"d0"})

    def hs(self, p=None):
        p = p or protocol(self.vd)
        return season.verify_holdout_support(self.m, p["support"], season.make_holdout_declaration("analyst-A", "controller-B", p["support"]))

    def test_final_protocol_and_lock_need_the_holdout_support_booleans(self):
        p = protocol(self.vd)
        for bad in (None, {}, dict(self.hs(), holdout_min_positives_met=False), dict(self.hs(), holdout_min_negatives_met="yes"), dict(self.hs(), extra=1)):
            with self.subTest(str(bad)[:40]):
                with self.assertRaises(season.Refused):
                    season.validate_protocol(p, self.vd, holdout_support=bad)
                with self.assertRaises(season.Refused):
                    season.lock(p, self.vd, 300, "b" * 64, holdout_support=bad, recorded_on="2027-01-05")
        L = season.lock(p, self.vd, 300, "b" * 64, holdout_support=self.hs(), recorded_on="2027-01-05")
        self.assertEqual((L["research_lock_recorded_on"], L["simulated_lock_day"]), ("2027-01-05", 300))
        for bad_date in (None, "", "5 Jan", "2027-1-5", 20270105):
            with self.assertRaises(season.Refused):
                season.lock(p, self.vd, 300, "b" * 64, holdout_support=self.hs(), recorded_on=bad_date)
        self.assertEqual(L["holdout_support_declaration_sha256"], self.hs()["declaration_sha256"])

    def test_protocol_is_retrospective_only_and_excludes_exposure(self):
        p = protocol(self.vd)
        self.assertTrue(season.validate_protocol(p, self.vd, holdout_support=self.hs()))
        for bad in (dict(mode="prospective"), dict(mode="production_validated"), dict(season="J"), dict(calibration_set="holdout"), dict(selection_set="holdout"),
                    dict(feature_allowlist=list(season.OULAD_FEATURES) + ["F-T01-ACT-EXPOSURE"]), dict(feature_allowlist=["F-T01-GRADE"] + list(season.OULAD_FEATURES)),
                    dict(metrics=["brier"]), dict(availability_policy_sha256="x"), dict(design_sha256="0" * 64), dict(hypothesis_id="TO_BE_SET_BY_OWNER"),
                    dict(support=None), dict(timeline=dict(TL, eval_day=100))):
            with self.subTest(str(bad)[:50]):
                with self.assertRaises(season.Refused):
                    season.validate_protocol(protocol(self.vd, **bad), self.vd, holdout_support=self.hs())

    def test_lock_binds_everything_and_invalidates_on_any_change(self):
        p = protocol(self.vd)
        B = "b" * 64
        L = season.lock(p, self.vd, 300, B, holdout_support=self.hs(), recorded_on="2027-01-05")
        self.assertEqual(season.verify_lock(L, p, self.vd, B, 400), (True, "ok"))
        self.assertEqual(season.verify_lock(L, dict(p, seed=6), self.vd, B, 400), (False, "protocol_changed_after_lock"))
        self.assertEqual(season.verify_lock(L, p, self.vd, "c" * 64, 400), (False, "inputs_changed_after_lock"))
        self.assertEqual(season.verify_lock(dict(L, holdout_sha256="0" * 64), p, self.vd, B, 400), (False, "lock_record_altered"))
        other = vd_of(rows(n_dev=44))
        self.assertFalse(season.verify_lock(L, p, other, B, 400)[0])
        self.assertEqual(season.verify_lock(L, p, self.vd, B, 100), (False, "lock_in_future"))
        with self.assertRaises(season.Refused):
            season.lock(p, self.vd, 301, B, holdout_support=self.hs(), recorded_on="2027-01-05")
        object.__setattr__(self.vd, "_m", self.vd._m.replace('"seed":5', '"seed":6'))
        self.assertEqual(season.verify_lock(L, p, self.vd, B, 400), (False, "design_tampered"))


if __name__ == "__main__":
    unittest.main()
