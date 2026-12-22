"""Trusted-source orchestration negative tests with isolated API doubles."""
import base64
import copy
import json
import os
import unittest
from unittest.mock import patch
from infra import run_delivery_gate as gate
import test_delivery_evidence as fixtures


class TransportTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.DeliveryEvidenceTests()
        fixture.setUp()
        self.policy, self.evidence = fixture.policy, fixture.evidence
        self.policy.update(trusted_source="control/evidence", trusted_publishers=["publisher"], required_ci=[dict(name="tests", app_id=1, workflow_id=2, event="pull_request", workflow_path=".github/workflows/test.yml", workflow_blob="c" * 40)])
        self.evidence.update(source="control/evidence")
        self.env = dict(GITHUB_REPOSITORY="owner/repo", GITHUB_REF="refs/heads/main", DELIVERY_PR="1", DELIVERY_EVIDENCE_REPOSITORY="control/evidence", DELIVERY_EVIDENCE_COMMIT="d" * 40, DELIVERY_EVIDENCE_PUBLISHER="publisher")
        self.api = {"repos/owner/repo/pulls/1": dict(state="open", base=dict(ref="main"), head=dict(sha="a" * 40)), "repos/control/evidence/commits/" + "d" * 40: dict(committer=dict(login="publisher"), commit=dict(verification=dict(verified=True))), "repos/owner/repo/commits/" + "a" * 40 + "/check-runs?per_page=100&page=1": dict(check_runs=[dict(id=1, name="tests", app=dict(id=1), head_sha="a" * 40, status="completed", conclusion="success", details_url="https://github.com/owner/repo/actions/runs/42/job/7", check_suite=dict(id=3))]), "repos/owner/repo/actions/runs/42": dict(workflow_id=2, head_sha="a" * 40, check_suite_id=3, event="pull_request", status="completed", conclusion="success", path=".github/workflows/test.yml", head_repository=dict(full_name="owner/repo")), "repos/owner/repo/contents/.github/workflows/test.yml?ref=" + "a" * 40: dict(sha="c" * 40)}

    def get(self, path):
        for name, value in [("policy", self.policy), ("evidence", self.evidence)]:
            if f"/{name}.json?ref=" in path:
                return dict(type="file", encoding="base64", content=base64.b64encode(json.dumps(value).encode()).decode())
        return copy.deepcopy(self.api[path])

    def run_gate(self):
        with patch.dict(os.environ, self.env, clear=True), patch.object(gate, "get", side_effect=self.get):
            gate.main()

    def test_valid_trusted_transport(self):
        self.run_gate()

    def test_missing_source_fails_before_network(self):
        self.env.pop("DELIVERY_EVIDENCE_REPOSITORY")
        with self.assertRaises(ValueError):
            self.run_gate()

    def test_wrong_publisher(self):
        self.env["DELIVERY_EVIDENCE_PUBLISHER"] = "author"
        with self.assertRaises(ValueError):
            self.run_gate()

    def test_workflow_spoof(self):
        self.api["repos/owner/repo/actions/runs/42"]["workflow_id"] = 99
        with self.assertRaises(ValueError):
            self.run_gate()

    def test_workflow_modified(self):
        self.api["repos/owner/repo/contents/.github/workflows/test.yml?ref=" + "a" * 40]["sha"] = "b" * 40
        with self.assertRaises(ValueError):
            self.run_gate()

    def test_api_failure(self):
        self.api.clear()
        with self.assertRaises(KeyError):
            self.run_gate()

    def test_head_race(self):
        original = self.get
        count = 0
        def racing(path):
            nonlocal count
            value = original(path)
            if path.endswith("pulls/1"):
                count += 1
                if count == 2:
                    value["head"]["sha"] = "b" * 40
            return value
        with patch.dict(os.environ, self.env, clear=True), patch.object(gate, "get", side_effect=racing), self.assertRaises(ValueError):
            gate.main()
