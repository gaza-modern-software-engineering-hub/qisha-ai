"""v1.9 regressions for the v1.8 independent-QA findings QA-18-01 .. QA-18-05. Each test fails on the v1.8 code (see verification/l2/v1.9-defect-reproduction.md)."""
import copy
import json
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "training"))
from common import LOCK_SUPPORT, ad, ms, protocol, season, wf  # noqa: E402
import models as md  # noqa: E402
import test_custody_and_pipeline as base  # noqa: E402
import test_execution_boundary as eb  # noqa: E402
from test_custody_and_pipeline import FULL, SYN, Pipeline  # noqa: E402


def fresh_custody(test, src):
    c = Path(tempfile.mkdtemp(prefix="qcust")) / "c"
    shutil.copytree(src, c)
    test.addCleanup(shutil.rmtree, c.parent, True)
    return c


class Shared(Pipeline):
    @classmethod
    def setUpClass(cls):
        cls.build()
        cls.prot, cls.lock = cls.lock_it()
        cls.dev = cls.develop(cls.prot, cls.lock)
        cls.fr = cls.freeze_it(cls.dev, cls.lock)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def evaluate(self, c, **over):
        a = dict(calendar=ms.CALENDAR, protocol=self.prot, lock_record=self.lock, freeze_record=self.fr, run=SYN, evaluated_on="2027-01-12")
        a.update(over)
        return wf.custodian_evaluate(c, **a)


class QA1801_SingleUse(Shared, unittest.TestCase):
    def test_a_second_evaluation_is_refused_and_leaves_the_audit_trail_intact(self):
        c = fresh_custody(self, self.cust)
        self.evaluate(c)
        for kw in ({}, {"evaluated_on": "2027-02-01"}, {"freeze_record": self.freeze_it(self.dev, self.lock, "2027-01-11")}):
            with self.assertRaises(wf.Refused) as cm:
                self.evaluate(c, **kw)
            self.assertEqual(str(cm.exception), "holdout_already_used")
        lines = (c / "vault" / "access-log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)  # started + finished; refused attempts add nothing that opens data

    def test_deleting_the_marker_does_not_reopen_the_holdout(self):
        c = fresh_custody(self, self.cust)
        self.evaluate(c)
        (c / "vault" / "holdout-used.marker").unlink()
        with self.assertRaises(wf.Refused) as cm:
            self.evaluate(c)
        self.assertEqual(str(cm.exception), "holdout_already_used")

    def test_concurrent_evaluations_yield_exactly_one_winner(self):
        c = fresh_custody(self, self.cust)
        out, errs = [], []
        gate_ = threading.Barrier(6)

        def go():
            gate_.wait()
            try:
                out.append(self.evaluate(c))
            except wf.Refused as e:
                errs.append(str(e))
        ts = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((len(out), len(errs)), (1, 5))
        self.assertEqual(set(errs), {"holdout_already_used"})
        started = [x for x in (c / "vault" / "access-log.jsonl").read_text(encoding="utf-8").splitlines() if "holdout_evaluation_started" in x]
        self.assertEqual(len(started), 1)

    def test_a_refused_authorization_does_not_consume_the_single_use(self):
        c = fresh_custody(self, self.cust)
        with self.assertRaises(wf.Refused):
            self.evaluate(c, run=dict(SYN, request={"mode": "RESEARCH"}))
        self.assertFalse((c / "vault" / "holdout-used.marker").exists())
        self.assertIn("at_threshold", self.evaluate(c))

    def test_the_access_log_is_hash_chained_and_the_result_is_recorded_in_custody(self):
        c = fresh_custody(self, self.cust)
        rep = self.evaluate(c)
        prev = "0" * 64
        for line in (c / "vault" / "access-log.jsonl").read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            self.assertEqual(e["prev"], prev)
            self.assertEqual(ad.sha({k: v for k, v in e.items() if k != "entry_sha256"}), e["entry_sha256"])
            prev = e["entry_sha256"]
        self.assertEqual(json.loads((c / "vault" / "evaluation-result.json").read_text(encoding="utf-8")), json.loads(json.dumps(rep)))


class QA1802_WorkspaceSeparation(Shared, unittest.TestCase):
    def test_raw_ingestion_artifacts_exist_only_in_the_custody_tree(self):
        work = self.tmp / "work"
        names = {p.name for p in work.rglob("*")}
        self.assertTrue(names.isdisjoint({"release", "ingested", "staging", "vault", "restricted", "custody"}))
        self.assertFalse([n for n in names if "RESTRICTED" in n])
        self.assertTrue((self.cust / "staging" / "ingested").is_dir() and (self.cust / "vault").is_dir())
        self.assertTrue(wf._real(work) not in wf._real(self.cust).parents and wf._real(self.cust) not in wf._real(work).parents)

    def test_no_file_in_the_development_workspace_names_a_holdout_learner_or_enrollment(self):
        payload, _ = wf._load_custody(self.cust)
        hold = set(payload["design"]["holdout_enrollments"])
        self.assertTrue(hold)
        for p in (self.tmp / "work").rglob("*"):
            if p.is_file():
                self.assertFalse(hold & wf._tokens(p.read_text(encoding="utf-8")), p.name)
        wf.assert_dev_clean(self.tmp / "work", hold)

    def test_planted_leaks_are_detected_by_the_post_run_check(self):
        work = self.tmp / "work"
        payload, _ = wf._load_custody(self.cust)
        key = sorted(payload["design"]["holdout_enrollments"])[0]
        leak = work / "oops.txt"
        leak.write_text("x " + key, encoding="utf-8")
        with self.assertRaises(wf.Refused):
            wf.assert_dev_clean(work, [key])
        leak.unlink()
        d = work / "ingested"
        d.mkdir()
        with self.assertRaises(wf.Refused):
            wf.assert_dev_clean(work, [key])
        d.rmdir()

    def test_overlapping_or_reused_roots_are_refused(self):
        d = Path(tempfile.mkdtemp(prefix="qsep"))
        self.addCleanup(shutil.rmtree, d, True)
        ms.write(d / "data", ms.build(per=30, pool=200))
        kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=1, min_cell=3)
        for name, work, cust in (("same", d / "w", d / "w"), ("custody_inside_work", d / "w", d / "w" / "c"), ("work_inside_custody", d / "c" / "w", d / "c")):
            with self.subTest(name), self.assertRaises(wf.Refused) as cm:
                wf.run(d / "data", work, custody_root=cust, **kw)
            self.assertEqual(str(cm.exception), "workspaces_not_separate")
        with self.assertRaises(wf.Refused) as cm:  # re-running into a used custody root would reset the single-use state
            wf.run(d / "data", d / "w2", custody_root=self.cust, **kw)
        self.assertEqual(str(cm.exception), "custody_root_not_empty")
        self.assertFalse((d / "w2").exists())


class QA1803_LearnerIsolation(unittest.TestCase):
    def data(self):
        import test_models as tm
        return tm.make(n_learners=40, per=2), tm

    def test_a_learner_in_two_folds_is_refused_whatever_the_fold_ids_are(self):
        (rows, y, L, F), tm = self.data()
        bad = list(F)
        bad[1] = (bad[1] + 1) % 4  # same learner L0 now sits in two folds, ids still look valid
        for folds in (bad, [i % 4 for i in range(len(rows))]):
            with self.assertRaises(md.Refused) as cm:
                md.develop(rows, y, L, folds, tm.FEATS, tm.SYNTHETIC_CONFIG, None, "platt", "max_f1_on_development_oof", 5, tm.SYN)
            self.assertEqual(str(cm.exception), "learner_in_multiple_folds")

    def test_the_boundary_checks_learner_keys_not_fold_labels(self):
        (rows, y, L, F), tm = self.data()
        relabelled = [f * 100 + 7 for f in F]  # different ids, same grouping: still accepted
        out = md.develop(rows, y, L, relabelled, tm.FEATS, {"M2-logistic": [{"C": 1.0, "class_weight": None}]}, None, "none", "max_f1_on_development_oof", 5, tm.SYN)
        self.assertEqual(out["results"][0]["model"], "M0-prevalence")
        with self.assertRaises(md.Refused):
            md.check_learner_isolation(L, [0] * len(L))  # one fold only
        with self.assertRaises(md.Refused):
            md.check_learner_isolation(["x", "x", "x", None], [0, 1, 0, 1])  # missing learner key
        with self.assertRaises(md.Refused):
            md.check_learner_isolation(["a", "b", "c", "d"], [True, False, True, False])  # booleans are not fold ids

    def test_out_of_fold_helper_enforces_it_too(self):
        (rows, y, L, F), tm = self.data()
        X = [[r["f2"]] for r in rows]
        bad = list(F)
        bad[1] = (bad[1] + 1) % 4
        with self.assertRaises(md.Refused):
            md.oof_predictions("M2-logistic", {"C": 1.0, "class_weight": None}, X, y, bad, 1, learners=L)


class QA1804_CompleteVerificationBeforeOpening(Shared, unittest.TestCase):
    def refuse(self, why, **kw):
        c = fresh_custody(self, self.cust)
        with self.assertRaises(wf.Refused) as cm:
            self.evaluate(c, **kw)
        self.assertEqual(str(cm.exception), why)
        self.assertFalse((c / "vault" / "holdout-used.marker").exists())  # nothing was consumed
        return c

    def test_altered_lock_record_or_protocol_changed_after_lock(self):
        self.refuse("lock_record_altered", lock_record=dict(self.lock, research_lock_recorded_on="2026-01-01"))
        p2 = copy.deepcopy(self.prot)
        p2["model_config"]["calibration"] = "none"
        self.refuse("protocol_changed_after_lock", protocol=p2)
        self.refuse("lock_or_protocol_malformed", lock_record=None)

    def test_lock_bound_to_another_design_or_inputs(self):
        L2 = dict(self.lock, design_sha256="1" * 64)
        L2["lock_sha256"] = season.sha({k: v for k, v in L2.items() if k != "lock_sha256"})  # a re-hashed forgery still fails the design comparison
        self.refuse("design_changed_after_lock", lock_record=L2)
        L3 = dict(self.lock, inputs_binding_sha256="2" * 64)
        L3["lock_sha256"] = season.sha({k: v for k, v in L3.items() if k != "lock_sha256"})
        self.refuse("inputs_changed_after_lock", lock_record=L3)

    def test_freeze_must_match_the_protocol_the_dev_data_and_the_selection_hash(self):
        self.refuse("freeze_not_bound_to_the_locked_protocol", freeze_record=md.freeze(self.dev["selected"], "9" * 64, "2027-01-10", self.res["design"]["dev_membership_sha256"]))
        self.refuse("freeze_dev_membership_mismatch", freeze_record=md.freeze(self.dev["selected"], self.lock["protocol_sha256"], "2027-01-10", "3" * 64))
        tampered = dict(self.fr, body=dict(self.fr["body"], threshold={"policy": "max_f1_on_development_oof", "threshold": 0.0}))
        self.refuse("freeze_record_altered", freeze_record=tampered)

    def test_dataset_binding_and_authorization_are_required(self):
        self.refuse("dataset_binding_mismatch", run=dict(SYN, request={"mode": "SYNTHETIC_TEST", "dataset_manifest_sha256": "4" * 64}))
        self.refuse("research_mode_conflict:custody_synthetic_vs_request_research", run=dict(SYN, request={"mode": "RESEARCH"}))  # v1.13 R12-04: refused first
        p = mock.patch.object(wf, "_mode_conflict", lambda *a: None)  # reach the later, independent binding and authorization checks
        p.start()
        self.addCleanup(p.stop)
        self.refuse("dataset_binding_missing", run=dict(SYN, request={"mode": "RESEARCH"}))
        c = fresh_custody(self, self.cust)
        with self.assertRaises(wf.Refused) as cm:
            self.evaluate(c, run=dict(SYN, ctx={"dataset_id": "OULAD"}, request={"mode": "RESEARCH", "dataset_manifest_sha256": wf._load_custody(c)[1]["dataset_manifest_sha256"]}))
        self.assertTrue(str(cm.exception).startswith("holdout_not_authorized"))

    def test_tampered_custody_design_membership_is_detected(self):
        c = fresh_custody(self, self.cust)
        with open(c / "vault" / "custody.RESTRICTED.json", "ab") as f:
            f.write(b" ")
        with self.assertRaises(wf.Refused) as cm:
            self.evaluate(c)
        self.assertEqual(str(cm.exception), "custody_altered")

    def test_dates_are_ordered_in_real_time(self):
        self.refuse("freeze_must_follow_the_lock_and_precede_the_opening", evaluated_on="2027-01-09")
        self.refuse("date_invalid", evaluated_on="tomorrow")


class QA1805_ProtocolBoundConfiguration(Shared, unittest.TestCase):
    def dev_with(self, **over):
        mc = copy.deepcopy(self.prot["model_config"])
        a = dict(rows=self.rows, y=self.y, learners=self.L, fold_ids=self.F, features=self.feats, grid=mc["candidate_grid"], rule=mc["rule"], calibration=mc["calibration"],
                 threshold_policy=mc["threshold_rule"], seed=self.prot["seed"], run=SYN, bound={"protocol": self.prot, "lock": self.lock})
        a.update(over)
        return md.develop(**a)

    def test_every_training_parameter_must_equal_the_locked_protocol(self):
        extra = copy.deepcopy(self.prot["model_config"]["candidate_grid"])
        extra["M3-tree"].append({"max_depth": 9, "min_leaf": 1, "class_weight": None})  # a tuned candidate added after the lock
        for code, over in (("grid_not_protocol_grid", {"grid": extra}), ("features_not_protocol_allowlist", {"features": self.feats[:1]}),
                           ("rule_not_protocol_rule", {"rule": None}), ("calibration_not_protocol", {"calibration": "none"}),
                           ("seed_not_protocol", {"seed": 99})):
            with self.subTest(code), self.assertRaises(md.Refused) as cm:
                self.dev_with(**over)
            self.assertEqual(str(cm.exception), code)

    def test_bootstrap_and_comparison_parameters_come_from_the_protocol(self):
        out = self.dev_with()
        r = next(x for x in out["results"] if x["model"] not in ("M0-prevalence", "M1-rule"))
        self.assertEqual(r["ap_interval"]["resamples"], self.prot["model_config"]["bootstrap"]["dev_resamples"])
        self.assertTrue(out["selected"]["protocol_bound"])

    def test_a_binding_for_a_different_protocol_or_a_forged_lock_is_refused(self):
        p2 = copy.deepcopy(self.prot)
        p2["model_config"]["candidate_grid"]["M3-tree"][0]["max_depth"] = 5
        for bound in ({"protocol": p2, "lock": self.lock}, {"protocol": self.prot, "lock": dict(self.lock, locked_at_day=1)}, {"protocol": self.prot}, "x"):
            with self.assertRaises(md.Refused):
                self.dev_with(bound=bound)

    def test_the_frozen_model_must_come_from_the_protocol_grid(self):
        c = fresh_custody(self, self.cust)
        sel = copy.deepcopy(self.dev["selected"])
        sel["params"] = dict(sel["params"], C=123.0) if sel["model_name"] == "M2-logistic" else dict(sel["params"], max_depth=9)
        fr = md.freeze(sel, self.lock["protocol_sha256"], "2027-01-10", self.res["design"]["dev_membership_sha256"])
        with self.assertRaises(wf.Refused) as cm:
            self.evaluate(c, freeze_record=fr)
        self.assertEqual(str(cm.exception), "frozen_model_not_in_protocol_grid")
        sel2 = copy.deepcopy(self.dev["selected"])
        sel2["calibration"] = {"method": "none"}
        with self.assertRaises(wf.Refused) as cm:
            self.evaluate(c, freeze_record=md.freeze(sel2, self.lock["protocol_sha256"], "2027-01-10", self.res["design"]["dev_membership_sha256"]))
        self.assertEqual(str(cm.exception), "frozen_calibration_not_protocol")

    def test_a_protocol_without_a_complete_model_config_cannot_be_locked(self):
        hs = wf.custodian_support_check(self.cust, LOCK_SUPPORT, season.make_holdout_declaration("analyst-A", "controller-B", LOCK_SUPPORT))
        p = protocol(self.res)
        del p["model_config"]
        with self.assertRaises(wf.Refused):
            wf.custodian_lock(self.cust, ms.CALENDAR, p, 300, self.res["inputs"]["binding_sha256"], hs, "2027-01-05")
        for path, val in (("calibration", "isotonic"), ("threshold_rule", "max_recall"), ("comparison_criteria", "best_looking"), ("candidate_grid", {"M9": [{}]}),
                          ("bootstrap", {"dev_resamples": 0})):
            q = protocol(self.res)
            q["model_config"][path] = val
            with self.subTest(path), self.assertRaises(wf.Refused):
                wf.custodian_lock(self.cust, ms.CALENDAR, q, 300, self.res["inputs"]["binding_sha256"], hs, "2027-01-05")


class QA1805_ResearchModeNeedsTheProtocol(eb.Base):
    def test_research_training_without_a_protocol_binding_is_refused(self):
        import test_models as tm
        rows, y, L, F = tm.make(n_learners=40, per=2)
        run = {"evidence": self.evidence(), "ctx": self.ctx, "request": eb.req()}
        with self.assertRaises(md.Refused) as cm:
            md.develop(rows, y, L, F, tm.FEATS, tm.SYNTHETIC_CONFIG, None, "platt", "max_f1_on_development_oof", 5, run)
        self.assertEqual(str(cm.exception), "protocol_binding_required")


if __name__ == "__main__":
    unittest.main()
