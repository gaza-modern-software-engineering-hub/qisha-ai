import unittest

from qisha.modules.m14.verification import (
    VerificationError, acceptance_matrix, owner_gate)


class VerificationTests(unittest.TestCase):
    def test_matrix_separates_live_from_blocked(self):
        matrix = acceptance_matrix()
        live = [r for r in matrix if r["live"]]
        self.assertTrue(any("BL-020" in r["item"] for r in live))
        self.assertFalse(any(r["status"] == "blocked" and r["live"]
                             for r in matrix))
        hist = [r for r in matrix
                if r["status"] == "historical_reference"]
        self.assertTrue(hist and not hist[0]["live"])

    def test_owner_gate_refusals_and_decision(self):
        matrix = acceptance_matrix()
        with self.assertRaises(VerificationError):
            owner_gate(matrix, reviewer="a", author="a",
                       lock_present=True)
        with self.assertRaises(VerificationError):
            owner_gate(matrix, reviewer="b", author="a",
                       lock_present=False)
        bad = [dict(r, live=True) if r["status"]
               == "historical_reference" else r for r in matrix]
        with self.assertRaises(VerificationError):
            owner_gate(bad, reviewer="b", author="a",
                       lock_present=True)
        tampered = [dict(r, status="verified_local", live=True)
                    if r["stage"] == "gate" else r for r in matrix]
        with self.assertRaises(VerificationError):
            owner_gate(tampered, reviewer="b", author="a",
                       lock_present=True)
        extra = matrix + [{"stage": "gate", "item": "fake",
                           "status": "verified_local", "live": True}]
        with self.assertRaises(VerificationError):
            owner_gate(extra, reviewer="b", author="a",
                       lock_present=True)
        gate = owner_gate(matrix, reviewer="b", author="a",
                          lock_present=True)
        self.assertEqual(gate["decision"],
                         "owner_decision_required")
        self.assertFalse(gate["pilot_authorized"])
        self.assertFalse(gate["s5_authorized"])
        self.assertIn("restore_drill", gate["open_items"])


if __name__ == "__main__":
    unittest.main()
