"""v1.12 R-04 (holdout custody ledger) and R-06 (stage boundaries in the research entry point). SYNTHETIC data only."""
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_synthetic_research as demo  # noqa: E402
import make_synthetic as ms  # noqa: E402
import research_run as rr  # noqa: E402
import workflow as wf  # noqa: E402


class Ledger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="qlg"))
        cls.ledger = cls.out / "ledger-elsewhere"
        cls.copy = cls.out / "custody-copy"

        def snapshot_custody(cfg):  # an attacker copies the untouched custody tree BEFORE the single evaluation
            shutil.copytree(cfg["custody_root"], cls.copy)
        with redirect_stdout(io.StringIO()) as buf:
            demo.main(cls.out, ledger_root=cls.ledger, before_evaluate=snapshot_custody)
        cls.printed = buf.getvalue()
        cls.d = cls.out / "dev" / "research"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def args(self):
        L = lambda n: json.loads((self.d / n).read_text(encoding="utf-8"))  # noqa: E731
        return ms.CALENDAR, L("../../protocol.json") if False else json.loads((self.out / "protocol.json").read_text(encoding="utf-8")), L("lock-record.json"), L("freeze-record.json")

    def test_first_evaluation_claims_the_independent_ledger(self):
        self.assertIn("SYNTHETIC_DEMONSTRATION_NOT_A_RESEARCH_RESULT", self.printed)
        claims = list(self.ledger.glob("holdout-*.claim.json"))
        self.assertEqual(len(claims), 1)
        self.assertIn("selection_sha256", claims[0].read_text(encoding="utf-8"))

    def test_a_copied_custody_tree_cannot_reset_the_single_use(self):
        cal, prot, lock, fr = self.args()
        with self.assertRaises(wf.Refused) as cm:
            wf.custodian_evaluate(self.copy, cal, prot, lock, fr, demo.SYN_RUN, "2027-01-12", ledger_root=self.ledger)
        self.assertEqual(str(cm.exception), "holdout_already_used")

    def test_restart_after_marker_loss_is_still_refused_by_the_ledger(self):
        cal, prot, lock, fr = self.args()
        marker = self.copy / "vault" / "holdout-used.marker"
        marker.unlink(missing_ok=True)
        log = self.copy / "vault" / "access-log.jsonl"
        log.write_text("", encoding="utf-8")
        with self.assertRaises(wf.Refused):
            wf.custodian_evaluate(self.copy, cal, prot, lock, fr, demo.SYN_RUN, "2027-01-12", ledger_root=self.ledger)

    def test_identity_ignores_protocol_selection_and_custody_directory(self):
        payload, crec = wf._load_custody(self.copy)
        a = wf.ledger_identity(crec, payload)
        self.assertEqual(a, wf.ledger_identity(dict(crec, custody_sha256="x" * 64, inputs_binding_sha256="y" * 64), payload))
        self.assertNotEqual(a, wf.ledger_identity(dict(crec, dataset_manifest_sha256="z" * 64), payload))

    def test_concurrent_claims_have_exactly_one_winner(self):
        led = self.out / "race"
        res = []

        def go():
            try:
                wf._ledger_claim(led, "ab" * 32, {"x": 1})
                res.append("won")
            except wf.Refused:
                res.append("lost")
        ts = [threading.Thread(target=go) for _ in range(12)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(res), ["lost"] * 11 + ["won"])


class StageBoundaries(unittest.TestCase):
    def test_prepare_only_stages_the_matrix_and_partition_promotes_it_after_hash_check(self):
        out = Path(tempfile.mkdtemp(prefix="qsb"))
        try:
            ms.write(out / "data", ms.build(per=140, pool=900))
            cfg = demo.config(out)
            rr.stage_prepare(cfg)
            d = out / "dev" / "research"
            self.assertTrue((d / "dev-matrix.staged.json").exists())
            self.assertFalse((d / "dev-matrix.json").exists())  # not usable for training before the S5 boundary
            (d / "dev-matrix.staged.json").write_text((d / "dev-matrix.staged.json").read_text(encoding="utf-8").replace("0", "1", 1), encoding="utf-8")
            with self.assertRaises(rr.Refused) as cm:
                rr.stage_partition(cfg)
            self.assertEqual(str(cm.exception), "dev_matrix_hash_mismatch")
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_research_lock_without_authorization_is_refused(self):
        real = wf._load_custody
        wf._load_custody = lambda root: ({"design": {}, "srows": []}, {"data_kind": "RESEARCH_AUTHORIZED"})
        try:
            with self.assertRaises(wf.Refused) as cm:
                wf.custodian_lock("x", {}, {}, 300, "0" * 64, None, "2027-01-05")
            self.assertEqual(str(cm.exception), "lock_not_authorized:run_required")
            with self.assertRaises(wf.Refused) as cm:
                wf.custodian_lock("x", {}, {}, 300, "0" * 64, None, "2027-01-05", run={"evidence": {}, "ctx": {"dataset_id": "OULAD"}, "request": {"mode": "RESEARCH"}})
            self.assertIn("lock_not_authorized:evidence_unmet", str(cm.exception))
        finally:
            wf._load_custody = real

    def test_protocol_must_name_the_availability_policy_that_was_applied(self):
        with self.assertRaises(rr.Refused) as cm:
            rr._check_policy_binding({"availability_policy_sha256": "a" * 64}, {"policy_sha256": "b" * 64})
        self.assertEqual(str(cm.exception), "availability_policy_not_the_applied_policy")
        rr._check_policy_binding({"availability_policy_sha256": "b" * 64}, {"policy_sha256": "b" * 64})

    def test_synthetic_chain_binds_the_applied_policy_hash_in_the_protocol(self):
        out = Path(tempfile.mkdtemp(prefix="qpb"))
        try:
            with redirect_stdout(io.StringIO()):
                demo.main(out)
            info = json.loads((out / "dev" / "research" / "prepare-record.json").read_text(encoding="utf-8"))
            prot = json.loads((out / "protocol.json").read_text(encoding="utf-8"))
            self.assertEqual(prot["availability_policy_sha256"], info["policy_sha256"])
        finally:
            shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
