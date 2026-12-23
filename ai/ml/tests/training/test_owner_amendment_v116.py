"""v1.16: the owner amendment QISHA-PO-ML-AUTH-016 replaces the independent human signature of exactly three review items by the item's own verified evidence.
It must stay narrow: other items, other roles and a missing amendment record are refused; the artifact binding is unchanged. SYNTHETIC fixtures only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gate as tg  # noqa: E402

gate = tg.gate
STAGE = "S7_DEVELOPMENT_TRAINING"


class Amendment(tg.Base):
    def setUp(self):
        super().setUp()
        self.ctx["authorities"] = dict(tg.AUTH, **{"Test Owner": ["PRODUCT_OWNER", "INTERNAL_REVIEWER"]})
        self.ctx["amendment_verified"] = True

    def amended(self, item, **over):
        rec = self.record(item, basis=gate.AMENDMENT_BASIS, authority="Test Owner", authority_role=gate.AMENDED_ROLE)
        rec.update(over)
        return self.put(item, rec)

    def test_the_three_review_items_verify_on_the_amended_basis(self):
        for item in gate.AMENDABLE:
            self.assertIsNone(self.verify(item, self.amended(item), STAGE), item)

    def test_other_items_never_accept_the_amended_basis(self):
        for item in ("RIGHTS_RECEIPT", "G_ML_03_AUTHORIZED", "FEATURES_PREPARED", "REVIEWER_AVAILABLE", "GOVERNANCE_AMENDMENT_APPROVED"):
            rec = self.record(item, basis=gate.AMENDMENT_BASIS, authority="Test Owner", authority_role=gate.AMENDED_ROLE)
            self.assertEqual(self.verify(item, self.put(item, rec), STAGE), "amendment_basis_not_allowed_for_item", item)

    def test_the_independent_reviewer_role_is_not_claimed_and_the_internal_role_needs_the_registry(self):
        item = "PROTOCOL_LOCKED"
        self.assertEqual(self.verify(item, self.amended(item, authority_role="INDEPENDENT_REVIEWER"), STAGE), "authority_not_registered_for_role")
        self.ctx["authorities"] = dict(tg.AUTH)  # nobody holds the internal-reviewer role
        self.assertEqual(self.verify(item, self.amended(item), STAGE), "authority_not_registered_for_role")

    def test_without_a_verified_amendment_the_amended_basis_is_refused(self):
        self.ctx["amendment_verified"] = False
        self.assertEqual(self.verify("MODEL_SELECTION_FROZEN", self.amended("MODEL_SELECTION_FROZEN"), STAGE), "owner_amendment_not_in_force")

    def test_the_artifact_binding_still_applies(self):
        rec = self.record("PROTOCOL_LOCKED", basis=gate.AMENDMENT_BASIS, authority="Test Owner", authority_role=gate.AMENDED_ROLE, artifact_sha256="0" * 64)
        self.assertEqual(self.verify("PROTOCOL_LOCKED", self.put("PROTOCOL_LOCKED", rec), STAGE), "artifact_hash_mismatch")
        rec = self.record("PROTOCOL_LOCKED", basis=gate.AMENDMENT_BASIS, authority="Test Owner", authority_role=gate.AMENDED_ROLE, artifact_sha256=None)
        self.assertEqual(self.verify("PROTOCOL_LOCKED", self.put("PROTOCOL_LOCKED", rec), STAGE), "artifact_hash_missing")

    def test_the_stage_check_ignores_a_caller_supplied_flag_and_needs_the_signed_amendment_record(self):
        ev = self.evidence()
        ev["PROTOCOL_LOCKED"] = self.amended("PROTOCOL_LOCKED")
        del ev[gate.AMENDMENT_ITEM]
        st = gate.evaluate_stage(STAGE, ev, dict(self.ctx, amendment_verified=True))  # the flag is recomputed from the evidence
        self.assertIn("PROTOCOL_LOCKED", {b["item"] for b in st["authorization_blockers"] + st["readiness_blockers"]})
        ev[gate.AMENDMENT_ITEM] = self.put(gate.AMENDMENT_ITEM)
        st = gate.evaluate_stage(STAGE, ev, dict(self.ctx, amendment_verified=False))
        self.assertNotIn("PROTOCOL_LOCKED", {b["item"] for b in st["authorization_blockers"] + st["readiness_blockers"]})

    def test_an_unsigned_amendment_record_does_not_put_the_amendment_in_force(self):
        rec = self.record(gate.AMENDMENT_ITEM, basis="chat_asserted_unsigned")
        ev = self.evidence()
        ev["PROTOCOL_LOCKED"] = self.amended("PROTOCOL_LOCKED")
        ev[gate.AMENDMENT_ITEM] = self.put(gate.AMENDMENT_ITEM, rec)
        st = gate.evaluate_stage(STAGE, ev, self.ctx)
        self.assertIn("PROTOCOL_LOCKED", {b["item"] for b in st["authorization_blockers"] + st["readiness_blockers"]})

    def test_the_default_policy_is_unchanged_for_signed_independent_records(self):
        self.ctx["amendment_verified"] = False
        for item in gate.AMENDABLE:
            self.assertIsNone(self.verify(item, self.put(item), STAGE), item)
            self.assertEqual(gate.ITEMS[item][2], "INDEPENDENT_REVIEWER")
            self.assertEqual(gate.ITEMS[item][4], "signed")


if __name__ == "__main__":
    unittest.main()
