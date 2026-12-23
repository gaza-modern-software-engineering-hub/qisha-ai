"""v1.14: two records of one item with different stage scopes are each used for the stage they verify; scope is never widened."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "pipeline" / "l2" / "training"))
import evidence_discovery as disc  # noqa: E402

PURPOSE = "retrospective_portability_withdrawal_day28"


class PerStageSelection(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.rec = self.root / "planning" / "decisions" / "records"
        self.rec.mkdir(parents=True)
        d = self.rec.parent
        (d / "authority_registry.json").write_text(json.dumps({"schema": "qisha-authority-registry/1", "basis": "test", "note": "TEST", "authorities": {"TestRights": ["RIGHTS_AUTHORITY"]}}), encoding="utf-8")
        (d / "revocations.json").write_text(json.dumps({"schema": "qisha-revocations/1", "revoked_record_sha256": []}), encoding="utf-8")

    def record(self, name, version, stages):
        body = {"schema": "qisha-decision-record/1", "item": "RIGHTS_RECEIPT", "action": "grant_rights_for_research_use", "authority": "TestRights", "authority_role": "RIGHTS_AUTHORITY",
                "basis": "signed", "purpose": PURPOSE, "dataset_id": "OULAD", "dataset_version": version, "applies_to": stages, "decision": "APPROVED",
                "issued_on": "2026-12-08", "expires_on": None, "artifact_sha256": None}
        (self.rec / (name + ".record.json")).write_text(json.dumps(body), encoding="utf-8")

    def blockers(self):
        out = disc.report(str(self.root), "2026-12-08", dataset_version="v-pinned")
        return {s["stage"]: {b["item"] for b in s["authorization_blockers"]} for s in out["stages"]}

    def test_each_stage_uses_the_record_that_covers_it(self):
        self.record("a-s1", "NOT_PINNED", ["S1_ACQUISITION_INSPECTION"])
        self.record("b-s2", "v-pinned", ["S2_G_ML_02_ASSESSMENT"])
        got = self.blockers()
        self.assertNotIn("RIGHTS_RECEIPT", got["S1_ACQUISITION_INSPECTION"])
        self.assertNotIn("RIGHTS_RECEIPT", got["S2_G_ML_02_ASSESSMENT"])
        self.assertIn("RIGHTS_RECEIPT", got["S3_RESEARCH_AUTHORIZATION"])  # neither record covers S3

    def test_a_record_for_another_version_does_not_cover_s2(self):
        self.record("a-s1", "NOT_PINNED", ["S1_ACQUISITION_INSPECTION"])
        self.record("b-s2", "v-other", ["S2_G_ML_02_ASSESSMENT"])
        self.assertIn("RIGHTS_RECEIPT", self.blockers()["S2_G_ML_02_ASSESSMENT"])


if __name__ == "__main__":
    unittest.main()
