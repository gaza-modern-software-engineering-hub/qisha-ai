"""v1.8: holdout custody (adversarial), the development -> selection -> freeze -> locked holdout pipeline on SYNTHETIC data, streaming ingestion, and the gated research path."""
import hashlib
import json
import shutil
import sys
import time
import tracemalloc
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "training"))
from common import FULL, LOCK_SUPPORT, SUPPORT, ad, ms, protocol, season, synthetic, tmpdir, wf  # noqa: E402
import models as md  # noqa: E402
import test_gate as tg  # noqa: E402

SYN = {"evidence": {}, "ctx": {"dataset_id": "SYNTHETIC-OULAD", "dataset_version": "s1"}, "request": {"mode": "SYNTHETIC_TEST"}}


def build(test, per=140, pool=900, k=3, seed=11, **over):
    d = tmpdir(test)
    ms.write(d / "data", ms.build(per=per, pool=pool))
    kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=k, seed=seed, min_cell=3)
    kw.update(over)
    return d, wf.run(d / "data", d / "work", **kw)


class Isolation(unittest.TestCase):
    def setUp(self):
        self.d, self.res = build(self)
        self.cust = wf.default_custody_root(self.d / "work")
        payload, _ = wf._load_custody(self.cust)
        self.hold = set(payload["design"]["holdout_enrollments"])

    def test_returned_objects_contain_only_development_data(self):
        self.assertTrue(self.hold)
        text = json.dumps({k: v for k, v in self.res.items() if k != "dir"}, default=str)
        self.assertEqual([k for k in self.hold if k in text], [])
        dev = set(self.res["design"]["dev_enrollments"])
        for r in self.res["rows"]:
            self.assertIn(r["enrollment_key"], dev)
            self.assertEqual(r["presentation_key"], self.res["design"]["dev_presentation"])
        self.assertTrue(set(self.res["snapshot"]["identifiers"]) <= dev)
        self.assertTrue({e["enrollment_key"] for e in self.res["events"]} <= dev)
        self.assertTrue(set(self.res["contexts"]) <= dev)
        self.assertEqual(set(self.res["design"]["labels"]), dev)
        for forbidden in ("holdout_enrollments", "purged", "unassigned"):
            self.assertNotIn(forbidden, self.res["design"])
        self.assertNotIn(str(self.cust), text)  # no path or handle to the custody tree is handed out
        self.assertEqual(sorted(self.res["custody"]), ["custody_record"])

    def test_feature_manifest_counts_are_development_only(self):
        fm = json.loads((Path(self.res["dir"]) / "feature-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(fm["scope"], "development_rows_only")
        self.assertEqual(fm["rows"], len(self.res["design"]["dev_enrollments"]))

    def test_custody_tampering_is_detected(self):
        with open(self.cust / "vault" / "custody.RESTRICTED.json", "ab") as f:
            f.write(b" ")
        with self.assertRaises(wf.Refused) as cm:
            wf.custodian_lock(self.cust, ms.CALENDAR, {}, 300, "b" * 64, {}, "2027-01-05")
        self.assertEqual(str(cm.exception), "custody_altered")

    def test_prelock_check_is_two_booleans_and_needs_an_independent_declaration(self):
        sup = dict(SUPPORT, min_holdout_positives=1, min_holdout_negatives=1)
        out = wf.custodian_support_check(self.cust, sup, season.make_holdout_declaration("analyst-A", "controller-B", sup))
        self.assertEqual(set(out), {"declaration_sha256", "holdout_min_positives_met", "holdout_min_negatives_met"})
        with self.assertRaises(wf.Refused):
            wf.custodian_support_check(self.cust, sup, season.make_holdout_declaration("x", "x", sup))


class Pipeline:
    """development -> model comparison (protocol-bound) -> freeze -> lock -> custodian evaluation (SYNTHETIC_TEST mode; never a research result)."""

    @classmethod
    def build(cls, **over):
        import tempfile
        cls.tmp = Path(tempfile.mkdtemp(prefix="qe2e"))
        ms.write(cls.tmp / "data", ms.build(per=140, pool=900))
        kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=11, min_cell=3)
        kw.update(over)
        cls.res = wf.run(cls.tmp / "data", cls.tmp / "work", **kw)
        cls.cust = wf.default_custody_root(cls.tmp / "work")
        cls.rows, cls.y, cls.L, cls.F, cls.feats = wf.dev_matrix(cls.res)

    @classmethod
    def lock_it(cls, recorded_on="2027-01-05", **pover):
        hs = wf.custodian_support_check(cls.cust, LOCK_SUPPORT, season.make_holdout_declaration("analyst-A", "controller-B", LOCK_SUPPORT))
        prot = protocol(cls.res, **pover)
        return prot, wf.custodian_lock(cls.cust, ms.CALENDAR, prot, 300, cls.res["inputs"]["binding_sha256"], hs, recorded_on)

    @classmethod
    def develop(cls, prot, lock, run=SYN):
        mc = prot["model_config"]
        return md.develop(cls.rows, cls.y, cls.L, cls.F, cls.feats, mc["candidate_grid"], mc["rule"], mc["calibration"], mc["threshold_rule"], prot["seed"], run,
                          bound={"protocol": prot, "lock": lock})

    @classmethod
    def freeze_it(cls, dev, lock, frozen_on="2027-01-10"):
        return md.freeze(dev["selected"], lock["protocol_sha256"], frozen_on, cls.res["design"]["dev_membership_sha256"])


class EndToEnd(Pipeline, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build()
        cls.prot, cls.lock = cls.lock_it()
        cls.dev = cls.develop(cls.prot, cls.lock)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_whole_chain_runs_and_is_labelled_synthetic(self):
        self.assertIsNotNone(self.dev["selected"], self.dev.get("note"))
        self.assertEqual(self.dev["authorization"]["scope"], "SYNTHETIC_TEST_EVIDENCE")
        self.assertEqual((self.lock["research_lock_recorded_on"], self.lock["simulated_lock_day"]), ("2027-01-05", 300))
        # a private copy of the custody so this test can consume the single-use evaluation
        import tempfile
        c2 = Path(tempfile.mkdtemp(prefix="qc2")) / "c"
        shutil.copytree(self.cust, c2)
        self.addCleanup(shutil.rmtree, c2.parent, True)
        fr = self.freeze_it(self.dev, self.lock)
        rep = wf.custodian_evaluate(c2, ms.CALENDAR, self.prot, self.lock, fr, SYN, "2027-01-12")
        self.assertEqual(rep["authorization"]["research_result"], False)
        self.assertEqual(rep["at_threshold"]["threshold"], self.dev["selected"]["threshold"]["threshold"])
        self.assertEqual(rep["ap_interval"]["resamples"], self.prot["model_config"]["bootstrap"]["eval_resamples"])  # parameters come from the protocol
        self.assertTrue(all(rep[k]["resamples"] == rep["ap_interval"]["resamples"] for k in ("roc_auc_interval", "brier_interval")))  # v1.15
        log = [json.loads(x) for x in (c2 / "vault" / "access-log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["event"] for e in log], ["holdout_evaluation_started", "holdout_evaluation_finished"])
        self.assertNotIn("label", json.dumps(log))
        self.assertFalse(hasattr(wf, "open_holdout"))  # no public door that hands holdout rows to a caller


class Streaming(unittest.TestCase):
    def test_streaming_and_in_memory_paths_are_equivalent_on_the_fixture(self):
        d = synthetic(self)
        pol = ad.policy(**FULL)
        outs = []
        for stream in (False, True):
            tb, man, iss = ad.load_tables(d / "data", stream_vle=stream)
            rep = ad.integrity(tb, iss)
            ev, ctx, st = ad.build_events(tb, pol)
            outs.append((man, rep, sorted(ev, key=lambda e: (e["enrollment_key"], e["event_type"], str(e["event_time"]), e["source_grain_key"])), ctx, st))
        for a, b in zip(*outs):
            self.assertEqual(a, b)

    def test_duplicates_are_counted_identically_in_both_paths(self):
        T = ms.build()
        T["studentVle"].append(list(T["studentVle"][0]))  # identical replay
        T["studentVle"].append(list(T["studentVle"][1][:5]) + ["999"])  # same key, different clicks
        d = synthetic(self, T)
        reps = [ad.integrity(*[ad.load_tables(d / "data", stream_vle=s)[i] for i in (0, 2)]) for s in (False, True)]
        self.assertEqual(reps[0]["duplicates"]["studentVle"], reps[1]["duplicates"]["studentVle"])
        self.assertEqual(reps[1]["duplicates"]["studentVle"], {"identical": 1, "conflicting": 1})
        self.assertIn("duplicate_conflict:studentVle", reps[1]["blocking"])

    def test_bad_streamed_files_are_refused_like_the_in_memory_loader(self):
        d = synthetic(self)
        p = d / "data" / "studentVle.csv"
        p.write_bytes(b"\xff\xfe")
        with self.assertRaises(ad.Refused):
            ad.load_tables(d / "data", stream_vle=True)
        d = synthetic(self)
        p = d / "data" / "studentVle.csv"
        p.write_text(p.read_text(encoding="utf-8").replace("sum_click", "clicks", 1), encoding="utf-8")
        with self.assertRaises(ad.Refused):
            ad.load_tables(d / "data", stream_vle=True)

    def test_memory_stays_bounded_while_in_memory_loading_grows_with_rows(self):
        d = tmpdir(self)
        T = ms.build(per=250, pool=5000)
        ms.write(d / "data", T)
        peaks = {}
        for stream in (True, False):
            tracemalloc.start()
            ad.load_tables(d / "data", stream_vle=stream)
            peaks[stream] = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
        self.assertLess(peaks[True], 0.6 * peaks[False])

    def test_scaled_synthetic_throughput(self):
        d = tmpdir(self)
        T = ms.build(per=600, pool=12000)
        ms.write(d / "data", T)
        n = len(T["studentVle"])
        t = time.perf_counter()
        tb, man, iss = ad.load_tables(d / "data", stream_vle=True)
        rep = ad.integrity(tb, iss)
        dt = time.perf_counter() - t
        self.assertGreater(n, 100000)
        self.assertEqual(man["files"][5]["rows"], n)
        self.assertLess(dt, 120)
        self.assertEqual(rep["blocking"], [])


class ResearchPath(tg.Base):
    """The gated path for a non-synthetic release, exercised with SYNTHETIC FIXTURE FILES and test evidence records (no real data exists here)."""

    def setUp(self):
        super().setUp()
        self.data = tmpdir(self)
        ms.write(self.data / "data", ms.build(per=60, pool=300))
        self.man = ad.load_tables(self.data / "data")[1]["dataset_manifest_sha256"]
        self.saved = dict(tg.ART)
        tg.ART["DATASET_PINNED"] = {"dataset_manifest_sha256": self.man}
        self.addCleanup(lambda: (tg.ART.clear(), tg.ART.update(self.saved)))
        self.ev = self.evidence()
        self.req = {"mode": "RESEARCH", "dataset_manifest_sha256": self.man, "protocol_sha256": tg.PROT, "selection_sha256": tg.SEL, "dataset_version": tg.DSVER}
        self.kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=1, min_cell=3, data_kind="RESEARCH_AUTHORIZED")

    def go(self, research, work="w"):
        return wf.run(self.data / "data", self.data / work, research=research, **self.kw)

    def test_authorized_pinned_release_runs_end_to_end_and_is_not_marked_synthetic(self):
        research = {"evidence": self.ev, "ctx": self.ctx, "request": self.req}
        with self.assertRaises(wf.Refused) as cm:
            self.go(research, "unbound")
        self.assertEqual(str(cm.exception), "features_prepared_evidence_mismatch")  # S5 without S4's own output is refused
        tg.ART["FEATURES_PREPARED"] = wf.run(self.data / "data", self.data / "s4", research=research, phase="features", **self.kw)
        self.ev = self.evidence()
        self.kw["ledger_root"] = self.data / "ledger"  # v1.13 R12-03: research custody needs a configured holdout ledger
        res = self.go({"evidence": self.ev, "ctx": self.ctx, "request": self.req})
        self.assertEqual(res["record"]["data_kind"], "RESEARCH_AUTHORIZED")
        self.assertTrue(res["rows"])

    def test_missing_revoked_or_mismatched_authorization_stops_before_any_output(self):
        for name, research in (("none", None), ("empty", {"evidence": {}, "ctx": self.ctx, "request": self.req}),
                               ("pin", {"evidence": self.ev, "ctx": self.ctx, "request": dict(self.req, dataset_manifest_sha256="7" * 64)}),
                               ("version", {"evidence": self.ev, "ctx": self.ctx, "request": dict(self.req, dataset_version="X")})):
            with self.subTest(name):
                with self.assertRaises(wf.Refused):
                    self.go(research, "w_" + name)
                self.assertFalse((self.data / ("w_" + name)).exists())
        self.ctx["revoked"] = {self.ev["G_ML_03_AUTHORIZED"]["decision_record_sha256"]}
        with self.assertRaises(wf.Refused):
            self.go({"evidence": self.ev, "ctx": self.ctx, "request": self.req}, "w_rev")

    def test_data_changed_after_pinning_is_refused(self):
        with open(self.data / "data" / "courses.csv", "a", encoding="utf-8") as f:
            f.write('"ZZZ","2013B","10"\n')
        with self.assertRaises(wf.Refused) as cm:
            self.go({"evidence": self.ev, "ctx": self.ctx, "request": self.req}, "w_chg")
        self.assertEqual(str(cm.exception), "dataset_does_not_match_pinned_release")

    def test_ingestion_itself_refuses_a_research_release_without_authorization(self):
        sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "normalize"))
        import ingest
        rel = self.data / "rel"
        wf.write_release([], rel, "RESEARCH_AUTHORIZED", self.man)
        out = ingest.run(rel, self.data / "o", workspace=self.data)
        self.assertEqual((out["status"], out["error"]["code"]), ("ABORTED", "E-NOT-SYNTHETIC"))
        out = ingest.run(rel, self.data / "o2", workspace=self.data, research={"evidence": {}, "ctx": self.ctx, "request": self.req})
        self.assertEqual(out["status"], "ABORTED")


if __name__ == "__main__":
    unittest.main()
