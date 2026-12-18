"""Synthetic L2 Red contracts for the first M04 skill-definition review path.

W04-03 section 7.6 and OpenAPI D-02 through D-06, with R07 scope,
FR-008/009/101/231 and the relevant parts of AC-008/009/239/306.
The fixture creates no training or participant records.
"""

import unittest
from contextlib import ExitStack
from datetime import timedelta
from importlib import import_module
from importlib.util import find_spec
from json import dumps, loads
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from os import getenv
from secrets import token_urlsafe
from threading import Thread
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import test_f05_03_postgres as postgres

from test_f05_04_session import NOW, ORIGIN, POLICY

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.contracts import AuditOutcome


ADAPTER = "qisha.modules.m04.definitions_http"
SKILLS = "/api/v1/definitions/skills"
REASON = {"reason": {"code": "synthetic_definition_review"}}


def fictional_id(label):
    return str(uuid5(NAMESPACE_URL, f"{ORIGIN}/s1-bl-004/fictional/{label}"))


TENANT, PROGRAM, COHORT, GROUP, OTHER_GROUP = map(
    fictional_id, ("tenant", "program", "cohort", "group", "other-group"),
)
SCOPE = {"program_id": PROGRAM, "cohort_id": COHORT, "group_id": GROUP}
DRAFT = {
    "namespace": "l2-contracts",
    "code": "L2-SKILL-01",
    "def_version": "1",
    "scope": SCOPE,
    # DefinitionDraftCreate leaves the inner content object open. These field
    # names are a fixture convention for the bilingual DR-006 skill outcome.
    "content": {
        "title_ar": "مهارة اصطناعية",
        "title_en": "Synthetic skill",
        "outcome_ar": "يفسّر المتدرّب جدولًا اصطناعيًا.",
        "outcome_en": "Interpret a fictional table.",
    },
}


class SkillDefinitionHTTPContracts(unittest.TestCase):
    def fixture_ids(self):
        return TENANT, PROGRAM, COHORT, GROUP, OTHER_GROUP

    def setUp(self):
        self.now = NOW
        self.audit = []
        self.tenant_id, self.program_id, self.cohort_id, self.group_id, self.other_group_id = (
            self.fixture_ids()
        )
        self.scope = {
            "program_id": self.program_id,
            "cohort_id": self.cohort_id,
            "group_id": self.group_id,
        }
        self.other_scope = {
            "program_id": self.program_id,
            "cohort_id": self.cohort_id,
            "group_id": self.other_group_id,
        }
        self.draft_body = {**DRAFT, "scope": self.scope}
        self.password = token_urlsafe(24)
        self.factor = token_urlsafe(24)
        self.identities = {
            name: session.Identity(self.tenant_id, fictional_id(name), role, 1)
            for name, role in (
                ("me", Role.ME_OFFICER), ("trainer", Role.TRAINER), ("reviewer", Role.EXPERT_APPROVER),
                ("other-reviewer", Role.EXPERT_APPROVER), ("manager", Role.TRAINING_MANAGER),
            )
        }
        accounts = {(row.tenant_id, row.user_id): row for row in self.identities.values()}
        trainer_id = self.identities["trainer"].user_id
        reviewer_scope = (self.program_id, self.cohort_id, self.group_id)
        other_scope = (self.program_id, self.cohort_id, self.other_group_id)

        def assigned_roles(identity):
            if identity.user_id == trainer_id:
                return (Role.TRAINER, Role.EXPERT_APPROVER)
            return (accounts[(identity.tenant_id, identity.user_id)].role,)

        def role_scopes(identity):
            if identity.role not in assigned_roles(identity):
                return {}
            scope = other_scope if identity.user_id == self.identities["other-reviewer"].user_id else reviewer_scope
            reference = fictional_id(f"{identity.user_id}-{identity.role.value}-grant")
            return {reference: scope}

        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP}),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: accounts.get((tenant, user)),
            authenticate=lambda handle, password: self.identities.get(handle) if password == self.password else None,
            reauthenticate_identity=lambda identity, password: password == self.password,
            verify_factor=lambda identity, option, proof: proof == self.factor,
            assigned_roles=assigned_roles,
            assigned_role_scopes=role_scopes,
            record_event=self.audit.append,
        )
        self.assignment_rows = tuple(
            StaffAssignmentView(
                tenant_id=self.tenant_id, user_id=self.identities[name].user_id,
                program_id=self.program_id, cohort_id=self.cohort_id,
                group_id=group, duty=duty, valid_from=NOW - timedelta(minutes=1), valid_until=None, revoked_at=None,
            )
            for name, group, duty in (
                ("me", self.group_id, "me"),
                ("trainer", self.group_id, "trainer"), ("trainer", self.group_id, "reviewer"),
                ("reviewer", self.group_id, "reviewer"),
                ("other-reviewer", self.other_group_id, "reviewer"),
                ("manager", self.group_id, "manager"),
            )
        )
        self.trainer = self.sign_in("trainer")
        self.reviewer = self.sign_in("reviewer")
        self.route = self.make_handler()
        self._start_server(self.route)

    def make_handler(self):
        self.assertIsNotNone(find_spec(ADAPTER), "API-D-02 through D-06 require the M04 definitions HTTP adapter.")
        return import_module(ADAPTER).create_definitions_handler(
            sessions=self.sessions, assignments=self,
            scopes={
                (self.tenant_id, self.program_id, self.cohort_id, self.group_id),
                (self.tenant_id, self.program_id, self.cohort_id, self.other_group_id),
            },
            clock=lambda: self.now, record_audit=self.audit.append,
        )

    def _start_server(self, route):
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

            do_GET = do_POST = do_PATCH = dispatch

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

    def eligible_reviewers(self, *, tenant_id, scope, kind, as_of):
        return frozenset(
            row.user_id for row in self.assignment_rows
            if row.tenant_id == tenant_id and row.duty == "reviewer"
            and (row.program_id, row.cohort_id, row.group_id) == scope
            and row.valid_from <= as_of and (row.valid_until is None or as_of < row.valid_until)
            and (row.revoked_at is None or as_of < row.revoked_at)
        )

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

    def request(self, method, path, *, actor, body=None, etag=None, key=None):
        headers = {
            "Cookie": f"__Host-qisha_session={actor.identifier}",
            "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": actor.csrf_token,
            "Accept-Language": "en",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if etag is not None:
            headers["If-Match"] = etag
        if key is not None:
            headers["Idempotency-Key"] = key
        connection = HTTPConnection(*self.endpoint, timeout=5)
        try:
            connection.request(method, path, dumps(body) if body is not None else None, headers)
            with connection.getresponse() as response:
                return response.status, {key.lower(): value for key, value in response.getheaders()}, loads(
                    response.read(),
                )
        finally:
            connection.close()

    def expect(self, expected, response):
        status, headers, body = response
        self.assertEqual(status, expected, body)
        return headers, body

    def problem(self, status, code, response):
        headers, body = self.expect(status, response)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertEqual(body["code"], code)
        self.assertEqual(body["status"], status)

    def create_draft(self):
        _, body = self.expect(
            201,
            self.request("POST", SKILLS, actor=self.trainer, body=self.draft_body, key=str(uuid4())),
        )
        self.assertEqual(body["kind"], "skills")
        self.assertEqual(body["status"], "draft")
        return f"{SKILLS}/{UUID(body['id'])}", body

    def read(self, path, actor):
        headers, body = self.expect(200, self.request("GET", path, actor=actor))
        etag = headers["etag"]
        self.assertRegex(etag, r'^"[^"]+"$')
        return etag, body

    def submit(self):
        path, _ = self.create_draft()
        original, _ = self.read(path, self.trainer)
        headers, submitted = self.expect(200, self.request(
            "POST", path + "/submit", actor=self.trainer, body=REASON, etag=original,
        ))
        self.assertEqual(submitted["status"], "submitted")
        current, detail = self.read(path, self.reviewer)
        self.assertNotEqual(original, current)
        self.assertEqual(headers["etag"], current)
        self.assertEqual(detail["status"], "submitted")
        return path, original, current

    def approve(self, path, actor, etag):
        return self.request("POST", path + "/approve", actor=actor, body=REASON, etag=etag)

    def test_d02_and_d03_create_and_read_l2_skill_draft(self):
        path, draft = self.create_draft()
        self.assertEqual(draft["scope"], self.scope)
        self.assertEqual(draft["content"], self.draft_body["content"])
        etag, read = self.read(path, self.trainer)
        self.assertEqual(read["id"], draft["id"])
        self.assertEqual(read["status"], "draft")
        self.assertIsNone(read.get("content_sha256"))
        changed = {
            "content": {
                **self.draft_body["content"],
                "outcome_en": "Interpret another fictional table.",
            },
        }
        headers, edited = self.expect(200, self.request(
            "PATCH", path, actor=self.trainer, body=changed, etag=etag,
        ))
        self.assertNotEqual(headers["etag"], etag)
        self.assertEqual(edited["version"], 2)
        self.assertEqual(edited["content"], changed["content"])

    def test_d05_and_d06_submit_and_approve_as_a_scoped_expert_with_current_if_match(self):
        path, old, current = self.submit()
        self.expect(403, self.approve(path, self.reviewer, current))
        reviewer = self.step_up(self.reviewer)
        self.problem(428, "precondition_required", self.approve(path, reviewer, None))
        self.problem(412, "precondition_failed", self.approve(path, reviewer, old))
        headers, version = self.expect(200, self.approve(path, reviewer, current))
        self.assertNotEqual(headers["etag"], current)
        self.assertEqual(version["status"], "approved")
        self.assertEqual(version["approved_by"], self.identities["reviewer"].user_id)
        self.assertRegex(version["content_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(version["content"], self.draft_body["content"])

    def test_d06_rejects_self_approval_after_a_real_role_switch(self):
        path, _, etag = self.submit()
        stepped = self.step_up(self.trainer)
        switched = self.sessions.switch_role(
            stepped.identifier, Role.EXPERT_APPROVER, self.proof(stepped), factor_proof=self.factor,
        )
        self.assertIs(switched.status, session.SessionStatus.ACTIVE)
        self.assertEqual(switched.identity.user_id, self.identities["trainer"].user_id)
        self.assertEqual(switched.identity.role, Role.EXPERT_APPROVER)
        self.expect(403, self.approve(path, switched.session, etag))
        self.expect(200, self.approve(path, self.step_up(self.reviewer), etag))

    def test_d06_rejects_an_expert_in_another_group_and_a_scoped_manager(self):
        path, _, etag = self.submit()
        outsider = self.step_up(self.sign_in("other-reviewer"))
        self.problem(404, "not_found", self.request("GET", path, actor=outsider))
        self.assertIn(self.approve(path, outsider, etag)[0], (403, 404))
        manager = self.step_up(self.sign_in("manager"))
        self.expect(403, self.approve(path, manager, etag))
        self.expect(200, self.approve(path, self.step_up(self.reviewer), etag))

    def assert_write_denied(self, request_id):
        events = [
            event for event in self.audit
            if event.event_type == "definition.write_denied" and event.reference == request_id
        ]
        self.assertEqual(len(events), 1)
        self.assertIs(events[0].outcome, AuditOutcome.DENIED)

    def test_d02_reuses_expired_key_for_new_natural_key(self):
        key = str(uuid4())
        def create(body):
            return self.expect(201, self.request(
                "POST", SKILLS, actor=self.trainer, body=body, key=key,
            ))[1]["id"]

        original = create(self.draft_body)
        self.now += timedelta(minutes=5)
        changed = {**self.draft_body, "code": "L2-SKILL-02"}
        replacement = create(changed)
        self.assertNotEqual(original, replacement)
        self.assertEqual(create(changed), replacement)

    def test_d04_denies_direct_patch_of_approved_version_and_preserves_its_hash(self):
        path, _, etag = self.submit()
        _, approved = self.expect(200, self.approve(path, self.step_up(self.reviewer), etag))
        current, _ = self.read(path, self.trainer)
        changed = {
            "content": {
                **self.draft_body["content"],
                "outcome_en": "Interpret a different fictional example.",
            },
        }
        response = self.request("PATCH", path, actor=self.trainer, body=changed, etag=current)
        self.problem(409, "definition_immutable", response)
        self.assert_write_denied(str(UUID(response[2]["request_id"])))
        after_etag, after = self.read(path, self.trainer)
        self.assertEqual(after_etag, current)
        self.assertEqual(after["status"], "approved")
        self.assertEqual(after["content"], approved["content"])
        self.assertEqual(after["content_sha256"], approved["content_sha256"])


@unittest.skipUnless(getenv("QISHA_BL004_POSTGRES") == "1",
                     "requires the disposable S1-BL-004 PostgreSQL runner")
class PostgresSkillDefinitionHTTPContracts(SkillDefinitionHTTPContracts):
    @classmethod
    def setUpClass(cls):
        postgres.PostgresIsolationTests.setUpClass()
        result = postgres.PostgresIsolationTests.query(
            postgres.ADMIN, "SELECT to_regclass('defs.skill_version') IS NOT NULL;",
        )
        if result.returncode or result.stdout.strip() != "t":
            raise RuntimeError("BLOCKED: apply the S1-BL-004 skill definition migration first")

    def fixture_ids(self):
        return (
            postgres.TENANT_A,
            fictional_id("postgres-program"),
            fictional_id("postgres-cohort"),
            GROUP,
            OTHER_GROUP,
        )

    def setUp(self):
        self.db = postgres.PostgresIsolationTests()
        self.db.seed()
        tenant_id, program_id, cohort_id, _, _ = self.fixture_ids()
        self.db.rows(postgres.ADMIN, f"""
            INSERT INTO core.program (tenant_id, id, program_code, program_version)
            VALUES ('{tenant_id}', '{program_id}', 'S1-BL-004-SYNTHETIC', '1');
            INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
            VALUES ('{tenant_id}', '{cohort_id}', '{program_id}', 'S1-BL-004-SYNTHETIC',
                    '[2030-01-01,2030-02-01)');
        """)
        self.application_dsn = (
            f"host=127.0.0.1 port={self.db.port} dbname={postgres.DATABASE} "
            f"user={postgres.APP} connect_timeout=5"
        )
        self.proofs = {}
        super().setUp()

    def issue_binding(self, actor):
        from hashlib import sha256

        identity = self.sessions.current(actor.session_id, allow_scoped=True)
        if not identity or (identity.tenant_id, identity.user_id, identity.role, identity.auth_epoch) != (
                actor.tenant_id, actor.user_id, actor.active_role, actor.auth_epoch):
            return None
        key = (actor.session_id, actor.auth_epoch, actor.active_role, actor.user_id, actor.tenant_id)
        if key not in self.proofs:
            proof = token_urlsafe(32)
            digest = sha256(proof.encode()).hexdigest()
            sid = sha256(actor.session_id.encode()).hexdigest()
            contracts_db = postgres.PostgresIsolationTests()
            contracts_db.rows(postgres.ADMIN, f"""
                INSERT INTO f05_03_private.session_grant
                    (digest, tenant_id, login_role, expires_at, definition_actor,
                     definition_role, definition_epoch, definition_session)
                VALUES (decode('{digest}','hex'), '{UUID(actor.tenant_id)}', 'qisha_app',
                        clock_timestamp() + interval '5 minutes', '{UUID(actor.user_id)}',
                        '{actor.active_role.value}', {int(actor.auth_epoch)}, decode('{sid}','hex'));
            """)
            self.proofs[key] = proof
        return actor, self.proofs[key]

    def make_handler(self):
        module = import_module("qisha.modules.m04.definitions_postgres")
        return module.create_postgres_definitions_handler(
            sessions=self.sessions,
            assignments=self,
            scopes={
                (self.tenant_id, self.program_id, self.cohort_id, self.group_id),
                (self.tenant_id, self.program_id, self.cohort_id, self.other_group_id),
            },
            application_dsn=self.application_dsn,
            resolve_db_proof=self.issue_binding,
            clock=lambda: self.now,
            replay_ttl=timedelta(minutes=5),
        )

    def assert_write_denied(self, request_id):
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT outcome FROM audit.audit_event
            WHERE tenant_id = '{self.tenant_id}' AND reference = '{UUID(request_id)}'
              AND event_type = 'definition.write_denied';
        """), [AuditOutcome.DENIED.value])

    def test_d02_concurrent_services_share_one_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        peer = type(self)()
        self.addCleanup(peer.doCleanups)
        peer.application_dsn, peer.proofs = self.application_dsn, self.proofs
        # Same synthetic identities and database, separate sessions, servers and locks.
        SkillDefinitionHTTPContracts.setUp(peer)
        self.assertIsNot(self.sessions, peer.sessions)
        self.assertNotEqual(self.endpoint, peer.endpoint)
        barrier = Barrier(2)
        key = str(uuid4())

        def create(service):
            barrier.wait(timeout=5)
            return service.request(
                "POST", SKILLS, actor=service.trainer, body=service.draft_body, key=key,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(create, (self, peer)))
        self.assertEqual([r[0] for r in responses], [201, 201])
        self.assertEqual(responses[0][2]["id"], responses[1][2]["id"])
        self.assertCountEqual([r[1].get("idempotent-replayed") for r in responses], [None, "true"])
        resource = UUID(responses[0][2]["id"])
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM defs.skill_version WHERE tenant_id = '{self.tenant_id}';
            SELECT count(*) FROM defs.definition_replay WHERE resource_id = '{resource}';
            SELECT event_type FROM audit.audit_event WHERE resource_id = '{resource}'
              AND event_type <> 'access.decision'
            ORDER BY event_type;
        """), ["1", "1", "definition.drafted", "definition.replayed"])

    def test_audit_failure_rolls_back_approval_and_m12_event(self):
        path, _, etag = self.submit()
        skill_id = path.rsplit("/", 1)[1]
        reviewer = self.step_up(self.reviewer)
        self.db.rows(postgres.ADMIN, """
            CREATE FUNCTION f05_03_test.fail_skill_approval_audit() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.event_type = 'definition.approved' THEN
                    RAISE EXCEPTION 'Synthetic M12 approval audit failure';
                END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER fail_skill_approval_audit
            BEFORE INSERT ON audit.audit_event
            FOR EACH ROW EXECUTE FUNCTION f05_03_test.fail_skill_approval_audit();
        """)
        try:
            self.problem(503, "unavailable", self.approve(path, reviewer, etag))
            self.assertEqual(self.db.rows(postgres.ADMIN, f"""
                SELECT status, version, content_sha256 FROM defs.skill_version
                WHERE tenant_id = '{self.tenant_id}' AND id = '{skill_id}';
                SELECT count(*) FROM defs.definition_approval
                WHERE tenant_id = '{self.tenant_id}' AND artifact_id = '{skill_id}';
                SELECT count(*) FROM audit.audit_event
                WHERE tenant_id = '{self.tenant_id}' AND event_type = 'definition.approved';
            """), ["submitted|2|", "0", "0"])
        finally:
            self.db.rows(postgres.ADMIN, """
                DROP TRIGGER fail_skill_approval_audit ON audit.audit_event;
                DROP FUNCTION f05_03_test.fail_skill_approval_audit();
            """)
