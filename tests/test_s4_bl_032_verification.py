import unittest

from qisha.modules.m14.verification import (
    VerificationError, acceptance_matrix, owner_gate,
    verify_rtm)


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




class RtmVerificationTests(unittest.TestCase):
    def _fixture(self):
        rows = ([{"id": "FR-%03d" % i, "kind": "requirement"}
                 for i in range(120)]
                + [{"id": "NFR-%03d" % i, "kind": "requirement"}
                   for i in range(36)]
                + [{"id": "AC-%03d" % i, "kind": "ac",
                    **({"disposition":
                        "OFFLINE HISTORICAL REFERENCE"}
                       if i < 19 else {})}
                   for i in range(180)]
                + [{"id": "BL-%03d" % i, "kind": "backlog"}
                   for i in range(32)])
        historical = ["AC-%03d" % i for i in range(19)]
        evidence = {"AC-%03d" % i: (
            {"status": "historical_reference",
             "reason": "offline historical reference, not live"}
            if i < 19 else
            {"status": "verified", "evidence": "test:AC-%03d" % i})
            for i in range(180)}
        return rows, evidence, historical

    def test_complete_rtm_and_source_blocked(self):
        from qisha.modules.m14.verification import verify_rtm
        rows, evidence, historical = self._fixture()
        result = verify_rtm(rows, evidence, historical)
        self.assertEqual(result["rtm_rows"], 368)
        self.assertEqual(result["ac_counts"]["verified"], 161)
        self.assertEqual(
            result["ac_counts"]["historical_reference"], 19)
        self.assertEqual(result["live_historical"], 0)
        blocked = verify_rtm(None, None, None)
        self.assertEqual(blocked["status"], "blocked")
        self.assertTrue(any("Traceability_Matrix" in f
                            for f in blocked["required_files"]))

    def test_missing_duplicate_and_unevidenced_refused(self):
        from qisha.modules.m14.verification import verify_rtm
        rows, evidence, historical = self._fixture()
        with self.assertRaises(VerificationError):
            verify_rtm(rows[:-1], evidence, historical)
        dup = rows[:-1] + [dict(rows[0])]
        with self.assertRaises(VerificationError):
            verify_rtm(dup, evidence, historical)
        missing = dict(evidence); del missing["AC-100"]
        with self.assertRaises(VerificationError):
            verify_rtm(rows, missing, historical)
        card_only = dict(evidence)
        card_only["AC-100"] = {"status": "verified",
                               "evidence": "card:BL-011 suite"}
        with self.assertRaises(VerificationError):
            verify_rtm(rows, card_only, historical)
        no_reason = dict(evidence)
        no_reason["AC-100"] = {"status": "blocked"}
        with self.assertRaises(VerificationError):
            verify_rtm(rows, no_reason, historical)
        with self.assertRaises(VerificationError):
            verify_rtm(rows, evidence, historical[:-1])
        shared = dict(evidence)
        shared["AC-100"] = {"status": "verified",
                            "evidence": "test:shared AC-100 AC-101"}
        shared["AC-101"] = {"status": "verified",
                            "evidence": "test:shared  AC-100 AC-101."}
        with self.assertRaises(VerificationError):
            verify_rtm(rows, shared, historical)
        substring = dict(evidence)
        substring["AC-101"] = {"status": "verified",
                               "evidence": "test:AC-1010"}
        with self.assertRaises(VerificationError):
            verify_rtm(rows, substring, historical)

    def test_historical_subset_of_ac_regression(self):
        # Source-shaped: 19 historical are inside the 180 AC
        # (161 APPLICATION + 19 OFFLINE HISTORICAL), never live.
        from qisha.modules.m14.verification import verify_rtm
        rows, evidence, historical = self._fixture()
        result = verify_rtm(rows, evidence, historical)
        self.assertTrue(result["historical_subset_of_ac"])
        with self.assertRaises(VerificationError):
            verify_rtm(rows, evidence,
                       ["HIST-%02d" % i for i in range(19)])
        claimed = dict(evidence)
        claimed[historical[0]] = {
            "status": "verified",
            "evidence": "test:" + historical[0]}
        with self.assertRaises(VerificationError):
            verify_rtm(rows, claimed, historical)
        # FR/NFR split enforced, disposition whitespace cannot evade
        split = [dict(r) for r in rows]
        split[120] = {"id": "FR-999", "kind": "requirement"}
        with self.assertRaises(VerificationError):
            verify_rtm(split, evidence, historical)
        spaced = [dict(r) for r in rows]
        for r in spaced:
            if r.get("disposition"):
                r["disposition"] = " " + r["disposition"]
        self.assertEqual(
            verify_rtm(spaced, evidence, historical)["historical"],
            19)
        unflagged = [{k: v for k, v in r.items()
                      if k != "disposition"} for r in rows]
        with self.assertRaises(VerificationError):
            verify_rtm(unflagged, evidence, historical)
        obscured = [dict(r) for r in rows]
        for r in obscured:
            if r.get("disposition"):
                r["disposition"] = "OFFLINE  HISTORICAL REFERENCE"
        self.assertEqual(
            verify_rtm(obscured, evidence, historical)["historical"],
            19)
        wrong_flag = [dict(r) for r in rows]
        wrong_flag[120 + 36 + 19]["disposition"] = \
            "OFFLINE HISTORICAL REFERENCE"
        with self.assertRaises(VerificationError):
            verify_rtm(wrong_flag, evidence, historical)

    def test_partial_frontend_institutional_statuses(self):
        # Evidence reconciliation: partial needs per-AC evidence
        # plus a remaining-gap reason; frontend/institutional are
        # classified separately, never as verified.
        rows, evidence, historical = self._fixture()
        live = [k for k in evidence
                if evidence[k]["status"] != "historical_reference"]
        evidence[live[0]] = {
            "status": "partial",
            "evidence": "test: %s specific case" % live[0],
            "reason": "remaining clause untested"}
        evidence[live[1]] = {"status": "frontend",
                             "reason": "manual journey NOT RUN"}
        evidence[live[2]] = {"status": "institutional",
                             "reason": "institutional gate closed"}
        result = verify_rtm(rows, evidence, historical)
        self.assertEqual(result["ac_counts"]["partial"], 1)
        self.assertEqual(result["ac_counts"]["frontend"], 1)
        self.assertEqual(result["ac_counts"]["institutional"], 1)

        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(sum(result["ac_counts"].values()), 180)
        for mutate in (
                lambda e: e.__setitem__(live[0], {
                    "status": "partial", "reason": "gap"}),
                lambda e: e.__setitem__(live[1], {
                    "status": "frontend", "reason": "  "}),
                lambda e: e.__setitem__(live[2], {
                    "status": "institutional"}),
                lambda e: e.__setitem__(historical[0], {
                    "status": "partial",
                    "evidence": "test: %s case" % historical[0],
                    "reason": "gap"})):
            bad = {k: dict(v) for k, v in evidence.items()}
            mutate(bad)
            with self.assertRaises(VerificationError):
                verify_rtm(rows, bad, historical)
        no_gap = dict(evidence)
        no_gap[live[0]] = {"status": "partial",
                           "evidence": "test: %s case" % live[0]}
        with self.assertRaises(VerificationError):
            verify_rtm(rows, no_gap, historical)

    def test_nfr_matrix_complete_001_036(self):
        from qisha.modules.m14.jobs import readiness_matrix
        rows = readiness_matrix()
        self.assertEqual([r["nfr"] for r in rows],
                         ["NFR-%03d" % i for i in range(1, 37)])
        self.assertTrue(all(r["evidence"] for r in rows))
        verified = {r["nfr"] for r in rows
                    if r["status"] == "verified_local"}
        blocked = {r["nfr"] for r in rows
                   if r["status"] == "blocked_institutional"}
        self.assertEqual(verified, {"NFR-026"})
        partial = {r["nfr"] for r in rows
                   if r["status"] == "partial_local"}
        self.assertEqual(partial, {"NFR-021", "NFR-027"})
        self.assertEqual(blocked, {"NFR-020", "NFR-025", "NFR-028",
                                   "NFR-029", "NFR-031", "NFR-032",
                                   "NFR-033", "NFR-034"})
        self.assertEqual(sum(r["status"] == "not_run" for r in rows),
                         25)


if __name__ == "__main__":
    unittest.main()
