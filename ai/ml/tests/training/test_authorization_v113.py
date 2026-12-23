"""v1.13 Task 1 regression tests: the NOT_PINNED stage, fail-closed authority/revocation information, lock-bound dependency discovery and the derived
(not hard-coded) acquisition/training flags of the activation checker. All fixtures are synthetic; every record is TEST-only."""
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import evidence_discovery as disc  # noqa: E402
import gate  # noqa: E402

LOCK = ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt"
LOCK_SHA = hashlib.sha256(LOCK.read_bytes()).hexdigest()


def rec(item, **over):
    desc, action, role, _p, basis = gate.ITEMS[item]
    r = {"schema": gate.RECORD_SCHEMA, "item": item, "action": action, "purpose": "retrospective_portability_withdrawal_day28", "dataset_id": "OULAD", "dataset_version": "NOT_PINNED", "applies_to": list(gate.STAGE_IDS),
         "authority": "A", "authority_role": role, "basis": "signed", "decision": "APPROVED", "issued_on": "2026-12-06", "expires_on": None, "artifact_sha256": None}
    r.update(over)
    return r


def tree(records, registry=True, revocations=True):
    d = Path(tempfile.mkdtemp(prefix="v113auth"))
    (d / "planning" / "decisions" / "records").mkdir(parents=True)
    for name, r in records.items():
        (d / "planning" / "decisions" / "records" / (name + ".record.json")).write_text(json.dumps(r), encoding="utf-8")
    if registry:
        (d / "planning" / "decisions" / "authority_registry.json").write_text(json.dumps({"schema": "qisha-authority-registry/1", "authorities": {"A": ["RIGHTS_AUTHORITY", "PRODUCT_OWNER"]}}), encoding="utf-8")
    if revocations:
        (d / "planning" / "decisions" / "revocations.json").write_text(json.dumps({"schema": "qisha-revocations/1", "revoked_record_sha256": []}), encoding="utf-8")
    return d


def verdict(d, item, version="NOT_PINNED", stage="S1_ACQUISITION_INSPECTION"):
    found = disc.discover(str(d), "2026-12-06", "retrospective_portability_withdrawal_day28", "OULAD", version)
    f = [x for x in found["files"] if x.get("item") == item][0]
    return f["stage_results"].get(stage), f


class NotPinnedStage(unittest.TestCase):
    def test_s1_records_naming_not_pinned_verify_at_s1_without_any_fingerprint(self):
        d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT", applies_to=["S1_ACQUISITION_INSPECTION"]),
                  "DATASET_ACCESS_AUTHORIZED.x": rec("DATASET_ACCESS_AUTHORIZED", applies_to=["S1_ACQUISITION_INSPECTION"])})
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT")[0], "VERIFIED")
        self.assertEqual(verdict(d, "DATASET_ACCESS_AUTHORIZED")[0], "VERIFIED")

    def test_after_pinning_a_not_pinned_rights_receipt_no_longer_covers_later_stages(self):
        d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT")})  # applies_to S1..S8, version NOT_PINNED
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT", "abc123", "S1_ACQUISITION_INSPECTION")[0], "VERIFIED")
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT", "abc123", "S2_G_ML_02_ASSESSMENT")[0], "dataset_or_version_mismatch")
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT", "abc123", "S8_HOLDOUT_EVALUATION")[0], "dataset_or_version_mismatch")

    def test_a_record_naming_the_pinned_version_covers_exactly_that_version(self):
        d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT", dataset_version="abc123")})
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT", "abc123", "S2_G_ML_02_ASSESSMENT")[0], "VERIFIED")
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT", "other999", "S2_G_ML_02_ASSESSMENT")[0], "dataset_or_version_mismatch")

    def test_dataset_independent_environment_decisions_survive_pinning(self):
        d = tree({"RESEARCH_ENV_AUTHORIZED.x": rec("RESEARCH_ENV_AUTHORIZED", basis="chat_asserted_unsigned")})
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(verdict(d, "RESEARCH_ENV_AUTHORIZED", "abc123", "S3_RESEARCH_AUTHORIZATION")[0], "VERIFIED")

    def test_s1_needs_no_dependency_approval_for_m2_to_m5(self):
        s1 = gate.evaluate_stage("S1_ACQUISITION_INSPECTION", {}, {}, "REAL_AUTHORIZED")
        self.assertNotIn("DEPENDENCY_AMENDMENT_APPROVED", [b["item"] for b in s1["authorization_blockers"] + s1["readiness_blockers"]])
        self.assertNotIn("DATASET_PINNED", [b["item"] for b in s1["authorization_blockers"] + s1["readiness_blockers"]])


class FailClosedAuthorityInformation(unittest.TestCase):
    def test_missing_or_corrupt_authority_registry_means_nothing_verifies(self):
        for registry in (False,):
            d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT")}, registry=registry)
            self.addCleanup(shutil.rmtree, d, True)
            why, f = verdict(d, "RIGHTS_RECEIPT")
            self.assertEqual(why, "authority_registry_unverifiable")
        d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT")})
        self.addCleanup(shutil.rmtree, d, True)
        (d / "planning" / "decisions" / "authority_registry.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT")[0], "authority_registry_unverifiable")

    def test_missing_or_corrupt_revocation_list_never_means_nothing_is_revoked(self):
        d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT")}, revocations=False)
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT")[0], "revocation_list_unverifiable")
        (d / "planning" / "decisions" / "revocations.json").write_text("[]", encoding="utf-8")
        self.assertEqual(verdict(d, "RIGHTS_RECEIPT")[0], "revocation_list_unverifiable")


class DependencyDiscovery(unittest.TestCase):
    def test_the_report_checks_the_dependency_record_against_the_actual_lock_file(self):
        d = tree({"DEPENDENCY_AMENDMENT_APPROVED.unbound": rec("DEPENDENCY_AMENDMENT_APPROVED", basis="chat_asserted_unsigned")})
        self.addCleanup(shutil.rmtree, d, True)
        (d / "env").mkdir()
        shutil.copy(LOCK, d / "env" / LOCK.name)
        rep = disc.report(str(d), "2026-12-06")
        m2 = [c for c in rep["candidates"] if c["id"] == "M2-logistic"][0]
        self.assertIn("DEPENDENCY_AMENDMENT_APPROVED", m2["blocking_items"])  # unbound -> M2 blocked
        (d / "planning" / "decisions" / "records" / "DEPENDENCY_AMENDMENT_APPROVED.bound.record.json").write_text(
            json.dumps(rec("DEPENDENCY_AMENDMENT_APPROVED", basis="chat_asserted_unsigned", artifact_sha256=LOCK_SHA)), encoding="utf-8")
        rep = disc.report(str(d), "2026-12-06")
        self.assertEqual(rep["verified_items"]["DEPENDENCY_AMENDMENT_APPROVED"]["record"].endswith("bound.record.json"), True)  # the artifact-bound record outranks the unbound one
        m2 = [c for c in rep["candidates"] if c["id"] == "M2-logistic"][0]
        self.assertNotIn("DEPENDENCY_AMENDMENT_APPROVED", m2["blocking_items"])
        (d / "env" / LOCK.name).write_bytes(LOCK.read_bytes() + b"# modified\n")  # a modified lock is not what was approved
        rep = disc.report(str(d), "2026-12-06")
        m2 = [c for c in rep["candidates"] if c["id"] == "M2-logistic"][0]
        self.assertIn("DEPENDENCY_AMENDMENT_APPROVED", m2["blocking_items"])


class CheckerFlags(unittest.TestCase):
    def run_checker(self, d):
        shutil.copytree(ROOT / "pipeline", d / "pipeline", ignore=shutil.ignore_patterns("__pycache__"))
        (d / "verification" / "l2").mkdir(parents=True)
        shutil.copy(ROOT / "verification" / "l2" / "check_research_activation.py", d / "verification" / "l2")
        out = subprocess.run([sys.executable, "-I", "-B", str(d / "verification" / "l2" / "check_research_activation.py"), "2026-12-06"], capture_output=True, text=True, cwd=str(d))
        return json.loads(out.stdout)

    def test_flags_are_derived_from_verified_records_not_hard_coded(self):
        d = tree({"RIGHTS_RECEIPT.x": rec("RIGHTS_RECEIPT")})
        self.addCleanup(shutil.rmtree, d, True)
        rep = self.run_checker(d)
        self.assertEqual((rep["real_data_acquired"], rep["model_trained_on_real_data"]), (False, False))
        self.assertIn("acquisition_and_training_basis", rep)


if __name__ == "__main__":
    unittest.main()
