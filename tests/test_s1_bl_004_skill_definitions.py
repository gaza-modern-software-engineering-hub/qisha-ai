"""Permanent regression, security, concurrency, and contract tests for S1-BL-004 batch 1."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json import dumps, loads
from secrets import token_urlsafe
from threading import Barrier, Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from test_f05_04_session import NOW, ORIGIN, POLICY
from test_s1_bl_004_skill_definitions_red import (
    APPROVE_REASON, COHORT, DRAFT, GROUP, OTHER_GROUP, PROGRAM, REASON_ENTRIES, SCOPE, SKILLS,
    SUBMIT_REASON, TENANT, fictional_id,
)

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02 import policy
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m04.definitions_http import create_definitions_handler


class SkillDefinitionRegressionTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.audit = []
        self.audit_available = True
        self.revoke_on_audit_type = None
        self.password = token_urlsafe(24)
        self.factor = token_urlsafe(24)
        self.foreign_tenant = fictional_id("foreign-tenant")
        self.identities = {
            "trainer": session.Identity(TENANT, fictional_id("trainer"), Role.TRAINER, 1),
            "peer-trainer": session.Identity(TENANT, fictional_id("peer-trainer"), Role.TRAINER, 1),
            "reviewer": session.Identity(TENANT, fictional_id("reviewer"), Role.EXPERT_APPROVER, 1),
            "other-reviewer": session.Identity(TENANT, fictional_id("other-reviewer"), Role.EXPERT_APPROVER, 1),
            "manager": session.Identity(TENANT, fictional_id("manager"), Role.TRAINING_MANAGER, 1),
            "me": session.Identity(TENANT, fictional_id("me"), Role.ME_OFFICER, 1),
            "trainee": session.Identity(TENANT, fictional_id("trainee"), Role.TRAINEE, 1),
            "foreign-trainer": session.Identity(self.foreign_tenant, fictional_id("foreign-trainer"), Role.TRAINER, 1),
        }
        self.accounts = {(row.tenant_id, row.user_id): row for row in self.identities.values()}
        trainer_id = self.identities["trainer"].user_id
        reviewer_scope = (PROGRAM, COHORT, GROUP)
        other_scope = (PROGRAM, COHORT, OTHER_GROUP)

        def assigned_roles(identity):
            if identity.user_id == trainer_id:
                return (Role.TRAINER, Role.EXPERT_APPROVER)
            return (self.accounts[(identity.tenant_id, identity.user_id)].role,)

        def role_scopes(identity):
            if identity.role not in assigned_roles(identity):
                return {}
            scope = other_scope if identity.user_id == self.identities["other-reviewer"].user_id else reviewer_scope
            reference = fictional_id(f"{identity.user_id}-{identity.role.value}-grant")
            return {reference: scope}

        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP}),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: self.accounts.get((tenant, user)),
            authenticate=lambda handle, password: self.identities.get(handle) if password == self.password else None,
            reauthenticate_identity=lambda identity, password: password == self.password,
            verify_factor=lambda identity, option, proof: proof == self.factor,
            assigned_roles=assigned_roles,
            assigned_role_scopes=role_scopes,
            record_event=self._record_audit,
        )
        self.assignment_rows = [
            StaffAssignmentView(
                tenant_id=tenant, user_id=self.identities[name].user_id, program_id=PROGRAM,
                cohort_id=COHORT, group_id=group, duty=duty,
                valid_from=NOW - timedelta(minutes=1), valid_until=None, revoked_at=None,
            )
            for name, tenant, group, duty in (
                ("trainer", TENANT, GROUP, "trainer"),
                ("trainer", TENANT, GROUP, "reviewer"),
                ("peer-trainer", TENANT, GROUP, "trainer"),
                ("reviewer", TENANT, GROUP, "reviewer"),
                ("other-reviewer", TENANT, OTHER_GROUP, "reviewer"),
                ("manager", TENANT, GROUP, "manager"),
                ("me", TENANT, GROUP, "me"),
                ("foreign-trainer", self.foreign_tenant, GROUP, "trainer"),
            )
        ]
        self.trainer = self.sign_in("trainer")
        self.peer_trainer = self.sign_in("peer-trainer")
        self.reviewer = self.sign_in("reviewer")
        self.route = create_definitions_handler(
            sessions=self.sessions,
            assignments=self,
            scopes={
                (TENANT, PROGRAM, COHORT, GROUP),
                (TENANT, PROGRAM, COHORT, OTHER_GROUP),
                (self.foreign_tenant, PROGRAM, COHORT, GROUP),
            },
            clock=lambda: self.now,
            record_audit=self._record_audit,
            reason_codes=REASON_ENTRIES,
        )

        route = self.route

        class Handler(BaseHTTPRequestHandler):
            def dispatch(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = loads(self.rfile.read(length)) if length else None
                status, headers, payload = route(self.command, self.path, dict(self.headers), body)
                encoded = dumps(payload).encode("utf-8")
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            do_GET = do_POST = do_PATCH = do_DELETE = dispatch

            def log_message(self, *args):
                pass

        stack = ExitStack()
        self.addCleanup(stack.close)
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(server.shutdown)
        self.endpoint = server.server_address

    def _record_audit(self, event):
        if not self.audit_available:
            raise RuntimeError("Synthetic audit unavailable")
        if self.revoke_on_audit_type and event.event_type == self.revoke_on_audit_type:
            self.revoke_on_audit_type = None
            self.assignment_rows = [
                row for row in self.assignment_rows
                if row.user_id != event.actor_id
            ]
        self.audit.append(event)

    def assignments(self, *, tenant_id, user_id, as_of):
        return tuple(
            row for row in self.assignment_rows if (row.tenant_id, row.user_id) == (tenant_id, user_id)
        )

    @staticmethod
    def proof(issued):
        return session.RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

    def sign_in(self, name):
        pre = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre.identifier, handle=name, password=self.password, proof=self.proof(pre),
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            pending = result.session
            result = self.sessions.complete_mfa(pending.identifier, self.factor, self.proof(pending))
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def step_up(self, issued):
        result = self.sessions.reauthenticate(
            issued.identifier, self.password, self.proof(issued), factor_proof=self.factor,
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def request(self, method, path, *, actor=None, body=None, etag=None, key=None,
                csrf=True, content_type="application/json", lang="en"):
        headers = {"Accept-Language": lang}
        if actor is not None:
            headers.update({
                "Cookie": f"__Host-qisha_session={actor.identifier}",
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
            })
            if csrf:
                headers["X-CSRF-Token"] = actor.csrf_token
        if body is not None:
            headers["Content-Type"] = content_type
        if etag is not None:
            headers["If-Match"] = etag
        if key is not None:
            headers["Idempotency-Key"] = key
        connection = HTTPConnection(*self.endpoint, timeout=5)
        try:
            connection.request(method, path, dumps(body) if body is not None else None, headers)
            with connection.getresponse() as response:
                return response.status, {k.lower(): v for k, v in response.getheaders()}, loads(response.read())
        finally:
            connection.close()

    def assert_problem(self, response, status, code):
        actual_status, headers, body = response
        self.assertEqual(actual_status, status, body)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertNotIn("etag", headers)
        self.assertEqual(body["status"], status)
        self.assertEqual(body["code"], code)
        self.assertEqual(body["type"], f"urn:qisha:problem:{code}")
        return body

    def create_draft(self, *, key=None, body=None):
        status, headers, data = self.request(
            "POST", SKILLS, actor=self.trainer, body=DRAFT if body is None else body,
            key=key or str(uuid4()),
        )
        self.assertEqual(status, 201, data)
        return f"{SKILLS}/{data['id']}", headers["etag"], data

    def test_definition_detail_uses_the_scoped_staff_schema(self):
        path, draft_etag, draft = self.create_draft()
        status, submitted_headers, submitted = self.request(
            "POST", path + "/submit", actor=self.trainer, body=SUBMIT_REASON, etag=draft_etag,
        )
        self.assertEqual(status, 200, submitted)
        reviewer = self.step_up(self.reviewer)
        status, headers, approved = self.request(
            "POST", path + "/approve", actor=reviewer, body=APPROVE_REASON, etag=submitted_headers["etag"],
        )
        self.assertEqual(status, 200, approved)
        expected_fields = {
            "id", "kind", "scope", "code", "namespace", "def_version", "status", "content",
            "content_sha256", "drafted_by", "approved_by", "supersedes_id", "version", "meta",
        }
        for role, actor in (
            (Role.TRAINER, self.peer_trainer),
            (Role.EXPERT_APPROVER, reviewer),
            (Role.TRAINING_MANAGER, self.sign_in("manager")),
            (Role.ME_OFFICER, self.sign_in("me")),
        ):
            with self.subTest(role=role):
                status, read_headers, detail = self.request("GET", path, actor=actor)
                self.assertEqual(status, 200, detail)
                self.assertEqual(set(detail), expected_fields)
                self.assertEqual(detail["drafted_by"], draft["drafted_by"])
                self.assertEqual(detail["approved_by"], self.identities["reviewer"].user_id)
                self.assertEqual(detail["content"], approved["content"])
                self.assertEqual(read_headers["etag"], headers["etag"])
        self.assert_problem(self.request("GET", path, actor=self.sign_in("trainee")), 404, "not_found")

    def test_unknown_projection_fails_closed_for_read_and_replay(self):
        key = str(uuid4())
        path, _, _ = self.create_draft(key=key)
        authorize = policy.authorize

        def incompatible_projection(**arguments):
            result = authorize(**arguments)
            if result.decision is not policy.Decision.PERMIT:
                return result
            obligations = replace(result.obligations, projection_profile="P-UNKNOWN")
            return replace(result, obligations=obligations)

        with patch.object(policy, "authorize", incompatible_projection):
            self.assert_problem(self.request("GET", path, actor=self.trainer), 404, "not_found")
            self.assert_problem(self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=key),
                                404, "not_found")
        self.assertEqual([event.event_type for event in self.audit].count("definition.replayed"), 0)

    def test_patch_draft_updates_content_and_rotates_etag_before_submit(self):
        path, etag_v1, draft = self.create_draft()
        updated_content = {**DRAFT["content"], "outcome_en": "Interpret a revised fictional table."}
        status, headers, patched = self.request(
            "PATCH", path, actor=self.trainer, body={"content": updated_content}, etag=etag_v1,
        )
        self.assertEqual(status, 200, patched)
        self.assertNotEqual(headers["etag"], etag_v1)
        self.assertEqual(patched["version"], 2)
        self.assertEqual(patched["content"], updated_content)

        # Peer trainer in the same scope cannot edit or submit another drafter's draft.
        self.assert_problem(
            self.request("PATCH", path, actor=self.peer_trainer, body={"content": DRAFT["content"]},
                         etag=headers["etag"]),
            403, "forbidden",
        )
        self.assert_problem(
            self.request("POST", path + "/submit", actor=self.peer_trainer, body=SUBMIT_REASON, etag=headers["etag"]),
            403, "forbidden",
        )

        # Submit with current ETag, then PATCH is blocked with 409 state_conflict (and stale ETag -> 412).
        status, sub_headers, submitted = self.request(
            "POST", path + "/submit", actor=self.trainer, body=SUBMIT_REASON, etag=headers["etag"],
        )
        self.assertEqual(status, 200, submitted)
        self.assert_problem(
            self.request("PATCH", path, actor=self.trainer, body={"content": DRAFT["content"]},
                         etag=headers["etag"]),
            412, "precondition_failed",
        )
        self.assert_problem(
            self.request("PATCH", path, actor=self.trainer, body={"content": DRAFT["content"]},
                         etag=sub_headers["etag"]),
            409, "state_conflict",
        )

    def test_idempotency_replay_conflict_ttl_expiry_and_natural_uniqueness(self):
        key = str(uuid4())
        path, etag, draft = self.create_draft(key=key)

        # Same key + same payload replays safely with Idempotent-Replayed: true.
        status, headers, replay = self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=key)
        self.assertEqual(status, 201, replay)
        self.assertEqual(headers["idempotent-replayed"], "true")
        self.assertEqual(headers["etag"], etag)
        self.assertEqual(replay["id"], draft["id"])

        revised = {**DRAFT["content"], "outcome_en": "Explain the revised synthetic indicator."}
        status, _, _ = self.request(
            "PATCH", path, actor=self.trainer, body={"content": revised}, etag=etag,
        )
        self.assertEqual(status, 200)
        status, headers, replay = self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=key)
        self.assertEqual(status, 201, replay)
        self.assertEqual(headers["idempotent-replayed"], "true")
        self.assertEqual(headers["etag"], etag)
        self.assertEqual(replay["content"], draft["content"])
        self.assertEqual(replay["version"], 1)
        events = [event for event in self.audit
                  if event.event_type == "definition.replayed" and event.reference == replay["meta"]["request_id"]]
        self.assertEqual(len(events), 1)

        # Same key + different payload -> 409 idempotency_key_reused.
        other_body = {**DRAFT, "code": "L2-SKILL-02"}
        self.assert_problem(
            self.request("POST", SKILLS, actor=self.trainer, body=other_body, key=key),
            409, "idempotency_key_reused",
        )

        # Different key + same (tenant, scope, namespace, code, def_version) -> 409 state_conflict.
        self.assert_problem(
            self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=str(uuid4())),
            409, "state_conflict",
        )

        # Expired replay key cannot replay and hits natural key conflict.
        self.now += timedelta(minutes=5)
        self.assert_problem(
            self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=key),
            409, "state_conflict",
        )

    def test_decision_notes_are_referenced_without_exposing_the_text(self):
        path, etag, draft = self.create_draft()
        reviewer = self.step_up(self.reviewer)
        for action, actor, event_type, payload in (
            ("submit", self.trainer, "definition.submitted", SUBMIT_REASON),
            ("approve", reviewer, "definition.approved", APPROVE_REASON),
        ):
            note = f"Synthetic {action} justification"
            reason = {"reason": {**payload["reason"], "note": f" {note} "}}
            status, headers, body = self.request("POST", f"{path}/{action}", actor=actor,
                                                 body=reason, etag=etag)
            self.assertEqual(status, 200, body)
            self.assertNotIn(note, dumps(body))
            etag = headers["etag"]
            (event,) = [item for item in self.audit if item.event_type == event_type]
            self.assertEqual(event.resource_id, draft["id"])
            self.assertEqual(event.justification_ref, event.event_id)
            self.assertNotIn(note, repr(event))
            self.assertEqual(self.route._store.justifications[(TENANT, event.justification_ref)], note)

    def test_audit_failure_fails_closed_without_mutating_state(self):
        self.audit_available = False
        self.assert_problem(
            self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=str(uuid4())),
            503, "unavailable",
        )
        self.audit_available = True

        path, etag, _ = self.create_draft()
        self.audit_available = False
        self.assert_problem(
            self.request("PATCH", path, actor=self.trainer,
                         body={"content": {**DRAFT["content"], "title_en": "Blocked"}}, etag=etag),
            503, "unavailable",
        )
        self.assert_problem(
            self.request("POST", path + "/submit", actor=self.trainer, body=SUBMIT_REASON, etag=etag),
            503, "unavailable",
        )
        self.audit_available = True
        status, headers, detail = self.request("GET", path, actor=self.trainer)
        self.assertEqual(status, 200)
        self.assertEqual(headers["etag"], etag)
        self.assertEqual(detail["status"], "draft")
        self.assertEqual(detail["content"], DRAFT["content"])

        status, sub_headers, _ = self.request(
            "POST", path + "/submit", actor=self.trainer, body=SUBMIT_REASON, etag=etag,
        )
        self.assertEqual(status, 200)
        reviewer = self.step_up(self.reviewer)
        self.audit_available = False
        self.assert_problem(
            self.request("POST", path + "/approve", actor=reviewer, body=APPROVE_REASON, etag=sub_headers["etag"]),
            503, "unavailable",
        )
        self.audit_available = True
        _, _, after = self.request("GET", path, actor=reviewer)
        self.assertEqual(after["status"], "submitted")
        self.assertIsNone(after["approved_by"])
        self.assertIsNone(after["content_sha256"])

    def test_immediate_revocation_and_midflight_assignment_withdrawal_prevent_mutation(self):
        path, etag, _ = self.create_draft()
        # Revoke assignment mid-flight during audit recording for PATCH.
        self.revoke_on_audit_type = "definition.draft_updated"
        resp = self.request(
            "PATCH", path, actor=self.trainer,
            body={"content": {**DRAFT["content"], "title_en": "Revoked midflight"}}, etag=etag,
        )
        self.assertIn(resp[0], (403, 404), resp)
        self.assert_problem(self.request("GET", path, actor=self.trainer), 404, "not_found")
        # Peer trainer still sees untouched draft v1.
        status, headers, detail = self.request("GET", path, actor=self.peer_trainer)
        self.assertEqual(status, 200)
        self.assertEqual(headers["etag"], etag)
        self.assertEqual(detail["content"], DRAFT["content"])

        # Session revocation rejects immediately on the next request with 401.
        self.assertTrue(self.sessions.revoke_session(self.peer_trainer.identifier))
        self.assert_problem(self.request("GET", path, actor=self.peer_trainer), 401, "unauthenticated")

    def test_tenant_isolation_bilingual_errors_and_contract_validation(self):
        path, etag, _ = self.create_draft()
        foreign = self.sign_in("foreign-trainer")
        absent = f"{SKILLS}/{uuid4()}"

        # Byte-identical 404 between foreign tenant, trainee, and missing UUID.
        r_foreign = self.request("GET", path, actor=foreign)
        r_absent = self.request("GET", absent, actor=self.trainer)
        self.assertEqual(r_foreign[0], 404)
        self.assertEqual(r_foreign[1], r_absent[1])
        self.assertEqual({k: v for k, v in r_foreign[2].items() if k != "request_id"},
                         {k: v for k, v in r_absent[2].items() if k != "request_id"})

        # Out-of-scope user gets 404 even on PATCH/POST/DELETE (never 405).
        self.assert_problem(
            self.request("DELETE", path, actor=foreign), 404, "not_found",
        )
        # In-scope user gets 405 with Allow header.
        status, headers, body = self.request("DELETE", path, actor=self.trainer, lang="ar")
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "GET, PATCH")
        self.assertEqual(body["title"], "الطريقة غير مسموحة")

        # Prohibited fields and non-JSON content are rejected without echoing sentinel values.
        sentinel = "SYNTHETIC-SENTINEL-DO-NOT-ECHO"
        bad = self.request(
            "POST", SKILLS, actor=self.trainer,
            body={**DRAFT, "tenant_id": sentinel}, key=str(uuid4()),
        )
        self.assert_problem(bad, 422, "field_not_permitted")
        self.assertNotIn(sentinel, repr(bad))
        self.assertNotIn(sentinel, repr(self.audit))

        self.assert_problem(
            self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=str(uuid4()),
                         content_type="text/plain"),
            415, "unsupported_media_type",
        )
        self.assert_problem(
            self.request("POST", SKILLS, actor=self.trainer, body=DRAFT, key=str(uuid4()), csrf=False),
            403, "csrf_rejected",
        )
        self.assert_problem(
            self.request("POST", SKILLS, actor=None, body=DRAFT, key=str(uuid4()), csrf=False),
            401, "unauthenticated",
        )
        self.assert_problem(
            self.request("GET", f"/api/v1/definitions/unknown/{uuid4()}", actor=self.trainer),
            404, "not_found",
        )
        # The content of recommendation rules is deferred to an institution, so no route writes one.
        for method, path in (("POST", ""), ("GET", ""), ("GET", f"/{uuid4()}"), ("PATCH", f"/{uuid4()}"),
                             ("POST", f"/{uuid4()}/submit"), ("POST", f"/{uuid4()}/approve")):
            for actor in (self.trainer, self.reviewer):
                with self.subTest(method=method, path=path):
                    self.assert_problem(
                        self.request(method, "/api/v1/definitions/recommendation-rules" + path, actor=actor,
                                     body=DRAFT if method != "GET" else None, key=str(uuid4())),
                        404, "not_found",
                    )

    def test_concurrent_patch_with_same_etag_returns_one_success_and_one_412(self):
        path, etag, _ = self.create_draft()
        barrier = Barrier(2)

        def do_patch(suffix):
            barrier.wait(timeout=5)
            return self.request(
                "PATCH", path, actor=self.trainer,
                body={"content": {**DRAFT["content"], "title_en": f"Concurrent {suffix}"}},
                etag=etag,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(do_patch, ("A", "B")))
        self.assertCountEqual([r[0] for r in results], [200, 412])
        winner = next(r for r in results if r[0] == 200)
        _, headers, detail = self.request("GET", path, actor=self.trainer)
        self.assertEqual(headers["etag"], winner[1]["etag"])
        self.assertEqual(detail["version"], 2)


if __name__ == "__main__":
    unittest.main()
