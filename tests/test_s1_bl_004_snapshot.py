"""SYNTHETIC L2 definition lifecycle, approved snapshot and catalogue boundaries."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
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
    wrong_catalogue = (503, "unavailable")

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
                client.problem(*self.wrong_catalogue, client.request(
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
        client.problem(*self.wrong_catalogue, client.request(
            "POST", path + "/" + row["id"] + "/submit", actor=client.trainer,
            etag=headers["etag"], body=contracts.SUBMIT_REASON,
        ))


@unittest.skipUnless(getenv("QISHA_BL004_POSTGRES") == "1", "requires Skills PostgreSQL")
class DatabaseLifecycleTests(LifecycleTests):
    fixture = contracts.PostgresSkillDefinitionHTTPContracts
    wrong_catalogue = (422, "validation_failed")

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()

    def draft_and_submit(self, kind, content, author=None, scope=None):
        client = self.client
        author = author or client.trainer
        path = support.SKILLS.replace("skills", kind)
        body = dict(client.draft_body, code=str(uuid4()), content=content)
        if scope is not None:
            body["scope"] = scope
        headers, draft = client.expect(201, client.request(
            "POST", path, actor=author, key=str(uuid4()), body=body,
        ))
        path += "/" + draft["id"]
        reason = contracts.SUBMIT_REASON if kind == "skills" else {
            "reason": {"code": "definition_ready_for_review"},
        }
        headers, _ = client.expect(200, client.request(
            "POST", path + "/submit", actor=author, etag=headers["etag"], body=reason,
        ))
        return path, headers["etag"], draft["id"]

    def decide(self, path, operation, actor, tag, code="definition_meets_review_requirements", **reason):
        return self.client.request(
            "POST", path + "/" + operation, actor=actor, etag=tag, body={"reason": {"code": code, **reason}},
        )

    def grant(self, kind, operation, *, group):
        client = self.client
        now = datetime.now(UTC)
        authority = client.institutional_reviewer(f"m04:{kind}:{operation}", cohort_only=group is None)
        arguments = {
            "issuance_key": uuid4(), "expert": client.identities["reviewer"].user_id,
            "program": client.program_id, "cohort": client.cohort_id, "group": group,
            "valid_from": now - timedelta(seconds=10), "valid_until": now + timedelta(minutes=4),
        }
        self.assertIsNone(authority.issue_definition_review(kind=kind, operation="unlisted", **arguments))
        delegation = authority.issue_definition_review(kind=kind, operation=operation, **arguments)
        self.assertIsNotNone(delegation)
        return authority, delegation

    def test_approved_import_snapshot_and_attempt_reviewer_fence(self):
        client = self.client
        expert = client.step_up(client.reviewer)
        me = client.sign_in("me")
        tool = instrument()
        skill_path, tag, skill = self.draft_and_submit("skills", support.DRAFT["content"])
        client.expect(200, client.approve(skill_path, expert, tag))
        tool_path, tag, instrument_id = self.draft_and_submit("instruments", tool)
        client.expect(200, self.decide(tool_path, "approve", expert, tag))
        refs = {"skill_version_id": skill, "instrument_version_id": instrument_id}
        map_path, tag, mapping = self.draft_and_submit("skill-maps", dict(
            refs, coverage_threshold=100, items=[{
                "item_version_id": tool["items"][0]["item_version_id"], "weight": "1.25",
            }],
        ))
        client.expect(200, self.decide(map_path, "approve", expert, tag))
        target_body = dict(refs, map_version_id=mapping, value=80,
                           valid_from="2030-01-01", valid_until="2030-02-01")
        target_path, tag, target = self.draft_and_submit("targets", target_body)
        client.expect(200, self.decide(target_path, "approve", expert, tag))

        attempt_path, tag, policy = self.draft_and_submit(
            "attempt-policies", {"instrument_version_id": instrument_id, "selection_rule": "first_valid"}, me,
        )
        request = lambda actor: self.decide(attempt_path, "approve", actor, tag, note="Independent review recorded.")
        client.problem(404, "not_found", request(expert))
        authority, delegation = self.grant("attempt-policies", "approve", group=None)
        self.assertTrue(authority.withdraw_definition_review(
            delegation, kind="attempt-policies", operation="approve",
        ))
        client.problem(404, "not_found", request(expert))
        _, delegation = self.grant("attempt-policies", "approve", group=None)
        # Step-up rotates the proof. Exercise a current, unstepped session separately.
        client.problem(401, "unauthenticated", request(client.reviewer))
        unstepped = client.sign_in("reviewer")
        client.problem(403, "reauth_required", request(unstepped))
        expert = client.step_up(unstepped)
        client.problem(422, "validation_failed", self.decide(
            attempt_path, "approve", expert, tag, code="definition_ready_for_review",
        ))
        _, approved = client.expect(200, request(expert))
        handler = client.make_handler()
        headers = {"Cookie": f"__Host-qisha_session={me.identifier}"}
        result = handler.import_snapshot(headers, target, policy, date(2030, 1, 10))
        self.assertEqual({kind: row["id"] for kind, row in result.items()}, {
            "skills": skill, "instruments": instrument_id, "skill-maps": mapping,
            "targets": target, "attempt-policies": policy,
        })
        self.assertEqual(result["attempt-policies"]["sha256"], approved["content_sha256"])
        destination = (client.tenant_id, client.program_id, client.cohort_id, None)
        pinned, projection = handler.import_snapshot(
            headers, target, policy, date(2030, 1, 10), destination=destination, import_fields=True,
        )
        self.assertEqual(pinned, result)
        self.assertEqual(projection["bounds"], [0, 100])
        self.assertEqual(projection["items"], [tool["items"][0]["item_version_id"]])
        with self.assertRaises(Rejected):
            handler.import_snapshot(
                headers, target, policy, date(2030, 1, 10),
                destination=(*destination[:3], str(uuid4())), import_fields=True,
            )
        with self.assertRaises(Rejected):
            handler.import_snapshot(headers, target, policy, date(2030, 2, 1))
        with client.fixture.connect() as sql:
            audit = sql.execute("""
                SELECT event.versions, event.resource_type, note.note
                FROM defs.definition_approval AS approval JOIN audit.audit_event AS event
                    ON (approval.tenant_id, approval.audit_ref) = (event.tenant_id, event.id)
                JOIN defs.definition_justification AS note
                    ON (event.tenant_id, event.id) = (note.tenant_id, note.audit_ref)
                WHERE (approval.tenant_id, approval.artifact_id) = (%s, %s)
            """, (client.tenant_id, policy)).fetchall()
        self.assertEqual(audit, [([
            f"m04:attempt-policies:approve:{delegation}", "m15.skill_definition_decision:1.1.0",
        ], "R08", "Independent review recorded.")])

    def test_group_reason_and_operation_remain_purpose_bound(self):
        client = self.client
        group = client.fixture.group
        client.add_group_role("trainer", contracts.Role.TRAINER, group)
        client.trainer = client.sign_in("trainer")
        client.add_group_role("reviewer", contracts.Role.EXPERT_APPROVER, group)
        expert = client.step_up(client.sign_in("reviewer"))
        scope = dict(client.scope, group_id=str(group))
        path, tag, definition = self.draft_and_submit("skills", support.DRAFT["content"], scope=scope)
        reject = "definition_requires_revision"
        client.problem(404, "not_found", self.decide(path, "reject", expert, tag, code=reject))
        _, delegation = self.grant("skills", "reject", group=group)
        client.problem(404, "not_found", client.request("GET", path, actor=expert))
        client.problem(404, "not_found", client.approve(path, expert, tag))
        _, rejected = client.expect(200, self.decide(path, "reject", expert, tag, code=reject))
        self.assertEqual(rejected["status"], "rejected")
        with client.fixture.connect() as sql:
            events = sql.execute("""
                SELECT versions, reason_code FROM audit.audit_event
                WHERE tenant_id = %s AND resource_id = %s AND event_type = 'definition.rejected'
            """, (client.tenant_id, definition)).fetchall()
        self.assertEqual(events, [([
            f"m04:skills:reject:{delegation}", "m15.skill_definition_decision:1.1.0",
        ], reject)])
