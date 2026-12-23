"""v1.11 QA-20-05: the research authorization checker discovers and validates real decision-record files instead of using hard-coded empty inputs.
Each case builds a temporary evidence root; nothing here is a real approval."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import evidence_discovery as disc  # noqa: E402
import gate  # noqa: E402
import research_env as renv  # noqa: E402

NOW = "2026-12-06"
PURPOSE = "retrospective_portability_withdrawal_day28"
ALL = list(gate.STAGE_IDS)


def record(item_, **kw):
    item = item_
    rec = {"schema": gate.RECORD_SCHEMA, "item": item, "action": gate.ITEMS[item][1], "purpose": PURPOSE, "dataset_id": "OULAD", "dataset_version": "NOT_PINNED", "applies_to": ALL,
           "authority": "Ahmed", "authority_role": gate.ITEMS[item][2], "basis": "chat_asserted_unsigned", "decision": "APPROVED", "issued_on": "2026-12-06", "expires_on": None,
           "artifact_sha256": None}
    rec.update(kw)
    return rec


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="evd")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.rdir = Path(self.root, "planning", "decisions", "records")
        self.rdir.mkdir(parents=True)
        self.registry({"Ahmed": ["PRODUCT_OWNER"]})
        self.revocations([])

    def registry(self, auth):
        Path(self.root, "planning", "decisions", "authority_registry.json").write_text(json.dumps({"schema": "qisha-authority-registry/1", "basis": "test", "authorities": auth}), encoding="utf-8")

    def revocations(self, hashes):
        Path(self.root, "planning", "decisions", "revocations.json").write_text(json.dumps({"schema": "qisha-revocations/1", "revoked_record_sha256": hashes}), encoding="utf-8")

    def put(self, name, obj, raw=None):
        p = self.rdir / name
        p.write_bytes(raw if raw is not None else json.dumps(obj, sort_keys=True).encode("utf-8"))
        return p

    def both(self, **kw):
        self.put("env.record.json", record("RESEARCH_ENV_AUTHORIZED", **kw))
        self.put("dep.record.json", record("DEPENDENCY_AMENDMENT_APPROVED", **kw))

    def run_report(self):
        return disc.report(self.root, NOW)

    def why(self, rep, name):
        return next(f["why"] for f in rep["files"] if f["path"].endswith(name))


class Discovery(Base):
    def test_valid_records_on_file_authorize_the_environment_and_nothing_else(self):
        self.both()
        rep = self.run_report()
        self.assertTrue(rep["environment_authorization"]["authorized"])
        self.assertEqual(sorted(rep["verified_items"]), ["DEPENDENCY_AMENDMENT_APPROVED", "RESEARCH_ENV_AUTHORIZED"])
        self.assertEqual({v["basis"] for v in rep["verified_items"].values()}, {"chat_asserted_unsigned"})
        self.assertFalse(any(s["may_start"] for s in rep["stages"]))
        self.assertEqual(rep["authentication"], "NOT_PERFORMED")
        self.assertNotIn("RESEARCH_ENV_AUTHORIZED", rep["items_still_unmet"])

    def test_no_records_means_exact_dynamic_blockers_not_a_fixed_answer(self):
        rep = self.run_report()
        self.assertFalse(rep["environment_authorization"]["authorized"])
        self.assertEqual({b["item"] for b in rep["environment_authorization"]["blockers"]}, {"RESEARCH_ENV_AUTHORIZED", "DEPENDENCY_AMENDMENT_APPROVED"})
        before = set(rep["items_still_unmet"])
        self.both()
        after = set(self.run_report()["items_still_unmet"])
        self.assertEqual(before - after, {"RESEARCH_ENV_AUTHORIZED"})  # the report changes with the evidence on file (DEPENDENCY_AMENDMENT is not a stage item)

    def test_the_committed_repository_evidence_authorizes_only_the_environment(self):
        rep = disc.report(str(ROOT), NOW)
        self.assertTrue(rep["environment_authorization"]["authorized"])
        self.assertEqual(sorted(rep["verified_items"]), ["DEPENDENCY_AMENDMENT_APPROVED", "RESEARCH_ENV_AUTHORIZED"])
        self.assertTrue({"RIGHTS_RECEIPT", "DATASET_ACCESS_AUTHORIZED", "G_ML_03_AUTHORIZED", "AI_R02_AUTHORIZED", "T01_R_AUTHORIZED"} <= set(rep["items_still_unmet"]))
        self.assertFalse(any(s["may_start"] for s in rep["stages"]))
        self.assertFalse(any(c["may_start"] for c in rep["candidates"]))

    def test_prose_templates_and_pending_documents_are_reported_but_never_evidence(self):
        self.both()
        (self.rdir / "note.md").write_text("Ahmed approved everything", encoding="utf-8")
        self.put("tpl.record.TEMPLATE.json", {"item": "RESEARCH_ENV_AUTHORIZED", "decision": "PENDING_NOT_SIGNED"})
        rep = self.run_report()
        self.assertIn("not_a_decision_record_file", self.why(rep, "note.md"))
        self.assertIn("not_a_decision_record_file", self.why(rep, "tpl.record.TEMPLATE.json"))
        self.assertEqual(sorted(rep["verified_items"]), ["DEPENDENCY_AMENDMENT_APPROVED", "RESEARCH_ENV_AUTHORIZED"])

    def test_a_pending_or_rejected_record_never_counts(self):
        for decision in ("PENDING_NOT_SIGNED", "REJECTED", "NOT_APPROVED", "REVOKED"):
            self.setUp()
            self.both(decision=decision)
            rep = self.run_report()
            self.assertFalse(rep["environment_authorization"]["authorized"], decision)

    def test_expired_not_yet_valid_and_malformed_dates_are_rejected(self):
        for kw, reason in (({"expires_on": "2026-12-05"}, "record_expired"), ({"issued_on": "2026-12-07"}, "record_not_yet_valid"), ({"issued_on": "06/12/2026"}, "date_invalid")):
            self.setUp()
            self.both(**kw)
            rep = self.run_report()
            self.assertFalse(rep["environment_authorization"]["authorized"])
            self.assertEqual(self.why(rep, "env.record.json"), reason)
        self.setUp()
        self.both(expires_on="2026-12-06")  # valid through the expiry day
        self.assertTrue(self.run_report()["environment_authorization"]["authorized"])

    def test_scope_purpose_dataset_and_stage_must_match(self):
        for kw, reason in (({"purpose": "something_else"}, "purpose_mismatch"), ({"dataset_id": "OTHER"}, "dataset_or_version_mismatch"), ({"dataset_version": "v9"}, "dataset_or_version_mismatch"),
                           ({"applies_to": ["S8_HOLDOUT_EVALUATION"]}, "stage_not_covered")):
            self.setUp()
            self.both(**kw)
            rep = self.run_report()
            self.assertFalse(rep["environment_authorization"]["authorized"], kw)
            res = next(f for f in rep["files"] if f["path"].endswith("env.record.json"))["stage_results"]
            self.assertIn(reason, res["S3_RESEARCH_AUTHORIZATION"])

    def test_authority_must_be_registered_for_the_required_role(self):
        self.both(authority="Mallory")
        self.assertFalse(self.run_report()["environment_authorization"]["authorized"])
        self.setUp()
        self.both()
        self.registry({"Ahmed": ["ML_ENGINEER"]})
        rep = self.run_report()
        self.assertEqual(self.why(rep, "env.record.json"), "authority_not_registered_for_role")
        self.setUp()
        self.both(authority_role="ML_ENGINEER")
        self.assertFalse(self.run_report()["environment_authorization"]["authorized"])

    def test_missing_or_malformed_authority_registry_authorizes_nothing_and_says_why(self):
        self.both()
        os.unlink(Path(self.root, "planning", "decisions", "authority_registry.json"))
        rep = self.run_report()
        self.assertFalse(rep["environment_authorization"]["authorized"])
        self.assertFalse(rep["scan"]["authority_registry"]["valid"])
        self.registry({"Ahmed": ["PRODUCT_OWNER"]})
        Path(self.root, "planning", "decisions", "authority_registry.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.run_report()["scan"]["authority_registry"]["reason"], "not_valid_json")

    def test_revocation_by_hash_is_honoured(self):
        self.both()
        h = next(f["sha256"] for f in self.run_report()["files"] if f["path"].endswith("env.record.json"))
        self.revocations([h])
        rep = self.run_report()
        self.assertFalse(rep["environment_authorization"]["authorized"])
        self.assertEqual(self.why(rep, "env.record.json"), "record_revoked")

    def test_a_basis_weaker_than_the_item_requires_is_rejected(self):
        self.put("rights.record.json", record("RIGHTS_RECEIPT", authority_role="RIGHTS_AUTHORITY"))
        self.registry({"Ahmed": ["PRODUCT_OWNER", "RIGHTS_AUTHORITY"]})
        rep = self.run_report()
        self.assertEqual(self.why(rep, "rights.record.json"), "basis_too_weak_for_item")
        self.assertIn("RIGHTS_RECEIPT", rep["items_still_unmet"])
        self.put("badbasis.record.json", record("RESEARCH_ENV_AUTHORIZED", basis="verbal"))
        self.assertEqual(self.why(self.run_report(), "badbasis.record.json"), "basis_not_recorded")

    def test_malformed_unknown_and_artifact_claiming_records_are_rejected(self):
        self.put("junk.record.json", None, raw=b"\xff\xfe not json")
        self.put("arr.record.json", None, raw=b"[1,2,3]")
        self.put("unknownitem.record.json", dict(record("RESEARCH_ENV_AUTHORIZED"), item="NOT_AN_ITEM"))
        self.put("extra.record.json", dict(record("RESEARCH_ENV_AUTHORIZED"), surprise=1))
        self.put("art.record.json", record("RESEARCH_ENV_AUTHORIZED", artifact_sha256="a" * 64))
        rep = self.run_report()
        self.assertEqual(self.why(rep, "junk.record.json"), "not_valid_json")
        self.assertEqual(self.why(rep, "arr.record.json"), "record_not_an_object")
        self.assertEqual(self.why(rep, "unknownitem.record.json"), "item_unknown")
        self.assertIn("record_schema_invalid", self.why(rep, "extra.record.json"))
        self.assertIn("artifact_claimed_by_decision_item", self.why(rep, "art.record.json"))
        self.assertFalse(rep["environment_authorization"]["authorized"])

    def test_evidence_is_re_verified_at_use_time_so_a_later_edit_breaks_it(self):
        self.both()
        found = disc.discover(self.root, NOW, PURPOSE, "OULAD", "NOT_PINNED")
        self.assertTrue(renv.authorization(found["evidence"], found["ctx"])["authorized"])
        p = self.rdir / "env.record.json"
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["decision"] = "APPROVED"
        doc["issued_on"] = "2026-01-01"
        p.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")  # edited after discovery
        auth = renv.authorization(found["evidence"], found["ctx"])
        self.assertFalse(auth["authorized"])
        self.assertEqual(auth["blockers"][0]["why"], "decision_record_hash_mismatch")

    def test_the_valid_candidate_with_the_latest_issue_date_is_chosen(self):
        self.put("old.record.json", record("RESEARCH_ENV_AUTHORIZED", issued_on="2026-11-01"))
        self.put("new.record.json", record("RESEARCH_ENV_AUTHORIZED", issued_on="2026-12-01"))
        self.put("bad.record.json", record("RESEARCH_ENV_AUTHORIZED", issued_on="2026-12-05", decision="REJECTED"))
        rep = self.run_report()
        self.assertTrue(rep["verified_items"]["RESEARCH_ENV_AUTHORIZED"]["record"].endswith("new.record.json"))

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlink support")
    def test_a_linked_record_file_is_never_read(self):
        self.both()
        target = Path(self.root, "outside.record.json")
        target.write_text(json.dumps(record("RIGHTS_RECEIPT")), encoding="utf-8")
        try:
            os.symlink(target, self.rdir / "link.record.json")
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a symbolic link here")
        rep = self.run_report()
        self.assertEqual(self.why(rep, "link.record.json"), "not_a_regular_file_or_is_a_link")

    def test_environment_creation_refuses_without_discovered_approval_and_without_cpython_313(self):
        if sys.version_info[:2] == (3, 13):  # v1.22: this test presumes a different interpreter; under 3.13 (the service environment) the last step would really create an environment
            self.skipTest("test presumes an interpreter other than CPython 3.13; run this layer with the default interpreter")
        found = disc.discover(self.root, NOW, PURPOSE, "OULAD", "NOT_PINNED")
        target = os.path.join(self.root, "venv")
        with self.assertRaises(renv.Refused) as cm:
            renv.create(target, ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt", sys.executable, found["evidence"], found["ctx"])
        self.assertIn("environment_not_authorized", str(cm.exception))
        self.both()
        found = disc.discover(self.root, NOW, PURPOSE, "OULAD", "NOT_PINNED")
        lock = ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt"
        with self.assertRaises(renv.Refused) as cm:
            renv.create(target, lock, sys.executable, found["evidence"], found["ctx"])
        self.assertIn("dependency_amendment_not_bound_to_lock", str(cm.exception))  # v1.13 R12-06
        self.put("dep.record.json", record("DEPENDENCY_AMENDMENT_APPROVED", artifact_sha256=hashlib.sha256(lock.read_bytes()).hexdigest()))
        found = disc.discover(self.root, NOW, PURPOSE, "OULAD", "NOT_PINNED", artifact_root=str(ROOT), artifacts=dict(disc.LOCK_ARTIFACTS))
        with self.assertRaises(renv.Refused) as cm:
            renv.create(target, lock, sys.executable, found["evidence"], found["ctx"])
        self.assertTrue(str(cm.exception).startswith("interpreter_not_cpython_3_13") or sys.version_info[:2] == (3, 13))
        self.assertFalse(os.path.exists(target))


if __name__ == "__main__":
    unittest.main()
