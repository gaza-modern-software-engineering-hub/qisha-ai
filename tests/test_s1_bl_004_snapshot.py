"""SYNTHETIC L2 definition lifecycle, approved snapshot and catalogue boundaries."""

from dataclasses import replace
from datetime import date
from os import getenv
import unittest
from uuid import uuid4

import test_s1_bl_004_skill_definitions as support
import test_s1_bl_004_skill_definitions_red as contracts
from qisha.modules.m04.measurement import snapshot, validate
from qisha.modules.m04.skill_definition import Rejected, Skill, content_text, fingerprint


def instrument():
    return {
        "measurement_type": "knowledge", "scale_l": 0, "scale_u": 100,
        "items": [{"item_version_id": str(uuid4()), "def_version": "1"}],
    }


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.client = support.SkillDefinitionRegressionTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()

    def test_list_audit_outage(self):
        self.client.audit_available = False
        self.assertEqual(self.client.request("GET", support.SKILLS, actor=self.client.trainer)[0], 503)

    def test_list(self):
        self.client.create_draft()
        status, _, result = self.client.request("GET", support.SKILLS, actor=self.client.trainer)
        self.assertEqual(status, 200, result)
        self.assertEqual(len(result["data"]), 1)

    def test_measurement_bounds_and_raw_unit(self):
        content = instrument()
        for change in ({"scale_l": 100}, {"scale_u": False}, {"measurement_type": "unknown"},
                       {"items": content["items"] * 2}, {"items": []}):
            with self.subTest(change=change), self.assertRaises(Rejected):
                validate("instruments", dict(content, **change))
        del content["scale_l"], content["scale_u"]
        validate("instruments", dict(content, raw_unit="seconds"))
        with self.assertRaises(Rejected):
            validate("instruments", content)

    def test_snapshot_requires_matching_approved_exact_scope_sources(self):
        tenant, program, cohort, group, drafter, approver = (str(uuid4()) for _ in range(6))
        rows = {}

        def record(kind, content):
            serialized = content_text(content) if kind == "skills" else validate(kind, content)
            row = Skill(
                id=str(uuid4()), tenant_id=tenant, scope=(program, cohort, group),
                namespace="synthetic", code="fixture", def_version="v1",
                content=serialized, drafted_by=drafter, approved_by=approver, kind=kind,
                status="approved", content_sha256=fingerprint(serialized),
            )
            rows[row.id] = row
            return row.id

        skill = record("skills", support.DRAFT["content"])
        content = instrument()
        tool = record("instruments", content)
        refs = {"skill_version_id": skill, "instrument_version_id": tool}
        mapping = record("skill-maps", dict(refs, coverage_threshold=100, items=[
            {"item_version_id": content["items"][0]["item_version_id"], "weight": "1"},
        ]))
        target = record("targets", dict(refs, map_version_id=mapping, value=80,
                                       valid_from="2030-01-01", valid_until="2030-02-01"))
        policy = record("attempt-policies", {
            "selection_rule": "first_valid", "instrument_version_id": tool,
        })
        as_of = date(2030, 1, 1)
        result = snapshot(target, policy, as_of, rows.__getitem__)
        self.assertEqual(len(result), 5)
        self.assertEqual(result["targets"], {"id": target, "sha256": rows[target].content_sha256})
        with self.assertRaises(Rejected):
            snapshot(target, policy, date(2030, 2, 1), rows.__getitem__)
        with self.assertRaises(Rejected):
            snapshot(target, skill, as_of, rows.__getitem__)
        original = rows[mapping]
        for mutation in ({"scope": (program, cohort, str(uuid4()))}, {"status": "retired"},
                         {"content_sha256": "0" * 64}):
            rows[mapping] = replace(original, **mutation)
            with self.subTest(mutation=mutation), self.assertRaises(Rejected):
                snapshot(target, policy, as_of, rows.__getitem__)


class LifecycleTests(unittest.TestCase):
    fixture = contracts.SkillDefinitionHTTPContracts

    def setUp(self):
        self.client = self.fixture()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()

    def test_batch2_instrument_replays_original_draft_after_patch(self):
        client = self.client
        path = support.SKILLS.replace("skills", "instruments")
        key = str(uuid4())
        body = dict(client.draft_body, code=str(uuid4()), content=instrument())
        created, row = client.expect(201, client.request(
            "POST", path, actor=client.trainer, key=key, body=body,
        ))
        self.assertEqual(row["kind"], "instruments")
        client.expect(200, client.request(
            "PATCH", path + "/" + row["id"], actor=client.trainer,
            etag=created["etag"], body={"content": dict(body["content"], scale_u=90)},
        ))
        replayed, replay = client.expect(201, client.request(
            "POST", path, actor=client.trainer, key=key, body=body,
        ))
        self.assertEqual(replayed["etag"], created["etag"])
        self.assertEqual(replayed["idempotent-replayed"], "true")
        self.assertEqual(replay["version"], 1)
        self.assertEqual(replay["content"], row["content"])

    def test_remaining_batch2_draft_kinds_use_scoped_drafters(self):
        client = self.client
        tool, skill, mapping = (str(uuid4()) for _ in range(3))
        refs = {"skill_version_id": skill, "instrument_version_id": tool}
        cases = (
            ("skill-maps", client.trainer, dict(refs, coverage_threshold=100, items=[
                {"item_version_id": str(uuid4()), "weight": "1.25"},
            ])),
            ("targets", client.trainer, dict(refs, map_version_id=mapping, value=80,
                                              valid_from="2030-01-01", valid_until="2030-02-01")),
            ("attempt-policies", client.sign_in("me"), {
                "instrument_version_id": tool, "selection_rule": "first_valid",
            }),
        )
        for kind, author, content in cases:
            with self.subTest(kind=kind):
                path = support.SKILLS.replace("skills", kind)
                body = dict(client.draft_body, code=str(uuid4()), content=content)
                headers, row = client.expect(201, client.request(
                    "POST", path, actor=author, key=str(uuid4()), body=body,
                ))
                self.assertEqual(row["kind"], kind)
                self.assertEqual(row["content"], content)
                client.problem(503, "unavailable", client.request(
                    "POST", path + "/" + row["id"] + "/submit", actor=author,
                    etag=headers["etag"], body=contracts.SUBMIT_REASON,
                ))

    def test_instrument_cannot_use_the_skill_reason_catalogue(self):
        client = self.client
        path = support.SKILLS.replace("skills", "instruments")
        headers, row = client.expect(201, client.request(
            "POST", path, actor=client.trainer, key=str(uuid4()),
            body=dict(client.draft_body, code=str(uuid4()), content=instrument()),
        ))
        client.problem(503, "unavailable", client.request(
            "POST", path + "/" + row["id"] + "/submit", actor=client.trainer,
            etag=headers["etag"], body=contracts.SUBMIT_REASON,
        ))


@unittest.skipUnless(getenv("QISHA_BL004_POSTGRES") == "1", "requires Skills PostgreSQL")
class DatabaseLifecycleTests(LifecycleTests):
    fixture = contracts.PostgresSkillDefinitionHTTPContracts

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()
