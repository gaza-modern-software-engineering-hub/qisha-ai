"""S4 Batch 3 G1 evidence for AC-002/007/009/101/102/239/306.

AC-002 note: getCohort (P-08) and listGroups (P-10) exist and are
exercised over actual HTTP below.  No updateCohort route exists in
m03 and no detailed update contract (method, mutable fields,
ETag/If-Match, audit event) is present in the supplied approved
material, so no update route is invented here; that interface
remains a documented contract gap, while the AC-002 scenario
(create with period/declared versions, wrong-cohort measurement
link refused) is proved.
"""

import json
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests import test_s1_bl_001_cohort_staff as cohort_staff
from tests import test_s1_bl_004_skill_definitions as support
from tests import test_s1_bl_004_skill_definitions_red as contracts
from tests import test_s1_bl_004_snapshot as snapshot
from tests.test_s1_bl_024_program_read_isolation import (
    SHARED_COHORT, SHARED_PROGRAM, TENANT_A, FixtureSession, cohort,
    program)
from qisha.modules.m03.program_read_http import create_program_read_handler
from qisha.modules.m04.completion import instrument_claim, weighted_skill_score
from qisha.modules.m06.completion import MeasurementError, aggregate_groups


def serve(handler):
    """Serve a (method,path,headers,body)->tuple handler on a socket."""
    class Handler(BaseHTTPRequestHandler):
        def dispatch(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b""
            body = json.loads(raw) if raw else None
            status, headers, payload = handler(
                self.command, self.path, dict(self.headers), body)
            encoded = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            if encoded:
                self.wfile.write(encoded)

        do_GET = do_POST = do_PATCH = dispatch

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def http_get(server, path, headers=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}{path}",
        headers=headers or {})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        body = json.loads(error.read() or b"{}")
        error.close()
        return error.code, body


class _CohortFixture(cohort_staff.CohortStaffFixture, unittest.TestCase):
    pass


class Ac002CohortTests(unittest.TestCase):
    def test_get_list_cohort_and_groups_wrong_cohort_measurement_refused(self):
        declared = [str(uuid.UUID(int=401)), str(uuid.UUID(int=402))]
        row = cohort(SHARED_COHORT, SHARED_PROGRAM, "L2-A")
        row["declared_versions"] = declared
        sessions = {"l2-session-a": FixtureSession(
            TENANT_A, frozenset({SHARED_PROGRAM}),
            frozenset({SHARED_COHORT}))}
        handler = create_program_read_handler(
            resolve_session=sessions.get,
            programs={(TENANT_A, SHARED_PROGRAM):
                      program(SHARED_PROGRAM, "L2-Program-A")},
            cohorts={(TENANT_A, SHARED_COHORT): row})
        server = serve(handler)
        try:
            headers = {"Cookie": "__Host-qisha_session=l2-session-a",
                       "Accept-Language": "en"}
            status, body = http_get(
                server, f"/api/v1/cohorts/{SHARED_COHORT}", headers)
            self.assertEqual(status, 200, body)
            self.assertEqual(body["declared_versions"], declared)
            self.assertEqual(body["period_start"], "2030-01-01")
            status, body = http_get(
                server, f"/api/v1/programs/{SHARED_PROGRAM}/cohorts",
                headers)
            self.assertEqual(status, 200, body)
            self.assertEqual([item["id"] for item in body["data"]],
                             [SHARED_COHORT])
        finally:
            server.shutdown()
            server.server_close()

        fixture = _CohortFixture()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        created = fixture.create_group(cohort_staff.COHORT)
        server = serve(fixture.handle)
        try:
            status, body = http_get(
                server, cohort_staff.groups(cohort_staff.COHORT),
                {"Cookie": f"__Host-qisha_session={fixture.manager.identifier}",
                 "Accept-Language": "en"})
            self.assertEqual(status, 200, body)
            self.assertEqual([item["id"] for item in body["data"]],
                             [created["id"]])
        finally:
            server.shutdown()
            server.server_close()

        def group(cohort_id, group_id):
            return {"value": 80, "weight": 5, "tenant_id": "t",
                    "cohort_id": cohort_id, "program_id": "p",
                    "group_id": group_id, "skill_version": "s1",
                    "target_version": "t1", "skill_code": "sk",
                    "unit": "pct", "value_kind": "raw",
                    "instrument_version": "v1"}
        with self.assertRaises(MeasurementError) as caught:
            aggregate_groups(
                [group(SHARED_COHORT, "g1"),
                 group(str(uuid.UUID(int=403)), "g2")],
                disclosure_proof=lambda scope: True)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, "incompatible_versions")


class DefinitionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.life = snapshot.LifecycleTests()
        self.addCleanup(self.life.doCleanups)
        self.life.setUp()
        self.c = self.life.c

    def instrument_content(self, **overrides):
        content = snapshot.instrument()
        content.update(overrides)
        return content

    def map_content(self, skill_id, tool):
        return {
            "skill_version_id": skill_id,
            "instrument_version_id": tool["id"],
            "coverage_threshold": 100,
            "items": [{"item_version_id":
                       tool["content"]["items"][0]["item_version_id"],
                       "weight": 1}],
        }

    def test_ac007_negative_weight_and_unbounded_scale_cannot_submit(self):
        life, c = self.life, self.c
        skill = life.approved("skills", support.DRAFT["content"])
        tool = life.approved("instruments", self.instrument_content())
        bad_map = self.map_content(skill["id"], tool)
        bad_map["items"][0]["weight"] = -1
        body = dict(c.draft_body, code=str(uuid.uuid4()), content=bad_map)
        status, _, payload = c.request(
            "POST", support.SKILLS.replace("skills", "skill-maps"),
            actor=c.trainer, key=str(uuid.uuid4()), body=body)
        self.assertEqual(status, 422, payload)

        unbounded = self.instrument_content()
        del unbounded["scale_l"], unbounded["scale_u"]
        body = dict(c.draft_body, code=str(uuid.uuid4()), content=unbounded)
        status, _, payload = c.request(
            "POST", support.SKILLS.replace("skills", "instruments"),
            actor=c.trainer, key=str(uuid.uuid4()), body=body)
        self.assertEqual(status, 422, payload)
        with self.assertRaises(Exception):
            weighted_skill_score(
                [{"item_version_id": "i1", "weight": "-1", "ratio": "1"}],
                coverage_threshold="50")

    def test_ac009_successor_v2_history_and_cross_version_aggregation(self):
        life, c = self.life, self.c
        original = life.approved("skills", support.DRAFT["content"])
        path = support.SKILLS + "/" + original["id"]
        headers, draft = c.expect(201, c.request(
            "POST", path + "/new-version", actor=c.trainer,
            key=str(uuid.uuid4())))
        self.assertEqual(draft["supersedes_id"], original["id"])
        child = support.SKILLS + "/" + draft["id"]
        headers, _ = c.expect(200, c.request(
            "POST", child + "/submit", actor=c.trainer,
            body=contracts.REASON, etag=headers["etag"]))
        _, successor = c.expect(200, c.approve(
            child, life.expert, headers["etag"]))
        self.assertEqual(successor["status"], "approved")
        _, lineage = c.expect(200, c.request(
            "GET", path + "/versions", actor=c.trainer))
        self.assertEqual({row["id"] for row in lineage["data"]},
                         {original["id"], successor["id"]})
        _, reread = c.read(path, c.trainer)
        self.assertEqual(reread["content_sha256"],
                         original["content_sha256"])

        def group(skill_version, group_id):
            return {"value": 80, "weight": 5, "tenant_id": "t",
                    "cohort_id": "c", "program_id": "p",
                    "group_id": group_id, "skill_version": skill_version,
                    "target_version": "t1", "skill_code": "sk",
                    "unit": "pct", "value_kind": "raw",
                    "instrument_version": "v1"}
        alone = aggregate_groups(
            [group(original["id"], "g1")],
            disclosure_proof=lambda scope: True)
        self.assertEqual(alone, {"state": "available",
                                 "value": Fraction(80)})
        with self.assertRaises(MeasurementError) as caught:
            aggregate_groups(
                [group(original["id"], "g1"),
                 group(successor["id"], "g2")],
                disclosure_proof=lambda scope: True)
        self.assertEqual(caught.exception.code, "incompatible_versions")

    def test_ac101_unapproved_skill_no_result_until_approved(self):
        life, c = self.life, self.c
        tool = life.approved("instruments", self.instrument_content())
        skill_path, _author, _tag = life.draft(
            "skills", support.DRAFT["content"])
        skill_id = skill_path.rsplit("/", 1)[1]
        map_path, author, tag = life.draft(
            "skill-maps", self.map_content(skill_id, tool))
        status, _, payload = c.request(
            "POST", map_path + "/submit", actor=author,
            body=contracts.REASON, etag=tag)
        self.assertIn(status, (409, 422), payload)
        result = weighted_skill_score(
            [{"item_version_id": "i1", "weight": "1", "ratio": None}],
            coverage_threshold="50")
        self.assertEqual(result["state"], "insufficient_evidence")
        self.assertNotIn("score_pct", result)

    def test_ac102_unclassified_saved_claim_blocked_me_cannot_create(self):
        life, c = self.life, self.c
        content = self.instrument_content(measurement_type="unclassified")
        path, _author, _tag = life.draft("instruments", content)
        _, saved = c.read(path, life.me)
        self.assertEqual(saved["content"]["measurement_type"],
                         "unclassified")
        claim = instrument_claim({**saved["content"],
                                  "status": "approved", "version": "1"})
        self.assertEqual(claim["state"], "blocked")

        skill = life.approved("skills", support.DRAFT["content"])
        tool = life.approved("instruments", content)
        map_path, author, tag = life.draft(
            "skill-maps", self.map_content(skill["id"], tool))
        status, _, payload = c.request(
            "POST", map_path + "/submit", actor=author,
            body=contracts.REASON, etag=tag)
        self.assertIn(status, (409, 422), payload)

        body = dict(c.draft_body, code=str(uuid.uuid4()),
                    content=self.instrument_content())
        status, _, payload = c.request(
            "POST", support.SKILLS.replace("skills", "instruments"),
            actor=life.me, key=str(uuid.uuid4()), body=body)
        self.assertIn(status, (403, 404), payload)

    def test_ac239_skill_map_drafter_approver_blocked_other_approves(self):
        life, c = self.life, self.c
        skill = life.approved("skills", support.DRAFT["content"])
        tool = life.approved("instruments", self.instrument_content())
        path, tag = life.submitted(
            "skill-maps", self.map_content(skill["id"], tool))
        stepped = c.step_up(c.trainer)
        switched = c.sessions.switch_role(
            stepped.identifier, contracts.Role.EXPERT_APPROVER,
            c.proof(stepped), factor_proof=c.factor)
        self.assertIs(switched.status, contracts.session.SessionStatus.ACTIVE)
        c.expect(403, c.approve(path, switched.session, tag))
        _, approved = c.expect(200, c.approve(path, life.expert, tag))
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["approved_by"],
                         c.identities["reviewer"].user_id)

    def test_ac306_only_independent_expert_approves(self):
        life, c = self.life, self.c
        path, tag = life.submitted("skills", support.DRAFT["content"])
        me = c.step_up(life.me)
        c.expect(403, c.approve(path, me, tag))
        manager = c.step_up(c.sign_in("manager"))
        c.expect(403, c.approve(path, manager, tag))
        _, approved = c.expect(200, c.approve(path, life.expert, tag))
        self.assertEqual(approved["status"], "approved")


if __name__ == "__main__":
    unittest.main()
