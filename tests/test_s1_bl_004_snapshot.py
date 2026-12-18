"""SYNTHETIC L2 definitions through loopback HTTP."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from os import getenv
from threading import Barrier
import unittest
from uuid import uuid4

import test_s1_bl_004_skill_definitions as support
import test_s1_bl_004_skill_definitions_red as contracts
from qisha.modules.m04.measurement import validate
from qisha.modules.m04.skill_definition import Rejected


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

    def test_instrument(self):
        body = dict(support.DRAFT, content={
            "measurement_type": "knowledge", "scale_l": 0, "scale_u": 100,
            "items": [{"item_version_id": str(uuid4()), "def_version": "1"}],
        })
        status, _, data = self.client.request(
            "POST", support.SKILLS.replace("skills", "instruments"),
            actor=self.client.trainer, key=str(uuid4()), body=body,
        )
        self.assertEqual(status, 201, data)


def instrument():
    return {
        "measurement_type": "knowledge", "scale_l": 0, "scale_u": 100,
        "items": [{"item_version_id": str(uuid4()), "def_version": "1"}],
    }


class LifecycleTests(unittest.TestCase):
    fixture = contracts.SkillDefinitionHTTPContracts

    def setUp(self):
        self.c = self.fixture()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.me = self.c.sign_in("me")
        self.expert = self.c.step_up(self.c.reviewer)

    def draft(self, kind, content):
        c = self.c
        path = support.SKILLS.replace("skills", kind)
        author = self.me if kind == "attempt-policies" else c.trainer
        body = dict(c.draft_body, code=str(uuid4()), content=content)
        h, row = c.expect(201, c.request("POST", path, actor=author, key=str(uuid4()), body=body))
        return path + "/" + row["id"], author, h["etag"]

    def submitted(self, kind, content):
        path, author, tag = self.draft(kind, content)
        h, _ = self.c.expect(200, self.c.request(
            "POST", path + "/submit", actor=author, etag=tag, body=contracts.REASON,
        ))
        return path, h["etag"]

    def approved(self, kind, content):
        path, tag = self.submitted(kind, content)
        _, row = self.c.expect(200, self.c.approve(path, self.expert, tag))
        return row

    def target(self):
        skill = self.approved("skills", support.DRAFT["content"])
        tool = self.approved("instruments", instrument())
        refs = {"skill_version_id": skill["id"], "instrument_version_id": tool["id"]}
        mapping = self.approved("skill-maps", dict(
            refs, coverage_threshold=100,
            items=[{"item_version_id": tool["content"]["items"][0]["item_version_id"], "weight": 1}],
        ))
        return dict(refs, map_version_id=mapping["id"], value=80,
                    valid_from="2030-01-01", valid_until="2030-02-01")

    def test_import_snapshot_and_mismatched_policy(self):
        content = self.target()
        target = self.approved("targets", content)
        handler = self.c.make_handler() if self.fixture is not contracts.SkillDefinitionHTTPContracts else self.c.route
        headers = {"Cookie": f"__Host-qisha_session={self.me.identifier}"}

        def resolve(tool):
            policy = self.approved("attempt-policies", {
                "selection_rule": "first_valid", "instrument_version_id": tool,
            })
            return handler.import_snapshot(headers, target["id"], policy["id"], date(2030, 1, 1))

        snapshot = resolve(content["instrument_version_id"])
        self.assertEqual(len(snapshot), 5)
        for key, when in ((content["skill_version_id"], date(2030, 1, 1)),
                          (snapshot["attempt-policies"]["id"], "2030-01-01")):
            with self.subTest(key=key), self.assertRaises(Rejected):
                handler.import_snapshot(headers, target["id"], key, when)
        self.assertEqual(snapshot["targets"]["sha256"], target["content_sha256"])
        other = self.approved("instruments", instrument())
        with self.assertRaises(Rejected):
            resolve(other["id"])
        with self.assertRaises(Rejected):
            handler.import_snapshot(headers, target["id"], snapshot["attempt-policies"]["id"], date(2030, 2, 1))
        self.c.assignment_rows = ()
        with self.assertRaises(Rejected):
            handler.import_snapshot(headers, target["id"], snapshot["attempt-policies"]["id"], date(2030, 1, 1))

    def test_rejected_successor_and_retirement_keep_history(self):
        c = self.c
        original = self.approved("skills", support.DRAFT["content"])
        path = support.SKILLS + "/" + original["id"]

        def successor(key):
            return c.expect(201, c.request("POST", path + "/new-version", actor=c.trainer, key=key))

        key = str(uuid4())
        h, draft = successor(key)
        self.assertEqual(draft["id"], successor(key)[1]["id"])
        self.assertEqual(draft["supersedes_id"], original["id"])
        child = support.SKILLS + "/" + draft["id"]
        h, _ = c.expect(200, c.request("POST", child + "/submit", actor=c.trainer,
                                      body=contracts.REASON, etag=h["etag"]))
        _, rejected = c.expect(200, c.request("POST", child + "/reject", actor=self.expert,
                                              body=contracts.REASON, etag=h["etag"]))
        self.assertEqual(rejected["status"], "rejected")
        self.assertNotEqual(draft["id"], successor(str(uuid4()))[1]["id"])
        _, lineage = c.expect(200, c.request("GET", path + "/versions", actor=c.trainer))
        self.assertEqual(len(lineage["data"]), 3)
        tag, _ = c.read(path, c.trainer)
        _, retired = c.expect(200, c.request("POST", path + "/retire", actor=self.expert,
                                             body=contracts.REASON, etag=tag))
        self.assertEqual(retired["status"], "retired")
        self.assertEqual(retired["content_sha256"], original["content_sha256"])

    def test_ineligible_reviewer(self):
        path, tag = self.submitted("skills", support.DRAFT["content"])
        self.c.eligible_reviewers = lambda **kwargs: frozenset()
        self.assertIn(self.c.approve(path, self.expert, tag)[0], (403, 404))

    def test_item_identity_and_instrument_authority(self):
        c = self.c
        content = instrument()
        self.approved("instruments", content)
        content["items"][0]["def_version"] = "2"
        path, author, etag = self.draft("instruments", content)
        c.problem(409, "state_conflict", c.request("POST", path + "/submit", actor=author,
                                                   etag=etag, body=contracts.REASON))
        c.expect(403, c.request("GET", path.rsplit("/", 1)[0], actor=c.trainer))
        c.expect(404, c.request("GET", path, actor=c.trainer))
        c.expect(200, c.request("GET", path, actor=self.me))

    def test_measurement_bounds_and_raw_unit(self):
        content = instrument()
        for change in ({"scale_l": 100}, {"scale_u": False}, {"measurement_type": "unknown"},
                       {"items": content["items"] * 2}, {"items": []}):
            with self.assertRaises(Rejected):
                validate("instruments", dict(content, **change))
        del content["scale_l"], content["scale_u"]
        validate("instruments", dict(content, raw_unit="seconds"))
        with self.assertRaises(Rejected):
            validate("instruments", content)


@unittest.skipUnless(getenv("QISHA_BL004_POSTGRES") == "1", "requires Skills PostgreSQL")
class DatabaseLifecycleTests(LifecycleTests):
    fixture = contracts.PostgresSkillDefinitionHTTPContracts

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()

    def test_tenant_only_proof_is_not_actor_authority(self):
        self.c.route._store._resolve_db_proof = lambda actor: (actor, "l2-session-a")
        self.c.expect(403, self.c.request("GET", support.SKILLS, actor=self.c.trainer))

    def test_wrong_session_binding(self):
        from dataclasses import replace
        store = self.c.route._store
        resolve = store._resolve_db_proof
        store._resolve_db_proof = lambda actor: resolve(replace(actor, session_id=str(uuid4())))
        self.c.expect(403, self.c.request("GET", support.SKILLS, actor=self.c.trainer))

    def test_two_servers_racing_approval_and_overlapping_targets(self):
        peer = self.fixture()
        self.addCleanup(peer.doCleanups)
        peer.application_dsn, peer.proofs = self.c.application_dsn, self.c.proofs
        contracts.SkillDefinitionHTTPContracts.setUp(peer)
        other = peer.step_up(peer.reviewer)

        def race(left, right):
            barrier = Barrier(2)

            def decide(args):
                service, actor, (path, tag) = args
                barrier.wait(timeout=5)
                return service.approve(path, actor, tag)[0]

            with ThreadPoolExecutor(2) as pool:
                return sorted(pool.map(decide, [(self.c, self.expert, left), (peer, other, right)]))

        draft = self.submitted("skills", support.DRAFT["content"])
        self.assertEqual(race(draft, draft), [200, 412])
        target = self.target()
        self.assertEqual(race(self.submitted("targets", target),
                              self.submitted("targets", dict(target, value=70))), [200, 409])
        self.approved("targets", dict(target, valid_from="2030-02-01", valid_until="2030-03-01"))
