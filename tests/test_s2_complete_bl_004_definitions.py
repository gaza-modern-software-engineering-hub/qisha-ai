import unittest
from uuid import UUID
from fractions import Fraction
from qisha.modules.m04.completion import (
    DefinitionCompletionError, independent_approval, instrument_claim,
    resolve_applicability, weighted_skill_score)


class CompletionTests(unittest.TestCase):
    def test_applicability_individual_wins(self):
        rule = {"status": "approved", "version": "v1", "scope": "s1",
                "target_version": "t1"}
        self.assertTrue(resolve_applicability(
            universal_rule=rule, scope="s1", target_version="t1")["applicable"])
        result = resolve_applicability(
            assertion={"state": "invalid", "status": "approved", "scope": "s1",
                       "target_version": "t1"},
            universal_rule=rule, scope="s1", target_version="t1")
        self.assertFalse(result["applicable"])
        self.assertFalse(resolve_applicability(
            scope="s1", target_version="t1")["applicable"])

    def test_weighted_score_coverage(self):
        result = weighted_skill_score([
            {"item_version_id": "i1", "weight": "2", "ratio": "1/2"},
            {"item_version_id": "i2", "weight": "2", "ratio": None},
        ], coverage_threshold="50")
        self.assertEqual(result["coverage_pct"], Fraction(50))
        self.assertEqual(result["score_pct"], Fraction(50))
        low = weighted_skill_score([
            {"item_version_id": "i1", "weight": "1", "ratio": "1"},
            {"item_version_id": "i2", "weight": "3", "ratio": None},
        ], coverage_threshold="50")
        self.assertEqual(low["state"], "insufficient_evidence")
        with self.assertRaises(DefinitionCompletionError):
            weighted_skill_score([
                {"item_version_id": "i1", "weight": "0", "ratio": "1"},
            ], coverage_threshold="50")

    def test_independent_approval_and_instrument(self):
        self.assertTrue(independent_approval(
            drafter_id="tr-1", approver_id="ex-1",
            approver_role="ExpertApprover", step_up=True))
        with self.assertRaises(DefinitionCompletionError):
            independent_approval(
                drafter_id="ex-1", approver_id="ex-1",
                approver_role="ExpertApprover", step_up=True)
        uid = "11111111-1111-4111-8111-111111111111"
        for drafter, approver in [(UUID(uid), uid), (uid.upper(), uid), (f"  {uid}  ", uid)]:
            with self.assertRaises(DefinitionCompletionError):
                independent_approval(
                    drafter_id=drafter, approver_id=approver,
                    approver_role="ExpertApprover", step_up=True)
        self.assertTrue(independent_approval(
            drafter_id=UUID(uid),
            approver_id="22222222-2222-4222-8222-222222222222",
            approver_role="ExpertApprover", step_up=True))
        self.assertEqual(instrument_claim(
            {"measurement_type": "unclassified"})["state"], "blocked")
        self.assertEqual(instrument_claim(
            {"measurement_type": "knowledge", "status": "approved", "version": "v1"})["state"], "available")


if __name__ == "__main__":
    unittest.main()
