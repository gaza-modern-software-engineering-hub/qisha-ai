"""v1.13 regression tests for R12-01..R12-10. Every test drives the REAL research branch (data_kind RESEARCH_AUTHORIZED, mode RESEARCH) through
tests/oulad/research_fixture.py: SYNTHETIC generator data, dataset id TESTFIX-OULAD, TEST-* authorities in a temporary evidence root. Nothing here is a research result."""
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_fixture as rf  # noqa: E402
import make_synthetic as ms  # noqa: E402
import adapter as ad  # noqa: E402
import gate  # noqa: E402
import research_run as rr  # noqa: E402
import workflow as wf  # noqa: E402
import research_env as renv  # noqa: E402
from common import FULL  # noqa: E402

_BASE = {}


def base():
    """One complete fixture run to the lock (shared, read-only); tests that mutate copy it."""
    if "d" not in _BASE:
        _BASE["d"] = tempfile.mkdtemp(prefix="v113base")
        _BASE["fx"], _BASE["info"], _BASE["part"] = rf.run_to_lock(os.path.join(_BASE["d"], "x"))
    return _BASE["fx"]


def tearDownModule():
    shutil.rmtree(_BASE.pop("d", ""), ignore_errors=True)


def rd(fx):
    return Path(fx.cfg["work_dir"]) / "research"


class FullBranch(unittest.TestCase):
    def test_r12_01_the_real_research_branch_runs_through_lock_development_and_holdout(self):
        d = tempfile.mkdtemp(prefix="v113a")
        self.addCleanup(shutil.rmtree, d, True)
        fx, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        dev = fx.develop()
        self.assertEqual(dev["authorization"]["scope"], "RESEARCH_AUTHORIZED_STRUCTURAL")
        self.assertTrue(dev["selected"])
        rep = fx.evaluate()  # v1.12: AttributeError ('PosixPath/WindowsPath' has no attribute startswith) on every real holdout run
        self.assertTrue(rep["evaluation"]["single_use"])
        with self.assertRaises(wf.Refused) as cm:
            fx.evaluate()
        self.assertEqual(str(cm.exception), "holdout_already_used")

    def test_r12_01_ledger_inside_or_around_custody_is_refused_with_a_controlled_error(self):
        d = tempfile.mkdtemp(prefix="v113b")
        self.addCleanup(shutil.rmtree, d, True)
        fx = rf.Fixture(os.path.join(d, "x"))
        fx.cfg["ledger_root"] = os.path.join(fx.cfg["custody_root"], "inner-ledger")
        fx.prepare()
        with self.assertRaises(wf.Refused) as cm:
            fx.partition()
        self.assertEqual(str(cm.exception), "holdout_ledger_must_be_independent_of_custody")

    def test_r12_01_synthetic_and_research_kinds_cannot_share_a_run(self):
        fx = base()
        for kind, mode in (("RESEARCH_AUTHORIZED", "SYNTHETIC_TEST"), ("SYNTHETIC", "RESEARCH")):
            cfg = copy.deepcopy(fx.cfg)
            cfg["data_kind"] = kind
            cfg["run"]["request"]["mode"] = mode
            with self.assertRaises(rr.Refused) as cm:
                rr.stage_status(cfg)
            self.assertTrue(str(cm.exception).startswith("research_mode_conflict"), str(cm.exception))


class R1202DevMatrix(unittest.TestCase):
    def fresh(self):
        d = tempfile.mkdtemp(prefix="v113c")
        self.addCleanup(shutil.rmtree, d, True)
        fx, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        return fx

    def test_modified_matrix_is_refused_even_when_local_metadata_is_recomputed(self):
        fx = self.fresh()
        r = rd(fx)
        m = json.loads((r / "dev-matrix.json").read_text(encoding="utf-8"))
        m["y"][0] = 1 - m["y"][0]  # flip one development label
        raw = (ad.canon(m) + "\n").encode("utf-8")
        (r / "dev-matrix.json").write_bytes(raw)
        new = ad.sha(m)
        for name in ("prepare-record.json", "partition-record.json"):  # an attacker with write access recomputes every LOCAL hash
            doc = json.loads((r / name).read_text(encoding="utf-8"))
            doc["dev_matrix_sha256"] = new
            (r / name).write_bytes((ad.canon(doc) + "\n").encode("utf-8"))
        with self.assertRaises(rr.Refused) as cm:
            fx.develop()
        self.assertEqual(str(cm.exception), "dev_matrix_hash_mismatch")  # the expected hash comes from the independently recorded PARTITION_BUILT evidence

    def test_partition_evidence_binds_manifest_features_labels_and_the_protocol(self):
        fx = base()
        pe = json.loads((rd(fx) / "partition-evidence.json").read_text(encoding="utf-8"))
        for k in ("dev_matrix_sha256", "dataset_manifest_sha256", "design_sha256", "dev_membership_sha256", "policy_sha256", "feature_list", "labels_sha256", "snapshot_sha256"):
            self.assertIn(k, pe)
        d = tempfile.mkdtemp(prefix="v113d")
        self.addCleanup(shutil.rmtree, d, True)
        fx2, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        fx2.write_protocol("0" * 64, fx2.cfg and json.loads((rd(fx2) / "prepare-record.json").read_text(encoding="utf-8"))["policy_sha256"])
        with self.assertRaises(Exception):  # protocol no longer the one the lock covers / design not the evidenced partition
            fx2.develop()


class R1203Ledger(unittest.TestCase):
    def test_an_alternate_ledger_root_or_a_copied_identity_cannot_replace_the_configured_one(self):
        d = tempfile.mkdtemp(prefix="v113e")
        self.addCleanup(shutil.rmtree, d, True)
        fx, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        fx.develop()
        other = os.path.join(d, "other-ledger")
        os.makedirs(other)
        fx.cfg["ledger_root"] = other  # empty alternate root
        with self.assertRaises(wf.Refused) as cm:
            fx.evaluate()
        self.assertEqual(str(cm.exception), "holdout_ledger_not_the_configured_one")
        shutil.copy(os.path.join(d, "x", "ledger", "ledger-identity.json"), other)  # identity file copied: the configured PATH still differs
        with self.assertRaises(wf.Refused) as cm:
            fx.evaluate()
        self.assertEqual(str(cm.exception), "holdout_ledger_not_the_configured_one")
        fx.cfg["ledger_root"] = str(Path(d, "x", "ledger"))
        self.assertTrue(fx.evaluate()["evaluation"]["single_use"])

    def test_rebuilding_the_whole_workspace_does_not_reset_the_single_use_ledger(self):
        d = tempfile.mkdtemp(prefix="v113f")
        self.addCleanup(shutil.rmtree, d, True)
        fx, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        fx.develop()
        fx.evaluate()
        ledger = os.path.join(d, "x", "ledger")
        fx2 = rf.Fixture(os.path.join(d, "y"))
        fx2.cfg["ledger_root"] = ledger  # same ledger root, brand-new work and custody directories
        fx2.prepare()
        fx2.partition()
        pre = json.loads((rd(fx2) / "prepare-record.json").read_text(encoding="utf-8"))
        fx2.write_protocol(pre["design_sha256"], pre["policy_sha256"])
        fx2.lock()
        fx2.develop()
        with self.assertRaises(wf.Refused) as cm:
            fx2.evaluate()
        self.assertEqual(str(cm.exception), "holdout_already_used")


class R1204Modes(unittest.TestCase):
    def test_a_synthetic_test_authorization_is_never_accepted_by_the_ingestion_boundary(self):
        import ingest
        fx = base()
        rel = {"sha256": fx.manifest}
        research = copy.deepcopy(fx.cfg["run"])
        self.assertTrue(ingest._research_authorized(research, rel) in (True, False))
        bad = copy.deepcopy(research)
        bad["ctx"]["dataset_id"] = "SYNTHETIC-FIX"
        bad["request"]["mode"] = "SYNTHETIC_TEST"
        self.assertFalse(ingest._research_authorized(bad, rel))

    def test_custody_kind_and_request_mode_must_agree_at_lock_and_holdout(self):
        fx = base()
        for fn in (lambda r: wf.custodian_lock(fx.cfg["custody_root"], ms.CALENDAR, {}, 300, "0" * 64, {}, "2027-01-05", run=r),):
            r = copy.deepcopy(fx.cfg["run"])
            r["request"]["mode"] = "SYNTHETIC_TEST"
            with self.assertRaises(wf.Refused) as cm:
                fn(r)
            self.assertTrue(str(cm.exception).startswith("research_mode_conflict:custody_"), str(cm.exception))
        with self.assertRaises(wf.Refused) as cm:
            wf.custodian_lock(fx.cfg["custody_root"], ms.CALENDAR, {}, 300, "0" * 64, {}, "2027-01-05")
        self.assertEqual(str(cm.exception), "lock_not_authorized:run_required")


class R1205Stages(unittest.TestCase):
    def test_s4_builds_features_only_and_s5_needs_its_own_evidence(self):
        d = tempfile.mkdtemp(prefix="v113g")
        self.addCleanup(shutil.rmtree, d, True)
        fx = rf.Fixture(os.path.join(d, "x"))
        info = fx.prepare()
        self.assertFalse(info["partition_built"])
        self.assertFalse(Path(fx.cfg["custody_root"]).exists())  # no custody, no dev/holdout split
        r = rd(fx)
        self.assertFalse((r / "dev-matrix.json").exists() or (r / "dev-matrix.staged.json").exists() or (r / "partition-record.json").exists() or (r / "prepare-record.json").exists())
        for name in ("SPLIT_DESIGN_ADOPTED",):  # S5 evidence withdrawn: the partition must not be built
            del fx.evidence[name]
        fx.sync()
        with self.assertRaises(rr.Refused) as cm:
            fx.partition()
        self.assertTrue(str(cm.exception).startswith("s5_not_authorized:"), str(cm.exception))
        self.assertFalse(Path(fx.cfg["custody_root"]).exists())

    def test_each_later_stage_verifies_its_own_evidence(self):
        fx = base()
        for stage, call, drop in (("s6", lambda c: rr.stage_lock(c), "PARTITION_BUILT"), ("s7", lambda c: rr.stage_develop(c), "PROTOCOL_LOCKED")):
            cfg = copy.deepcopy(fx.cfg)
            cfg["run"]["evidence"].pop(drop)
            with self.assertRaises((rr.Refused, wf.Refused)) as cm:
                call(cfg)
            self.assertIn("not_authorized", str(cm.exception), stage)


class R1206Environment(unittest.TestCase):
    def test_create_refuses_a_lock_that_is_not_the_approved_one_before_touching_anything(self):
        fx = base()
        d = tempfile.mkdtemp(prefix="v113h")
        self.addCleanup(shutil.rmtree, d, True)
        other = Path(d, "lock.txt")
        other.write_bytes(Path(rf.LOCK_SRC).read_bytes() + b"# modified\n")
        ctx = dict(fx.cfg["run"]["ctx"])
        with self.assertRaises(renv.Refused) as cm:
            renv.create(os.path.join(d, "env"), str(other), sys.executable, fx.cfg["run"]["evidence"], ctx)
        self.assertIn("DEPENDENCY_AMENDMENT_APPROVED=dependency_lock_hash_mismatch", str(cm.exception))
        self.assertFalse(Path(d, "env").exists())

    def test_research_artifacts_need_actual_environment_validation_evidence(self):
        d = tempfile.mkdtemp(prefix="v113i")
        self.addCleanup(shutil.rmtree, d, True)
        fx, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        good = fx.cfg["environment_evidence"]
        for bad in (None, {"status": "FAIL", "implementation": "cpython", "lock_sha256": good["lock_sha256"]}, dict(good, lock_sha256="0" * 64)):
            fx.cfg["environment_evidence"] = bad
            with self.assertRaises(rr.Refused) as cm:
                fx.develop()
            self.assertIn("environment", str(cm.exception))
        fx.cfg["environment_evidence"] = good
        self.assertTrue(fx.develop()["selected"])


class R1207R1208Adapter(unittest.TestCase):
    def tables(self, edit=None):
        T = ms.build()
        if edit:
            edit(T)
        d = tempfile.mkdtemp(prefix="v113j")
        self.addCleanup(shutil.rmtree, d, True)
        ms.write(Path(d) / "data", T)
        return ad.load_tables(str(Path(d) / "data"))[0]

    def test_a_future_assessment_with_missing_banked_status_does_not_change_day28_features(self):
        pol = ad.policy(**FULL)
        base_t = self.tables()
        e0, c0, s0 = ad.build_events(base_t, pol)

        def add_future(T):
            row = T["studentAssessment"][0]
            T["studentAssessment"].append([row[0], row[1], "400", "", row[4]])  # submitted on day 400 (> cutoff), is_banked missing
        t1 = self.tables(add_future)
        e1, c1, s1 = ad.build_events(t1, pol)
        self.assertEqual(e0, e1)
        self.assertEqual(c0, c1)
        self.assertEqual(s1["submission_rows_after_cutoff_not_extracted"] - s0["submission_rows_after_cutoff_not_extracted"], 1)
        self.assertEqual(s1.get("submissions_unknown_banked_status_not_counted", 0), 0)

    def test_conflicting_final_result_and_withdrawal_evidence_never_gets_a_confirmed_label(self):
        d = tempfile.mkdtemp(prefix="v113k")
        self.addCleanup(shutil.rmtree, d, True)
        T = ms.build()
        unreg = {(r[0], r[1], r[2]) for r in T["studentRegistration"] if r[4] not in ("", None)}
        key = None
        for r in T["studentInfo"]:
            if r[11] != "Withdrawn" and r[1] == "2013B" and (r[0], r[1], r[2]) not in unreg:
                key, r[11] = (r[0], r[1], int(r[2])), "Withdrawn"
                break
        ms.write(Path(d) / "data", T)
        full = wf._run_full(str(Path(d) / "data"), str(Path(d) / "dev"), ad.policy(**FULL), ms.CALENDAR, "B", 3, 11, 3, custody_root=str(Path(d) / "cust"))
        row = [r for r in full["labels"]["rows"] if r["enrollment_key"] == ad.enrollment_key(*key)][0]
        self.assertEqual((row["label"], row["status"], row["label_reason"]), (None, "UNKNOWN_LABEL", "followup_coverage_unproven"))
        self.assertGreaterEqual(full["record"]["extraction_stats"]["withdrawal_status_contradiction_marked_unknown"], 1)
        self.assertNotIn("final_result", full["design"]["labels"].__repr__())


class R1209Support(unittest.TestCase):
    def test_a_protocol_whose_support_differs_from_the_declared_support_cannot_be_locked(self):
        fx = base()
        cfg = copy.deepcopy(fx.cfg)
        prot = json.loads(Path(cfg["protocol"]).read_text(encoding="utf-8"))
        d = tempfile.mkdtemp(prefix="v113l")
        self.addCleanup(shutil.rmtree, d, True)
        alt = dict(prot, support=dict(prot["support"], min_dev_positives=prot["support"]["min_dev_positives"] + 1))
        Path(d, "p.json").write_text(json.dumps(alt), encoding="utf-8")
        cfg["protocol"] = str(Path(d, "p.json"))
        with self.assertRaises(rr.Refused) as cm:
            rr.stage_lock(cfg)
        self.assertEqual(str(cm.exception), "protocol_support_differs_from_declared_support")

    def test_insufficient_actual_support_is_refused_at_the_lock_not_at_the_holdout(self):
        d = tempfile.mkdtemp(prefix="v113m")
        self.addCleanup(shutil.rmtree, d, True)
        fx = rf.Fixture(os.path.join(d, "x"))
        big = dict(rf.LOCK_SUPPORT, min_dev_positives=10 ** 6)
        fx.cfg["support"] = big
        fx.prepare()
        fx.partition()
        pre = json.loads((rd(fx) / "prepare-record.json").read_text(encoding="utf-8"))
        fx.write_protocol(pre["design_sha256"], pre["policy_sha256"], support=big)
        with self.assertRaises(Exception) as cm:
            fx.lock()
        self.assertIn("support_not_established", str(cm.exception))
        self.assertFalse((rd(fx) / "lock-record.json").exists())


class R1210Sensitivity(unittest.TestCase):
    def test_availability_sensitivity_reports_descriptive_and_model_performance_separately_on_development_only(self):
        d = tempfile.mkdtemp(prefix="v113n")
        self.addCleanup(shutil.rmtree, d, True)
        fx, _i, _p = rf.run_to_lock(os.path.join(d, "x"))
        fx.develop()
        rep = rr.stage_sensitivity(fx.cfg)
        self.assertEqual(sorted(rep["model_performance_sensitivity"]), ["lag_0", "lag_14", "lag_7"])
        self.assertEqual(sorted(rep["descriptive_feature_availability"]["lags"]), ["lag_0", "lag_14", "lag_7"])
        self.assertEqual(rep["descriptive_feature_availability"]["holdout_rows_read"], 0)
        self.assertFalse(rep["holdout_read"] or rep["reselection_performed"])
        self.assertIn("NOT_HOLDOUT", rep["label"])
        self.assertFalse((Path(fx.cfg["custody_root"]) / "vault" / "holdout-used.marker").exists())
        with self.assertRaises(ad.Refused):
            ad.availability_sensitivity(ad.load_tables(fx.cfg["data_dir"])[0], FULL, lags=(0, 3, 30))


if __name__ == "__main__":
    unittest.main()
