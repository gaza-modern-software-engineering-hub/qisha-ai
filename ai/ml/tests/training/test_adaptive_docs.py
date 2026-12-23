"""v1.7: the proposed QALE extension is complete, separate from the 53-row roadmap, internally consistent and invents no approval or threshold."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "planning" / "adaptive"
DOCS = ["CR-ML-ADAPT-001.md", "Adaptive_Learning_Architecture.md", "Institutional_Data_Contract.md", "Feature_Compatibility_Matrix.tsv",
        "Adaptation_Strategy_Register.tsv", "Tenant_Isolation_Requirements.md", "Controlled_Retraining_Policy.md", "Model_Registry_and_Lifecycle.md",
        "Adaptive_Learning_Test_Plan.tsv", "Adaptive_Learning_Proposed_Backlog.tsv", "Adaptive_Learning_Owner_Decisions_AR.md"]


def tsv(name):
    rows = [l.split("\t") for l in (D / name).read_text(encoding="utf-8").splitlines() if l.strip()]
    return rows[0], rows[1:]


class Adaptive(unittest.TestCase):
    def test_all_eleven_documents_exist(self):
        for n in DOCS:
            self.assertTrue((D / n).is_file() and (D / n).stat().st_size > 200, n)

    def test_tsv_files_are_rectangular(self):
        for n in [x for x in DOCS if x.endswith(".tsv")]:
            h, rows = tsv(n)
            self.assertTrue(rows, n)
            self.assertTrue(all(len(r) == len(h) for r in rows), n)

    def test_everything_is_proposed_and_nothing_is_approved(self):
        _, rows = tsv("Adaptive_Learning_Proposed_Backlog.tsv")
        self.assertTrue(all(r[-1] == "PROPOSED_NOT_APPROVED" for r in rows))
        self.assertTrue(all(re.fullmatch(r"QALE-\d{3}", r[0]) for r in rows))
        self.assertIn("PROPOSED change request", (D / "CR-ML-ADAPT-001.md").read_text(encoding="utf-8"))
        _, tests = tsv("Adaptive_Learning_Test_Plan.tsv")
        self.assertTrue(all(r[-1] == "PLANNED_NOT_IMPLEMENTED" for r in tests))
        owner = (D / "Adaptive_Learning_Owner_Decisions_AR.md").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"\| ______ \| ______ \|", owner)), 10)  # every decision cell blank

    def test_backlog_dependencies_exist_and_do_not_reuse_roadmap_ids(self):
        _, rows = tsv("Adaptive_Learning_Proposed_Backlog.tsv")
        ids = {r[0] for r in rows}
        for r in rows:
            for dep in re.findall(r"QALE-\d{3}", r[2]):
                self.assertIn(dep, ids)
        self.assertFalse(re.findall(r"\|\s*ML-\d{3}-[ABC]\s*\|", "|".join(r[0] for r in rows)))

    def test_all_five_strategies_and_ten_states_are_covered(self):
        _, rows = tsv("Adaptation_Strategy_Register.tsv")
        self.assertEqual([r[0] for r in rows], list("ABCDE"))
        life = (D / "Model_Registry_and_Lifecycle.md").read_text(encoding="utf-8")
        for st in "DRAFT TRAINING CANDIDATE EVALUATED PENDING_REVIEW APPROVED ACTIVE REJECTED RETIRED REVOKED".split():
            self.assertIn(st, life)

    def test_no_invented_numeric_threshold_in_the_retraining_policy(self):
        text = (D / "Controlled_Retraining_Policy.md").read_text(encoding="utf-8")
        self.assertFalse(re.findall(r"(?i)(minimum|at least|threshold|margin|drift)[^\n|]*\b\d+(\.\d+)?\s*(%|percent|samples|rows|positives)", text))
        self.assertIn("OWNER_SUPPLIED", text)


if __name__ == "__main__":
    unittest.main()
