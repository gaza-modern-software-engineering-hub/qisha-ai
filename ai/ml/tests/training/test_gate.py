"""v1.7 research activation gate: evidence must be real, hashed, bound and in date; stages are acyclic; no approval is ever invented.
All records here are SYNTHETIC test fixtures written to a temporary directory; they authenticate nobody."""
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
import gate  # noqa: E402

MAN, PROT, SEL = "1" * 64, "2" * 64, "3" * 64
ART = {"DATASET_PINNED": {"dataset_manifest_sha256": MAN}, "PROTOCOL_LOCKED": {"protocol_sha256": PROT}, "MODEL_SELECTION_FROZEN": {"selection_sha256": SEL}}
PURPOSE, DSID, DSVER, NOW = "retrospective_portability_withdrawal_day28", "OULAD", "TEST-RELEASE-1", "2027-01-10"
AUTH = {"Test Owner": ["PRODUCT_OWNER"], "Test Rights": ["RIGHTS_AUTHORITY"], "Test Reviewer": ["INDEPENDENT_REVIEWER"], "Test Engineer": ["ML_ENGINEER"]}
WHO = {"PRODUCT_OWNER": "Test Owner", "RIGHTS_AUTHORITY": "Test Rights", "INDEPENDENT_REVIEWER": "Test Reviewer", "ML_ENGINEER": "Test Engineer"}


def rm_link(p):
    try:
        os.unlink(p)
    except OSError:
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="qgate")
        self.ctx = {"evidence_root": self.d, "now": NOW, "purpose": PURPOSE, "dataset_id": DSID, "dataset_version": DSVER, "authorities": AUTH, "revoked": set(),
                    "artifact_root": self.d, "artifacts": {}}

    def art_for(self, item):
        raw = json.dumps(ART.get(item, {"item": item}), sort_keys=True).encode()
        if item == "DEPENDENCY_AMENDMENT_APPROVED":  # v1.12 R-07: bound to the exact (structurally complete) dependency lock file
            raw = (ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt").read_bytes()
        rel = "artifacts/" + item.lower() + ".json"
        os.makedirs(os.path.join(self.d, "artifacts"), exist_ok=True)
        with open(os.path.join(self.d, "artifacts", item.lower() + ".json"), "wb") as f:
            f.write(raw)
        self.ctx["artifacts"][item] = rel
        return hashlib.sha256(raw).hexdigest()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def record(self, name, **over):
        desc, action, role, _p, basis = gate.ITEMS[name]
        rec = {"schema": gate.RECORD_SCHEMA, "item": name, "action": action, "purpose": PURPOSE, "dataset_id": DSID, "dataset_version": DSVER,
               "applies_to": list(gate.STAGE_IDS), "authority": WHO[role], "authority_role": role, "basis": "signed", "decision": "APPROVED",
               "issued_on": "2027-01-01", "expires_on": "2027-12-31",
               "artifact_sha256": self.art_for(name) if (gate.ITEMS[name][3] is not None or name in gate.LOCK_BOUND_ITEMS) else None}
        rec.update(over)
        return rec

    def put(self, item, rec=None, raw=None, name=None):
        rec = self.record(item) if rec is None else rec
        raw = json.dumps(rec, sort_keys=True).encode() if raw is None else raw
        rel = name or (item.lower() + ".json")
        full = os.path.join(self.d, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(raw)
        return {"record_path": rel, "decision_record_sha256": hashlib.sha256(raw).hexdigest()}

    def evidence(self, names=None):
        return {n: self.put(n) for n in (names or gate.ITEMS)}

    def verify(self, item, entry, stage="S3_RESEARCH_AUTHORIZATION"):
        return gate.verify_item(item, entry, self.ctx, stage)[0]


class StageOrder(unittest.TestCase):
    def test_dependency_order_is_acyclic_and_a_downstream_gate_is_never_its_own_predecessor(self):
        self.assertEqual(gate.check_stage_order(), [])
        for sid in gate.STAGE_IDS:
            for n in gate.stage_items(sid):
                prod = gate.ITEMS[n][3]
                self.assertTrue(prod is None or gate.STAGE_ORDER[prod] < gate.STAGE_ORDER[sid], (sid, n))

    def test_preparation_stages_do_not_need_the_lock_they_help_to_build(self):
        for sid in ("S1_ACQUISITION_INSPECTION", "S2_G_ML_02_ASSESSMENT", "S3_RESEARCH_AUTHORIZATION", "S4_TARGET_FEATURE_PREPARATION",
                    "S5_TEMPORAL_PARTITIONING", "S6_PROTOCOL_LOCK"):
            self.assertNotIn("PROTOCOL_LOCKED", gate.stage_items(sid), sid)
        self.assertIn("PROTOCOL_LOCKED", gate.stage_items("S7_DEVELOPMENT_TRAINING"))
        self.assertIn("PROTOCOL_LOCKED", gate.stage_items("S8_HOLDOUT_EVALUATION"))

    def test_acquisition_and_assessment_do_not_depend_on_g_ml_03_and_g_ml_02_not_on_g_ml_03(self):
        for sid in ("S1_ACQUISITION_INSPECTION", "S2_G_ML_02_ASSESSMENT"):
            self.assertFalse({"G_ML_03_AUTHORIZED", "AI_R02_AUTHORIZED", "T01_R_AUTHORIZED", "G_ML_02_READY"} & set(gate.stage_items(sid)), sid)
        self.assertIn("G_ML_02_READY", gate.stage_items("S3_RESEARCH_AUTHORIZATION"))

    def test_holdout_needs_frozen_selection_and_reviewer_but_development_does_not_need_holdout_items(self):
        self.assertIn("MODEL_SELECTION_FROZEN", gate.stage_items("S8_HOLDOUT_EVALUATION"))
        self.assertIn("REVIEWER_AVAILABLE", gate.stage_items("S8_HOLDOUT_EVALUATION"))
        self.assertNotIn("MODEL_SELECTION_FROZEN", gate.stage_items("S7_DEVELOPMENT_TRAINING"))

    def test_stage_ids_match_the_reconciliation_register(self):
        text = (ROOT / "planning" / "gates" / "stage-reconciliation-v1.7.tsv").read_text(encoding="utf-8")
        for sid in gate.STAGE_IDS:
            self.assertIn(sid, text)


class Verification(Base):
    def test_valid_record_is_structurally_verified_and_says_nothing_about_a_person(self):
        self.assertIsNone(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED")))
        st = gate.evaluate_stage("S1_ACQUISITION_INSPECTION", self.evidence(), self.ctx)
        self.assertEqual((st["authentication"], st["acceptance"], st["execution"]), ("NOT_PERFORMED", "HUMAN_REVIEW_REQUIRED", "NOT_PERFORMED_BY_GATE"))

    def test_missing_malformed_and_legacy_shapes_fail_closed(self):
        for bad in (None, {}, [], "x", 5, {"record_path": "a.json"}, {"decision_record_sha256": "a" * 64},
                    {"status": "APPROVED", "authority": "Test Owner", "basis": "signed", "decision_record_sha256": "a" * 64},
                    dict(self.put("G_ML_03_AUTHORIZED"), extra=1)):
            with self.subTest(repr(bad)[:40]):
                self.assertEqual(self.verify("G_ML_03_AUTHORIZED", bad), "evidence_missing_or_malformed")
        self.assertEqual(self.verify("NOPE", self.put("G_ML_03_AUTHORIZED")), "item_unknown")

    def test_hash_shaped_string_without_a_file_is_fabricated_evidence(self):
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", {"record_path": "nowhere.json", "decision_record_sha256": "a" * 64}), "record_file_missing")
        e = self.put("G_ML_03_AUTHORIZED")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", dict(e, decision_record_sha256="b" * 64)), "decision_record_hash_mismatch")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", dict(e, decision_record_sha256="ABC")), "decision_record_hash_malformed")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", dict(e, decision_record_sha256="A" * 64)), "decision_record_hash_malformed")

    def test_tampering_after_hashing_is_detected(self):
        e = self.put("G_ML_03_AUTHORIZED")
        p = os.path.join(self.d, e["record_path"])
        with open(p, "ab") as f:
            f.write(b" ")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", e), "decision_record_hash_mismatch")

    def test_unsafe_paths_are_refused(self):
        raw = b"{}"
        for rel in ("../x.json", "a/../x.json", "/abs.json", "C:/x.json", "a\\b.json", "", ".", "a//b.json"):
            with self.subTest(rel):
                e = {"record_path": rel, "decision_record_sha256": hashlib.sha256(raw).hexdigest()}
                self.assertEqual(self.verify("G_ML_03_AUTHORIZED", e), "record_path_invalid")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", {"record_path": 5, "decision_record_sha256": "a" * 64}), "record_path_invalid")

    def test_links_are_refused(self):
        real = self.put("G_ML_03_AUTHORIZED")
        link = os.path.join(self.d, "link.json")
        try:
            os.symlink(os.path.join(self.d, real["record_path"]), link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links not permitted on this system")
        try:
            self.assertEqual(self.verify("G_ML_03_AUTHORIZED", dict(real, record_path="link.json")), "record_path_is_link")
        finally:
            rm_link(link)

    def test_not_json_and_wrong_schema_and_extra_keys(self):
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", raw=b"not json")), "record_not_valid_json")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", raw=b"\xff\xfe")), "record_not_valid_json")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", raw=b"[1]")), "record_schema_invalid")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", rec=dict(self.record("G_ML_03_AUTHORIZED"), schema="x"))), "record_schema_invalid")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", rec=dict(self.record("G_ML_03_AUTHORIZED"), extra=1))), "record_schema_invalid")
        r = self.record("G_ML_03_AUTHORIZED")
        del r["expires_on"]
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", rec=r)), "record_schema_invalid")

    def test_binding_to_item_action_purpose_dataset_version_and_stage(self):
        it = "G_ML_03_AUTHORIZED"
        cases = [({"item": "AI_R02_AUTHORIZED"}, "record_for_a_different_item"), ({"action": "authorize_g_ml_02"}, "action_mismatch"),
                 ({"purpose": "other_purpose"}, "purpose_mismatch"), ({"dataset_id": "ACCESS-IT"}, "dataset_or_version_mismatch"),
                 ({"dataset_version": "OTHER"}, "dataset_or_version_mismatch"), ({"applies_to": ["S1_ACQUISITION_INSPECTION"]}, "stage_not_covered"),
                 ({"applies_to": "S3_RESEARCH_AUTHORIZATION"}, "stage_not_covered")]
        for over, why in cases:
            with self.subTest(over):
                self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, **over))), why)

    def test_a_record_for_one_item_cannot_be_reused_for_another(self):
        e = self.put("AI_R02_AUTHORIZED")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", e), "record_for_a_different_item")
        self.assertEqual(self.verify("T01_R_AUTHORIZED", e), "record_for_a_different_item")

    def test_decision_status_revocation_and_dates(self):
        it = "G_ML_03_AUTHORIZED"
        for dec, why in (("REJECTED", "decision_not_approved"), ("PROPOSED", "decision_not_approved"), ("REVOKED", "record_revoked"), ("approved", "decision_not_approved")):
            with self.subTest(dec):
                self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, decision=dec))), why)
        e = self.put(it)
        self.ctx["revoked"] = {e["decision_record_sha256"]}
        self.assertEqual(self.verify(it, e), "record_revoked")
        self.ctx["revoked"] = set()
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, expires_on="2027-01-09"))), "record_expired")
        self.assertIsNone(self.verify(it, self.put(it, rec=self.record(it, expires_on=NOW))))
        self.assertIsNone(self.verify(it, self.put(it, rec=self.record(it, expires_on=None))))
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, issued_on="2027-01-11"))), "record_not_yet_valid")
        for bad in ("2027-13-01", "tomorrow", 20270101, "2027-1-1"):
            self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, issued_on=bad))), "date_invalid")
        self.ctx["now"] = "garbage"
        self.assertEqual(self.verify(it, self.put(it)), "date_invalid")

    def test_authority_must_be_registered_for_the_required_role(self):
        it = "G_ML_03_AUTHORIZED"
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, authority="Unregistered Person"))), "authority_not_registered_for_role")
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, authority="Test Engineer", authority_role="ML_ENGINEER"))), "authority_not_registered_for_role")
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, authority="Test Rights"))), "authority_not_registered_for_role")
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, authority="TO_BE_SET_BY_OWNER"))), "authority_not_named")
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, authority=""))), "authority_not_named")
        self.ctx["authorities"] = {}
        self.assertEqual(self.verify(it, self.put(it)), "authority_not_registered_for_role")

    def test_basis_strength_is_enforced_per_item(self):
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", rec=self.record("G_ML_03_AUTHORIZED", basis="chat_asserted_unsigned"))), "basis_too_weak_for_item")
        self.assertEqual(self.verify("RIGHTS_RECEIPT", self.put("RIGHTS_RECEIPT", rec=self.record("RIGHTS_RECEIPT", basis="chat_asserted_unsigned"))), "basis_too_weak_for_item")
        self.assertIsNone(self.verify("SPLIT_DESIGN_ADOPTED", self.put("SPLIT_DESIGN_ADOPTED", rec=self.record("SPLIT_DESIGN_ADOPTED", basis="chat_asserted_unsigned"))))
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED", rec=self.record("G_ML_03_AUTHORIZED", basis="verbal"))), "basis_not_recorded")

    def test_stage_outputs_are_bound_to_the_actual_artifact(self):
        it = "PROTOCOL_LOCKED"
        e = self.put(it)
        self.assertIsNone(self.verify(it, e, "S7_DEVELOPMENT_TRAINING"))
        path = os.path.join(self.d, self.ctx["artifacts"][it])
        with open(path, "ab") as f:
            f.write(b" ")
        self.assertEqual(self.verify(it, e, "S7_DEVELOPMENT_TRAINING"), "artifact_hash_mismatch")  # artifact changed after the record was written
        os.remove(path)
        self.assertEqual(self.verify(it, e, "S7_DEVELOPMENT_TRAINING"), "artifact_record_file_missing")
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, artifact_sha256=None)), "S7_DEVELOPMENT_TRAINING"), "artifact_hash_missing")
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, artifact_sha256="f" * 64)), "S7_DEVELOPMENT_TRAINING"), "artifact_hash_mismatch")
        e2 = self.put(it, rec=self.record(it))
        del self.ctx["artifacts"][it]
        self.assertEqual(self.verify(it, e2, "S7_DEVELOPMENT_TRAINING"), "artifact_record_path_invalid")

    def test_a_decision_item_cannot_claim_an_artifact(self):
        it = "G_ML_03_AUTHORIZED"
        self.assertEqual(self.verify(it, self.put(it, rec=self.record(it, artifact_sha256="a" * 64))), "artifact_claimed_by_decision_item")

    def test_oversized_record_and_missing_root(self):
        e = self.put("G_ML_03_AUTHORIZED", raw=b" " * (gate.MAX_RECORD_BYTES + 1))
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", e), "record_too_large")
        self.ctx["evidence_root"] = os.path.join(self.d, "absent")
        self.assertEqual(self.verify("G_ML_03_AUTHORIZED", self.put("G_ML_03_AUTHORIZED")), "evidence_root_missing")


class Stages(Base):
    def test_no_evidence_blocks_every_stage_and_candidate_with_exact_items(self):
        p = gate.plan({}, self.ctx)
        self.assertEqual(p["order_problems"], [])
        self.assertTrue(all(not s["may_start"] for s in p["stages"]) and all(not c["may_start"] for c in p["candidates"]))
        s1 = p["stages"][0]
        self.assertEqual({b["item"] for b in s1["authorization_blockers"]}, {"RIGHTS_RECEIPT", "DATASET_ACCESS_AUTHORIZED", "RESEARCH_ENV_AUTHORIZED"})
        self.assertEqual({b["item"] for b in s1["readiness_blockers"]}, set())

    def test_full_valid_evidence_makes_every_stage_startable_but_never_accepted(self):
        p = gate.plan(self.evidence(), self.ctx, "REAL_AUTHORIZED")
        self.assertTrue(all(s["may_start"] for s in p["stages"]) and all(c["may_start"] for c in p["candidates"]))
        self.assertTrue(all(s["acceptance"] == "HUMAN_REVIEW_REQUIRED" and s["authentication"] == "NOT_PERFORMED" for s in p["stages"]))

    def test_synthetic_data_never_starts_data_processing_stages_but_governance_stages_follow_evidence(self):
        p = gate.plan(self.evidence(), self.ctx, "SYNTHETIC")
        by = {s["stage"]: s for s in p["stages"]}
        for sid in gate.STAGE_IDS[:3]:
            self.assertTrue(by[sid]["may_start"], sid)
        for sid in gate.STAGE_IDS[3:]:
            self.assertFalse(by[sid]["may_start"], sid)
            self.assertEqual(by[sid]["authorization_blockers"][-1]["item"], "REAL_DATA")

    def test_authorization_and_readiness_are_reported_separately(self):
        ev = self.evidence([n for n in gate.ITEMS if gate.ITEMS[n][3] is None])  # decisions only, no stage outputs
        s = gate.evaluate_stage("S7_DEVELOPMENT_TRAINING", ev, self.ctx, "REAL_AUTHORIZED")
        self.assertEqual(s["authorization"], "NOT_AUTHORIZED" if s["authorization_blockers"] else "STRUCTURALLY_VERIFIED")
        self.assertEqual(s["authorization"], "STRUCTURALLY_VERIFIED")
        self.assertEqual(s["readiness"], "PREREQUISITES_UNMET")
        self.assertIn("PROTOCOL_LOCKED", {b["item"] for b in s["readiness_blockers"]})
        self.assertFalse(s["may_start"])

    def test_an_authorization_cannot_replace_a_missing_stage_output(self):
        ev = self.evidence()
        del ev["PROTOCOL_LOCKED"]
        self.assertFalse(gate.evaluate_stage("S7_DEVELOPMENT_TRAINING", ev, self.ctx, "REAL_AUTHORIZED")["may_start"])
        self.assertTrue(gate.evaluate_stage("S6_PROTOCOL_LOCK", ev, self.ctx, "REAL_AUTHORIZED")["may_start"])  # the lock is built without needing itself

    def test_each_missing_or_broken_item_blocks_exactly_its_stage_dependents(self):
        for n in gate.ITEMS:
            ev = self.evidence()
            ev[n] = {"record_path": "missing.json", "decision_record_sha256": "a" * 64}
            for sid in gate.STAGE_IDS:
                with self.subTest(item=n, stage=sid):
                    st = gate.evaluate_stage(sid, ev, self.ctx, "REAL_AUTHORIZED")
                    self.assertEqual(st["may_start"], n not in gate.stage_items(sid))

    def test_candidates_need_the_dependency_amendment_only_for_library_models(self):
        ev = self.evidence([n for n in gate.ITEMS if n != "DEPENDENCY_AMENDMENT_APPROVED"])
        cs = {c["id"]: c["may_start"] for c in gate.plan(ev, self.ctx, "REAL_AUTHORIZED")["candidates"]}
        self.assertEqual((cs["M0-prevalence"], cs["M1-rule"], cs["M2-logistic"], cs["M5-boosting"]), (True, True, False, False))

    def test_exposure_ratio_needs_a_dictionary_revision(self):
        ev = self.evidence([n for n in gate.ITEMS if n != "DICTIONARY_REVISION_APPROVED"])
        self.assertFalse(gate.plan(ev, self.ctx, "REAL_AUTHORIZED", exposure_used=True)["candidates"][0]["may_start"])
        ev["DICTIONARY_REVISION_APPROVED"] = self.put("DICTIONARY_REVISION_APPROVED")
        self.assertTrue(gate.plan(ev, self.ctx, "REAL_AUTHORIZED", exposure_used=True)["candidates"][0]["may_start"])

    def test_unknown_stage_raises(self):
        with self.assertRaises(ValueError):
            gate.evaluate_stage("S9", {}, self.ctx)


class Static(unittest.TestCase):
    def test_committed_readiness_report_matches_the_gate_output(self):
        text = (ROOT / "verification" / "l2" / "training-readiness-v1.8.md").read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], "# Research activation readiness report v1.8 (generated by pipeline/l2/training/gate.py)")
        for sid in gate.STAGE_IDS:
            self.assertIn("| %s |" % sid, text)
        self.assertNotIn("| YES |", text)

    def test_gate_has_no_training_or_network_code(self):
        src = (ROOT / "pipeline" / "l2" / "training" / "gate.py").read_text(encoding="utf-8")
        for banned in ("import sklearn", "import numpy", "import pandas", "import socket", "import urllib", "subprocess", ".fit(", "datetime.now", "date.today", "time.time"):
            self.assertNotIn(banned, src)


if __name__ == "__main__":
    unittest.main()
