"""v1.9 research entry point: the full synthetic chain through the CLI stages, provenance of the model artifact, refusals without authorization."""
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_synthetic_research as demo  # noqa: E402
import research_run as rr  # noqa: E402
import workflow as wf  # noqa: E402


class SyntheticChain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="qrr"))
        buf = io.StringIO()
        with redirect_stdout(buf):
            demo.main(cls.out)
        cls.printed = buf.getvalue()
        cls.d = cls.out / "dev" / "research"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_the_chain_produces_labelled_synthetic_outputs_and_a_second_evaluation_is_refused(self):
        self.assertIn("SYNTHETIC_DEMONSTRATION_NOT_A_RESEARCH_RESULT", self.printed)
        self.assertIn("second evaluation refused: holdout_already_used", self.printed)
        for n in ("prepare-record.json", "lock-record.json", "development-result.json", "freeze-record.json", "holdout-report.json", "model-artifact.json", "experiment-log.jsonl"):
            self.assertTrue((self.d / n).exists(), n)

    def test_model_artifact_hash_and_provenance(self):
        raw = (self.d / "model-artifact.json").read_bytes()
        side = (self.d / "model-artifact.json.sha256").read_text(encoding="utf-8").split()[0]
        self.assertEqual(hashlib.sha256(raw).hexdigest(), side)
        prov = json.loads(raw)["provenance"]
        self.assertEqual((prov["scope"], prov["research_result"]), ("SYNTHETIC_TEST_EVIDENCE", False))
        lock = json.loads((self.d / "lock-record.json").read_text(encoding="utf-8"))
        fr = json.loads((self.d / "freeze-record.json").read_text(encoding="utf-8"))
        self.assertEqual((prov["protocol_sha256"], prov["lock_sha256"], prov["selection_sha256"]), (lock["protocol_sha256"], lock["lock_sha256"], fr["selection_sha256"]))
        self.assertIn("NOT_PRODUCTION_VALIDATED", prov["intended_use"])

    def test_the_experiment_log_is_a_valid_hash_chain_and_holds_no_identifiers(self):
        import models
        self.assertTrue(models.verify_log(str(self.d / "experiment-log.jsonl")))
        self.assertNotIn("AAA.", (self.d / "experiment-log.jsonl").read_text(encoding="utf-8"))

    def test_development_workspace_and_custody_are_separate_trees(self):
        self.assertTrue((self.out / "custody" / "vault").is_dir())
        self.assertFalse([p for p in (self.out / "dev").rglob("*") if p.name in ("vault", "staging", "ingested", "release")])
        self.assertEqual(wf._real(self.out / "dev") in wf._real(self.out / "custody").parents, False)

    def test_holdout_report_is_aggregate_only(self):
        rep = json.loads((self.d / "holdout-report.json").read_text(encoding="utf-8"))
        self.assertNotIn("AAA.2014", json.dumps(rep))
        self.assertTrue(rep["evaluation"]["single_use"])
        self.assertFalse(rep["authorization"]["research_result"])


class Refusals(unittest.TestCase):
    def cfg(self, **over):
        c = demo.config(tempfile.mkdtemp(prefix="qrr2"))
        self.addCleanup(shutil.rmtree, Path(c["work_dir"]).parent, True)
        c.update(over)
        return c

    def test_status_lists_exact_blockers_without_processing_data(self):
        c = self.cfg(data_kind="RESEARCH_AUTHORIZED", run={"evidence": {}, "ctx": {"dataset_id": "OULAD", "dataset_version": "NOT_PINNED"}, "request": {"mode": "RESEARCH"}})
        st = rr.stage_status(c)
        self.assertEqual(st["authentication"], "NOT_PERFORMED")
        s4 = next(s for s in st["stages"] if s["stage"] == "S4_TARGET_FEATURE_PREPARATION")
        self.assertFalse(s4["may_start"])
        self.assertTrue(s4["authorization_blockers"] or s4["readiness_blockers"])
        self.assertFalse((Path(c["work_dir"]).exists()))

    def test_research_prepare_without_authorization_is_refused_before_reading_data(self):
        c = self.cfg(data_kind="RESEARCH_AUTHORIZED", run={"evidence": {}, "ctx": {"dataset_id": "OULAD", "dataset_version": "x"}, "request": {"mode": "RESEARCH"}})
        with self.assertRaises(wf.Refused):
            rr.stage_prepare(c)
        self.assertFalse(Path(c["work_dir"]).exists())
        self.assertFalse(Path(c["custody_root"]).exists())

    def test_cli_returns_a_refusal_code_not_a_traceback(self):
        c = self.cfg(data_kind="REAL")
        p = Path(c["work_dir"]).parent / "cfg.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(c), encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = rr.main(["prepare", "--config", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("real_data_not_authorized", buf.getvalue())

    def test_malformed_authorization_is_refused(self):
        for bad in ({}, {"evidence": {}}, "nonexistent.json"):
            with self.assertRaises((rr.Refused, FileNotFoundError, wf.Refused)):
                rr.stage_status(self.cfg(run=bad))


if __name__ == "__main__":
    unittest.main()
