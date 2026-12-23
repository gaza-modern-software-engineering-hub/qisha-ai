"""v1.12 regression tests for the independent-review findings R-01..R-08 (SYNTHETIC fixtures only; nothing here is a research result).
Each test would FAIL against the v1.11 code (see verification/l2/qa21/ for the recorded v1.11-vs-v1.12 runs)."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "snapshot"))
import evaluate as ev  # noqa: E402
import gate  # noqa: E402
import models as md  # noqa: E402
import snapshot as sn  # noqa: E402
from test_gate import DSVER, MAN, Base  # noqa: E402
from test_models import FEATS, make  # noqa: E402

GRID = {"M2-logistic": [{"C": 1.0, "class_weight": None}]}
MC = {"candidate_grid": GRID, "rule": None, "calibration": "none", "threshold_rule": "max_f1_on_development_oof",
      "bootstrap": {"dev_resamples": 20, "dev_tail": 0.05, "seed": 5, "eval_bins": 5, "eval_resamples": 20, "eval_tail": 0.05}}


def protocol(**over):
    p = {"feature_allowlist": list(FEATS), "model_config": MC, "seed": 5,
         "support": {"min_dev_positives": 5, "min_dev_negatives": 5, "min_fold_positives": 1, "min_fold_negatives": 1, "min_holdout_positives": 1, "min_holdout_negatives": 1}}
    p.update(over)
    return p


def lock_of(p):
    L = {"protocol_sha256": md.sha(p), "locked": True}
    L["lock_sha256"] = md.sha(L)
    return L


class Research(Base):
    """Full research-mode evidence over a synthetic ctx; PROTOCOL_LOCKED artifact is bound to the real test protocol."""
    PROT = protocol()
    MATRIX = None

    def setUp(self):
        super().setUp()
        self.rows, self.y, self.L, self.F = make(n_learners=40)
        self.matrix_sha = md.sha(dict(zip(("rows", "y", "learners", "folds", "features"), [self.rows, self.y, self.L, self.F, list(FEATS)])))

    def art_for(self, item):
        if item == "PROTOCOL_LOCKED":
            raw = json.dumps({"protocol_sha256": md.sha(self.PROT)}, sort_keys=True).encode()
            os.makedirs(os.path.join(self.d, "artifacts"), exist_ok=True)
            with open(os.path.join(self.d, "artifacts", "protocol_locked.json"), "wb") as f:
                f.write(raw)
            self.ctx["artifacts"][item] = "artifacts/protocol_locked.json"
            return hashlib.sha256(raw).hexdigest()
        return super().art_for(item)

    def run_of(self, names=None, **rq):
        req = {"mode": "RESEARCH", "dataset_manifest_sha256": MAN, "protocol_sha256": md.sha(self.PROT), "dataset_version": DSVER}
        req.update(rq)
        return {"evidence": self.evidence(names), "ctx": self.ctx, "request": req}

    def develop(self, run, p=None, lock=None, expect="default", grid=GRID):
        p = p or self.PROT
        expect = {"dev_matrix_sha256": self.matrix_sha, "dataset_manifest_sha256": MAN} if expect == "default" else expect
        return md.develop(self.rows, self.y, self.L, self.F, list(FEATS), grid, None, "none", "max_f1_on_development_oof", 5, run,
                          bound={"protocol": p, "lock": lock or lock_of(p)}, expect=expect)


class R01CandidateAuthorization(Research):
    def test_complete_evidence_trains_and_records_each_candidate_authorization(self):
        out = self.develop(self.run_of())
        self.assertIn("M0-prevalence", [r["model"] for r in out["results"]])

    def test_candidate_without_dependency_amendment_is_blocked_by_plan_and_never_trained(self):
        names = [n for n in gate.ITEMS if n != "DEPENDENCY_AMENDMENT_APPROVED"]
        run = self.run_of(names)
        plan = gate.plan(run["evidence"], self.ctx, "REAL_AUTHORIZED")
        self.assertFalse({c["id"]: c["may_start"] for c in plan["candidates"]}["M2-logistic"])
        calls = []
        real = md.fit_model
        md.fit_model = lambda *a, **k: calls.append(a[0]) or real(*a, **k)
        try:
            with self.assertRaises(md.Refused) as cm:
                self.develop(run)
        finally:
            md.fit_model = real
        self.assertIn("candidate_not_authorized:M2-logistic", str(cm.exception))
        self.assertEqual(calls, [])  # a gate-blocked model never executes

    def test_plan_and_training_agree_for_every_candidate(self):
        from test_models import SYNTHETIC_CONFIG
        for withdep in (True, False):
            for cid in ("M2-logistic", "M3-tree", "M4-forest", "M5-boosting"):
                self.PROT = protocol(model_config=dict(MC, candidate_grid={cid: SYNTHETIC_CONFIG[cid][:1]}))
                run = self.run_of(None if withdep else [n for n in gate.ITEMS if n != "DEPENDENCY_AMENDMENT_APPROVED"])
                planned = {c["id"]: c["may_start"] for c in gate.plan(run["evidence"], self.ctx, "REAL_AUTHORIZED")["candidates"]}[cid]
                try:
                    self.develop(run, grid={cid: SYNTHETIC_CONFIG[cid][:1]})
                    trained = True
                except md.Refused:
                    trained = False
                self.assertEqual((planned, trained), (withdep, withdep), (cid, withdep))

    def test_unknown_candidate_in_grid_is_refused(self):
        with self.assertRaises(md.Refused):
            self.develop(self.run_of(), grid={"M9-magic": [{}]})


class R07DependencyLockBinding(Research):
    def lock_text(self):
        return (ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt").read_text(encoding="utf-8")

    def swap_record(self, **over):
        run = self.run_of()
        run["evidence"]["DEPENDENCY_AMENDMENT_APPROVED"] = self.put("DEPENDENCY_AMENDMENT_APPROVED", self.record("DEPENDENCY_AMENDMENT_APPROVED", **over))
        return run

    def test_unbound_record_is_not_accepted_for_candidate_execution(self):
        run = self.swap_record(artifact_sha256=None)
        with self.assertRaises(md.Refused) as cm:
            self.develop(run)
        self.assertIn("dependency_amendment_not_bound_to_lock", str(cm.exception))

    def test_record_bound_to_another_hash_is_refused(self):
        run = self.swap_record(artifact_sha256="f" * 64)
        with self.assertRaises(md.Refused) as cm:
            self.develop(run)
        self.assertIn("dependency_lock_hash_mismatch", str(cm.exception))

    def test_altered_lock_file_is_refused_after_the_approval(self):
        run = self.run_of()
        path = os.path.join(self.d, *self.ctx["artifacts"]["DEPENDENCY_AMENDMENT_APPROVED"].split("/"))
        with open(path, "a", encoding="utf-8") as f:
            f.write("\nxgboost==9.9.9 \\\n    --hash=sha256:" + "a" * 64 + "\n")
        with self.assertRaises(md.Refused) as cm:
            self.develop(run)
        self.assertIn("dependency_lock_hash_mismatch", str(cm.exception))

    def test_lock_with_unhashed_or_incomplete_closure_is_refused_even_if_hash_matches(self):
        text = self.lock_text().replace("scipy", "scipx", 1)
        raw = text.encode("utf-8")
        run = self.run_of()
        rec = self.record("DEPENDENCY_AMENDMENT_APPROVED")
        path = os.path.join(self.d, *self.ctx["artifacts"]["DEPENDENCY_AMENDMENT_APPROVED"].split("/"))
        with open(path, "wb") as f:
            f.write(raw)
        rec["artifact_sha256"] = hashlib.sha256(raw).hexdigest()
        run["evidence"]["DEPENDENCY_AMENDMENT_APPROVED"] = self.put("DEPENDENCY_AMENDMENT_APPROVED", rec)
        with self.assertRaises(md.Refused) as cm:
            self.develop(run)
        self.assertIn("dependency_lock_structurally_invalid", str(cm.exception))


class R02R03ProtocolAndMatrix(Research):
    def test_self_consistent_replacement_protocol_is_refused(self):
        other = protocol(seed=5, model_config=dict(MC, bootstrap=dict(MC["bootstrap"], dev_resamples=21)))
        with self.assertRaises(md.Refused) as cm:
            self.develop(self.run_of(), p=other)  # internally consistent protocol+lock, but not the approved protocol
        self.assertIn("protocol_not_the_approved_protocol", str(cm.exception))

    def test_edited_development_matrix_is_refused(self):
        self.rows[0]["f2"] = 123.0
        with self.assertRaises(md.Refused) as cm:
            self.develop(self.run_of())
        self.assertIn("dev_matrix_hash_mismatch", str(cm.exception))

    def test_research_without_expectations_or_with_another_dataset_is_refused(self):
        with self.assertRaises(md.Refused):
            self.develop(self.run_of(), expect=None)
        with self.assertRaises(md.Refused) as cm:
            self.develop(self.run_of(), expect={"dev_matrix_sha256": self.matrix_sha, "dataset_manifest_sha256": "9" * 64})
        self.assertIn("dataset_manifest_not_the_approved_one", str(cm.exception))


class R11SupportBinding(Research):
    def test_dev_and_fold_support_thresholds_come_from_the_locked_protocol(self):
        for key, code in (("min_dev_positives", "support_not_established:dev"), ("min_fold_positives", "support_not_established:fold")):
            sup = dict(protocol()["support"], **{key: 10 ** 6})
            self.PROT = protocol(support=sup)
            with self.assertRaises(md.Refused) as cm:
                self.develop(self.run_of())
            self.assertIn(code, str(cm.exception))

    def test_protocol_without_support_limits_is_refused(self):
        p = protocol()
        del p["support"]
        self.PROT = p
        with self.assertRaises(md.Refused) as cm:
            self.develop(self.run_of())
        self.assertIn("protocol_support_limits_missing", str(cm.exception))


class R05ModeConsistency(Base):
    def test_conflicting_claims_are_refused(self):
        syn = {"dataset_id": "SYNTHETIC-X", "dataset_version": "1"}
        cases = [("SYNTHETIC_TEST", syn, {"mode": "SYNTHETIC_TEST", "dataset_kind": "REAL_AUTHORIZED"}),
                 ("SYNTHETIC_TEST", dict(syn, provenance="RESEARCH_AUTHORIZED"), {"mode": "SYNTHETIC_TEST"}),
                 ("RESEARCH", self.ctx, {"mode": "RESEARCH", "dataset_kind": "SYNTHETIC"}),
                 ("RESEARCH", dict(self.ctx, provenance="SYNTHETIC_ONLY"), {"mode": "RESEARCH"})]
        for _m, ctx, rq in cases:
            with self.assertRaises(gate.NotAuthorized) as cm:
                gate.authorize_execution("S7_DEVELOPMENT_TRAINING", self.evidence(), ctx, rq)
            self.assertTrue(cm.exception.code.startswith("mode_conflict:"), cm.exception.code)

    def test_synthetic_mode_with_research_rights_evidence_is_refused_and_plain_synthetic_still_works(self):
        syn = {"dataset_id": "SYNTHETIC-X", "dataset_version": "1"}
        with self.assertRaises(gate.NotAuthorized):
            gate.authorize_execution("S7_DEVELOPMENT_TRAINING", {"RIGHTS_RECEIPT": {}}, syn, {"mode": "SYNTHETIC_TEST"})
        self.assertEqual(gate.authorize_execution("S7_DEVELOPMENT_TRAINING", {}, syn, {"mode": "SYNTHETIC_TEST"})["scope"], "SYNTHETIC_TEST_EVIDENCE")


class R06StageStructure(unittest.TestCase):
    def test_training_and_holdout_stages_require_the_outputs_of_features_and_partition(self):
        for sid in ("S7_DEVELOPMENT_TRAINING", "S8_HOLDOUT_EVALUATION"):
            items = gate.stage_items(sid)
            self.assertIn("FEATURES_PREPARED", items)
            self.assertIn("PARTITION_BUILT", items)
        self.assertEqual(gate.check_stage_order(), [])
        self.assertNotIn("PARTITION_BUILT", gate.stage_items("S1_ACQUISITION_INSPECTION"))  # downstream approvals are not needed for a lawful S1


class R08ResearchProvenance(unittest.TestCase):
    def bind(self, rights, label):
        c = ROOT / "contracts"
        return sn.bind_inputs(schema=(c / "research-input.schema.json").read_bytes(), outcomespec=(c / "t01" / "OutcomeSpec.md").read_bytes(),
                              dictionary=(c / "feature-dictionary.tsv").read_bytes(), events=[], contexts={}, calendar={}, rights=rights,
                              dataset_version="v", environment_label=label, seed=1)

    def test_research_rights_need_verified_provenance_and_a_non_synthetic_environment(self):
        base = {"decision": "RESEARCH_AUTHORIZED", "rights_version": "RV-RESEARCH", "source_id": "OULAD"}
        pv = {"rights_receipt_record_sha256": "a" * 64, "dataset_manifest_sha256": "b" * 64, "research_env_record_sha256": "c" * 64}
        for bad, label in ((base, "RESEARCH-ENV-x"), (dict(base, provenance=pv), "SYNTHETIC-ENV"), (dict(base, provenance={"x": "y"}), "RESEARCH-ENV-x")):
            with self.assertRaises(sn.Refused):
                self.bind(bad, label)
        self.assertEqual(self.bind(dict(base, provenance=pv), "RESEARCH-ENV-x")["environment_label"], "RESEARCH-ENV-x")

    def test_synthetic_rights_cannot_carry_research_provenance(self):
        with self.assertRaises(sn.Refused):
            self.bind({"decision": "SYNTHETIC_ONLY", "rights_version": "RV-SYN", "provenance": {"a": 1}}, "SYNTHETIC-ENV")



class R07EnvironmentValidation(unittest.TestCase):
    LOCK = (ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt").read_text(encoding="utf-8")

    def fake(self, impl="cpython", ver=(3, 13, 14), extra=None, drop=None, bump=None):
        import research_env as renv
        dist = {n: e["version"] for n, e in renv.check_lock(self.LOCK).items()}
        dist["pip"] = "26.0"
        dist.update(extra or {})
        if drop:
            dist.pop(drop)
        if bump:
            dist[bump] = "0.0.1"
        return lambda cmd: json.dumps({"implementation": impl, "version": list(ver), "distributions": dist})

    def run_it(self, **kw):
        import research_env as renv
        with tempfile.TemporaryDirectory() as d:
            return renv.validate_environment(d, self.LOCK, runner=self.fake(**kw))

    def test_matching_environment_passes_and_records_the_lock_hash_only(self):
        r = self.run_it()
        self.assertEqual((r["status"], r["created_by_this_call"]), ("PASS", False))
        self.assertEqual(r["lock_sha256"], hashlib.sha256(self.LOCK.encode("utf-8")).hexdigest())
        self.assertNotIn("Users", json.dumps(r))

    def test_wrong_interpreter_unapproved_missing_or_altered_packages_fail(self):
        self.assertIn("interpreter_not_cpython", self.run_it(impl="pypy")["problems"])
        self.assertIn("interpreter_version_not_3_13", self.run_it(ver=(3, 15, 2))["problems"])
        self.assertIn("unapproved_package:xgboost", self.run_it(extra={"xgboost": "3.0"})["problems"])
        self.assertIn("missing:scipy", self.run_it(drop="scipy")["problems"])
        self.assertIn("version_mismatch:numpy", self.run_it(bump="numpy")["problems"])

    def test_a_directory_without_an_interpreter_fails_without_creating_anything(self):
        import research_env as renv
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(renv.validate_environment(d, self.LOCK)["problems"], ["interpreter_missing"])
            self.assertEqual(os.listdir(d), [])


if __name__ == "__main__":
    unittest.main()
