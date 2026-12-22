"""Adversarial acceptance tests; no application runtime involved."""
import copy
import unittest
from infra.verify_delivery_evidence import REQUIRED, verify


class DeliveryEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.policy = dict(version="1", trusted_source="independent-control", trusted_publishers=["publisher"], mandatory_acceptance=["GOV-001"])
        self.policy["reviewer_registry"] = {"reviewer-a": ["architecture", "acceptance"], "reviewer-b": ["security"]}
        self.evidence = dict(source="independent-control", publisher="publisher", repository="owner/repo", pr=1, head="a" * 40, policy_version="1", authorized=True, blocking_findings=[], implementers=["author"], reviews=[dict(reviewer=person, head="a" * 40, result="PASS", evidence_ref="review/" + person, blocking_findings=[], scopes=scopes) for person, scopes in [("reviewer-a", ["architecture", "acceptance"]), ("reviewer-b", ["security"])]], checks={name: dict(status="PASS", head="a" * 40, evidence_ref="test/" + name) for name in REQUIRED}, acceptance=[dict(id="GOV-001", status="PASS", head="a" * 40, active=True, evidence_ref="acceptance/1")])

    def evaluate(self, value=None):
        return verify(self.policy, self.evidence if value is None else value, repository="owner/repo", pr=1, head="a" * 40)

    def test_malformed_schema(self):
        for value in [None, [], 1, {"reviews": [None]}, {"reviews": [{"reviewer": []}]}]:
            with self.subTest(value=value):
                self.assertTrue(verify(self.policy, value, repository="owner/repo", pr=1, head="a" * 40))

    def test_ineligible_reviewer(self):
        self.policy["reviewer_registry"] = {}
        self.assertTrue(self.evaluate())

    def test_complete(self):
        self.assertEqual([], self.evaluate())

    def test_rejection_matrix(self):
        mutations = [lambda e: e["checks"]["exact_head_ci"].update(status="FAIL"), lambda e: e.pop("reviews"), lambda e: e.update(authorized=False), lambda e: e.update(blocking_findings=["critical"]), lambda e: e.update(head="b" * 40), lambda e: e["acceptance"][0].update(active=False), lambda e: e.update(source="pull-request"), lambda e: e["reviews"][0].update(reviewer="author"), lambda e: e["reviews"][1].update(head="b" * 40), lambda e: e.update(acceptance=[]), lambda e: e["checks"].pop("privacy"), lambda e: e["checks"]["contracts"].update(status="NOT_RUN")]
        for index, mutation in enumerate(mutations):
            with self.subTest(index=index):
                value = copy.deepcopy(self.evidence)
                mutation(value)
                self.assertTrue(self.evaluate(value))

    def test_unconfigured_source(self):
        self.policy["trusted_publishers"] = []
        self.assertTrue(self.evaluate())

    def test_na_requires_two_independent_reviewers(self):
        self.evidence["checks"]["migration_compatibility"] = dict(status="NOT_APPLICABLE", reason="No schema changes", reviewers=["reviewer-a", "reviewer-b"])
        self.assertEqual([], self.evaluate())
        self.evidence["checks"]["migration_compatibility"]["reviewers"] = ["author"]
        self.assertTrue(self.evaluate())


if __name__ == "__main__":
    unittest.main()
