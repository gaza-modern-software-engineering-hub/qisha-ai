"""Synthetic L2 Red contracts for the first M04 skill-definition review path.

W04-03 section 7.6 and OpenAPI D-02 through D-06, with R07 scope,
FR-008/009/101/231 and the relevant parts of AC-008/009/239/306.
The fixture creates no training or participant records.
"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib import import_module
from importlib.util import find_spec
from json import dumps, loads
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from os import getenv
from secrets import token_urlsafe
from threading import Barrier, Event, Thread
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import test_f05_03_postgres as postgres
import test_qisha_int001_authority as authority_tests

from test_f05_04_session import NOW, ORIGIN, POLICY

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.institutional_delegation import InstitutionalDelegationService
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.contracts import AuditOutcome


ADAPTER = "qisha.modules.m04.definitions_http"
SKILLS = "/api/v1/definitions/skills"
SUBMIT_REASON = {"reason": {"code": "skill_ready_for_review"}}
APPROVE_REASON = {"reason": {"code": "skill_meets_review_requirements"}}
REASON_ENTRIES = (
    ("submitted", SUBMIT_REASON["reason"]["code"]),
    ("approved", APPROVE_REASON["reason"]["code"]),
)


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
                ("trainer", Role.TRAINER), ("reviewer", Role.EXPERT_APPROVER),
                ("other-reviewer", Role.EXPERT_APPROVER), ("manager", Role.TRAINING_MANAGER),
                ("me", Role.ME_OFFICER),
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
                ("trainer", self.group_id, "trainer"), ("trainer", self.group_id, "reviewer"),
                ("reviewer", self.group_id, "reviewer"),
                ("other-reviewer", self.other_group_id, "reviewer"),
                ("manager", self.group_id, "manager"), ("me", self.group_id, "me"),
            )
        )
        self.trainer = self.sign_in("trainer")
        self.reviewer = self.sign_in("reviewer")
        route = self.make_handler()
        self._start_server(route)

    def make_handler(self):
        self.assertIsNotNone(find_spec(ADAPTER), "API-D-02 through D-06 require the M04 definitions HTTP adapter.")
        return import_module(ADAPTER).create_definitions_handler(
            sessions=self.sessions, assignments=self,
            scopes={
                (self.tenant_id, self.program_id, self.cohort_id, self.group_id),
                (self.tenant_id, self.program_id, self.cohort_id, self.other_group_id),
            },
            clock=lambda: self.now, record_audit=self.audit.append, reason_codes=REASON_ENTRIES,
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

    def assignments(self, *, tenant_id, user_id, as_of):
        return tuple(
            row for row in self.assignment_rows if (row.tenant_id, row.user_id) == (tenant_id, user_id)
        )

    @staticmethod
    def proof(issued):
        return session.RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

    def sign_in(self, name):
        return self.sign_in_with(self.sessions, name)

    def sign_in_with(self, sessions, handle):
        pre = sessions.issue_pre_session()
        result = sessions.sign_in(
            pre_session_id=pre.identifier, handle=handle, password=self.password, proof=self.proof(pre),
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            pending = result.session
            result = sessions.complete_mfa(pending.identifier, self.factor, self.proof(pending))
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def step_up(self, issued):
        return self.step_up_with(self.sessions, issued)

    def step_up_with(self, sessions, issued):
        result = sessions.reauthenticate(
            issued.identifier, self.password, self.proof(issued), factor_proof=self.factor,
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def request(self, method, path, *, actor, body=None, etag=None, key=None, csrf=None):
        headers = {
            "Cookie": f"__Host-qisha_session={actor.identifier}",
            "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin",
            "X-CSRF-Token": actor.csrf_token if csrf is None else csrf,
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
            "POST", path + "/submit", actor=self.trainer, body=SUBMIT_REASON, etag=original,
        ))
        self.assertEqual(submitted["status"], "submitted")
        current, detail = self.read(path, self.reviewer)
        self.assertNotEqual(original, current)
        self.assertEqual(headers["etag"], current)
        self.assertEqual(detail["status"], "submitted")
        return path, original, current

    def approve(self, path, actor, etag):
        return self.request("POST", path + "/approve", actor=actor, body=APPROVE_REASON, etag=etag)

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

    def expire_replay(self):
        self.now += timedelta(minutes=5)

    def test_d05_rejects_a_reason_outside_the_configured_catalogue(self):
        path, _ = self.create_draft()
        etag, _ = self.read(path, self.trainer)
        self.problem(422, "validation_failed", self.request(
            "POST", path + "/submit", actor=self.trainer, etag=etag,
            body={"reason": {"code": "synthetic_unlisted_reason"}},
        ))
        self.assertEqual(self.read(path, self.trainer)[0], etag)

    def test_d02_requires_new_key_after_receipt_expires(self):
        key = str(uuid4())
        def create(body, key):
            return self.expect(201, self.request(
                "POST", SKILLS, actor=self.trainer, body=body, key=key,
            ))[1]["id"]

        original = create(self.draft_body, key)
        self.expire_replay()
        changed = {**self.draft_body, "code": "L2-SKILL-02"}
        self.problem(409, "state_conflict", self.request(
            "POST", SKILLS, actor=self.trainer, body=self.draft_body, key=key,
        ))
        self.problem(409, "idempotency_key_reused", self.request(
            "POST", SKILLS, actor=self.trainer, body=changed, key=key,
        ))
        replacement_key = str(uuid4())
        replacement = create(changed, replacement_key)
        self.assertNotEqual(original, replacement)
        self.assertEqual(create(changed, replacement_key), replacement)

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
        authority_tests.AuthorityFoundationTests.setUpClass()
        result = postgres.PostgresIsolationTests.query(
            postgres.ADMIN, "SELECT to_regclass('defs.skill_version') IS NOT NULL;",
        )
        if result.returncode or result.stdout.strip() != "t":
            raise RuntimeError("BLOCKED: apply the S1-BL-004 skill definition migration first")

    def setUp(self):
        self.fixture = authority_tests.AuthorityFoundationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.db = postgres.PostgresIsolationTests()
        fixture = self.fixture
        self.now = datetime.now(UTC)
        self.tenant_id, self.program_id, self.cohort_id = map(str, (fixture.tenant, fixture.program, fixture.cohort))
        self.other_cohort_id = str(uuid4())
        self.scope = {"program_id": self.program_id, "cohort_id": self.cohort_id}
        self.draft_body = {**DRAFT, "scope": self.scope}
        self.password = authority_tests.SYNTHETIC_LOGIN_PROOF
        self.factor = "l2-factor"
        self.session_policy = session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP})
        self.identities = {
            name: session.Identity(self.tenant_id, str(uuid4()), role, 1)
            for name, role in (
                ("trainer", Role.TRAINER), ("reviewer", Role.EXPERT_APPROVER),
                ("other-reviewer", Role.EXPERT_APPROVER), ("manager", Role.TRAINING_MANAGER),
                ("me", Role.ME_OFFICER),
            )
        }
        self.seed_canonical_duties()
        self.services = {
            name: fixture.m01_runtime(identity)[0]() for name, identity in self.identities.items()
        }
        self.sessions = self.services["trainer"]
        self.actor_services = {}
        self.trainer = self.sign_in("trainer")
        self.reviewer = self.sign_in("reviewer")
        self.application_dsn = (
            f"host=127.0.0.1 port={fixture.port} dbname={postgres.DATABASE} "
            f"user={postgres.APP} connect_timeout=5"
        )
        self._start_server(self.make_handler())

    def seed_canonical_duties(self):
        fixture = self.fixture
        duties = (
            ("trainer", Role.TRAINER, "trainer", self.cohort_id),
            ("trainer", Role.EXPERT_APPROVER, "reviewer", self.cohort_id),
            ("reviewer", Role.EXPERT_APPROVER, "reviewer", self.cohort_id),
            ("other-reviewer", Role.EXPERT_APPROVER, "reviewer", self.other_cohort_id),
            ("manager", Role.TRAINING_MANAGER, "manager", self.cohort_id),
            ("me", Role.ME_OFFICER, "me", self.cohort_id),
        )
        self.role_assignments = {}
        with fixture.connect() as sql:
            sql.execute("""
                INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
                VALUES (%s, %s, %s, 'M04-OTHER', '[2030-01-01,2030-02-01)')
            """, (self.tenant_id, self.other_cohort_id, self.program_id))
            for identity in self.identities.values():
                sql.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)",
                            (self.tenant_id, identity.user_id))
            for name, role, duty, cohort in duties:
                actor, role_id = self.identities[name], uuid4()
                self.role_assignments[name, role] = role_id
                sql.execute("""
                    INSERT INTO gov.role_assignment (tenant_id, id, user_id, role,
                        program_id, cohort_id, validity, requested_by, approved_by, audit_ref)
                    VALUES (%s, %s, %s, %s, %s, %s,
                        tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)
                """, (self.tenant_id, role_id, actor.user_id, role.value, self.program_id, cohort,
                      fixture.requester, fixture.reviewer, uuid4()))
                sql.execute("""
                    INSERT INTO core.staff_assignment
                        (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
                    VALUES (%s, %s, %s, %s, %s, %s,
                        tstzrange(clock_timestamp() - interval '1 minute', NULL))
                """, (self.tenant_id, uuid4(), actor.user_id, self.program_id, cohort, duty))

    def sign_in(self, name):
        service = self.services[name]
        issued = self.sign_in_with(service, "l2-user")
        self.actor_services[issued.identifier] = service
        return issued

    def step_up(self, issued):
        service = self.actor_services[issued.identifier]
        stepped = self.step_up_with(service, issued)
        self.actor_services[stepped.identifier] = service
        return stepped

    @contextmanager
    def preflight(self, _proof):
        from psycopg.rows import dict_row

        with self.fixture.connect(postgres.APP) as sql:
            self.fixture.bind(sql)
            sql.row_factory = dict_row
            yield sql

    def make_handler(self, *, open_application=None):
        from qisha.composition import create_postgres_definitions_profile

        return create_postgres_definitions_profile(
            application_dsn=self.application_dsn,
            open_application=self.preflight if open_application is None else open_application,
            session_policy=self.session_policy,
            scopes={
                (self.tenant_id, self.program_id, self.cohort_id, None),
                (self.tenant_id, self.program_id, self.other_cohort_id, None),
                (self.tenant_id, self.program_id, self.cohort_id, str(self.fixture.group)),
                (self.tenant_id, self.program_id, self.cohort_id, str(self.fixture.other_group)),
            },
            clock=lambda: self.now,
            replay_ttl=timedelta(minutes=5),
        )

    def expire_replay(self):
        with self.fixture.connect() as sql:
            sql.execute("""
                UPDATE defs.definition_replay SET expires_at = clock_timestamp() - interval '1 second'
                WHERE tenant_id = %s
            """, (self.tenant_id,))

    def assert_write_denied(self, request_id):
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT outcome FROM audit.audit_event
            WHERE tenant_id = '{self.tenant_id}' AND reference = '{UUID(request_id)}'
              AND event_type = 'definition.write_denied';
        """), [AuditOutcome.DENIED.value])

    def test_d02_concurrent_services_share_one_receipt(self):
        peer = type(self)()
        self.addCleanup(peer.doCleanups)
        # Two independent route instances over one canonical browser session and database.
        peer._start_server(self.make_handler())
        self.assertNotEqual(self.endpoint, peer.endpoint)
        barrier = Barrier(2)
        key = str(uuid4())

        def create(service):
            barrier.wait(timeout=5)
            return service.request(
                "POST", SKILLS, actor=self.trainer, body=self.draft_body, key=key,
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

    def test_decision_reason_membership_is_specific_to_the_transition(self):
        submitted_code = SUBMIT_REASON["reason"]["code"]
        approved_code = APPROVE_REASON["reason"]["code"]
        with self.fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT catalogue_id, catalogue_version, status, code, label_en, label_ar,
                       decision_reference, active
                FROM defs.definition_reason_code WHERE catalogue_version = '1.0.0' ORDER BY status
            """).fetchall(), [
                ("m15.skill_definition_decision", "1.0.0", "approved", approved_code,
                 "Meets the review requirements", "يستوفي متطلبات المراجعة",
                 "PR29-PO-functional-approval", True),
                ("m15.skill_definition_decision", "1.0.0", "submitted", submitted_code,
                 "Ready for review", "جاهز للمراجعة", "PR29-PO-functional-approval", True),
            ])

        path, _ = self.create_draft()
        original, _ = self.read(path, self.trainer)

        def decide(operation, actor, etag, code):
            return self.request("POST", path + "/" + operation, actor=actor, etag=etag,
                                body={"reason": {"code": code}})

        self.problem(422, "validation_failed", decide("submit", self.trainer, original, approved_code))
        self.problem(422, "validation_failed", decide("submit", self.trainer, original, "unlisted_reason"))
        self.assertEqual(self.read(path, self.trainer)[0], original)
        headers, _ = self.expect(200, decide("submit", self.trainer, original, submitted_code))
        submitted = headers["etag"]
        reviewer = self.step_up(self.reviewer)
        self.problem(422, "validation_failed", decide("approve", reviewer, submitted, submitted_code))

        with self.fixture.connect() as sql:
            sql.execute("UPDATE defs.definition_reason_code SET active = false WHERE status = 'approved'")
        self.addCleanup(self.reactivate_approval_reason)
        self.problem(422, "validation_failed", decide("approve", reviewer, submitted, approved_code))
        self.assertEqual(self.read(path, self.trainer)[0], submitted)
        with self.fixture.connect() as sql:
            entry = sql.execute("""
                DELETE FROM defs.definition_reason_code WHERE (status, code) = ('approved', %s)
                RETURNING catalogue_id, catalogue_version, status, code, label_en, label_ar, decision_reference
            """, (approved_code,)).fetchone()
        self.assertIsNotNone(entry)
        try:
            self.problem(503, "unavailable", decide("approve", reviewer, submitted, approved_code))
            self.assertEqual(self.read(path, self.trainer)[0], submitted)
        finally:
            with self.fixture.connect() as sql:
                sql.execute("""
                    INSERT INTO defs.definition_reason_code
                        (catalogue_id, catalogue_version, status, code, label_en, label_ar, decision_reference, active)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, true)
                """, entry)
        with self.fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT event_type, reason_code FROM audit.audit_event
                WHERE tenant_id = %s AND resource_id = %s
                  AND event_type IN ('definition.submitted', 'definition.approved')
            """, (self.tenant_id, path.rsplit("/", 1)[1])).fetchall(),
                [("definition.submitted", submitted_code)])

        _, approved = self.expect(200, decide("approve", reviewer, submitted, approved_code))
        self.assertEqual(approved["status"], "approved")

    def reactivate_approval_reason(self):
        with self.fixture.connect() as sql:
            sql.execute("UPDATE defs.definition_reason_code SET active = true WHERE status = 'approved'")

    def add_group_role(self, name, role, group):
        fixture = self.fixture
        user = self.identities[name].user_id
        with fixture.connect() as sql:
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id,
                    cohort_id, group_id, validity, requested_by, approved_by, audit_ref)
                VALUES (%s, %s, %s, %s, %s, %s, %s,
                    tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)
            """, (self.tenant_id, uuid4(), user, role.value, fixture.program, fixture.cohort, group,
                  fixture.requester, fixture.reviewer, uuid4()))
            if role is Role.TRAINER:
                sql.execute("""
                    INSERT INTO core.staff_assignment
                        (tenant_id, id, user_id, program_id, cohort_id, group_id, duty, validity)
                    VALUES (%s, %s, %s, %s, %s, %s, 'trainer',
                        tstzrange(clock_timestamp() - interval '1 minute', NULL))
                """, (self.tenant_id, uuid4(), user, fixture.program, fixture.cohort, group))

    def create_group_draft(self, group, code):
        draft = self.draft_body
        self.draft_body = {**draft, "code": code, "scope": {**self.scope, "group_id": str(group)}}
        try:
            return self.create_draft()[0]
        finally:
            self.draft_body = draft

    def submit_group_draft(self, path):
        original, _ = self.read(path, self.trainer)
        headers, submitted = self.expect(200, self.request(
            "POST", path + "/submit", actor=self.trainer, body=SUBMIT_REASON, etag=original,
        ))
        self.assertEqual(submitted["status"], "submitted")
        return headers["etag"]

    def institutional_reviewer(self, purpose, *, cohort_only=False):
        fixture = self.fixture
        capability = token_urlsafe(32)
        with fixture.connect() as sql:
            sql.execute("""
                INSERT INTO int001_private.institutional_capability
                    (tenant_id, token_sha256, issuer_id, program_id, cohort_id, group_id,
                     operator_one, operator_two, evidence_sha256, validity, purpose)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                        tstzrange(clock_timestamp() - interval '2 minutes',
                                  clock_timestamp() + interval '20 minutes'), %s)
            """, (fixture.tenant, sha256(capability.encode()).digest(), fixture.requester,
                  fixture.program, fixture.cohort, None if cohort_only else fixture.group, uuid4(), uuid4(),
                  sha256(b"Synthetic two-person institutional review evidence").digest(), purpose))
        return InstitutionalDelegationService(self.sessions.open_credential, capability)

    def test_cohort_reviewer_cannot_approve_a_group_skill(self):
        fixture = self.fixture
        cohort_path, _, cohort_etag = self.submit()
        reviewer = self.step_up(self.reviewer)
        self.expect(200, self.approve(cohort_path, reviewer, cohort_etag))

        self.add_group_role("trainer", Role.TRAINER, fixture.group)
        self.trainer = self.sign_in("trainer")
        path = self.create_group_draft(fixture.group, "L2-GROUP-WITHOUT-GRANT")
        etag = self.submit_group_draft(path)
        self.problem(404, "not_found", self.approve(path, reviewer, etag))
        current, detail = self.read(path, self.trainer)
        self.assertEqual((current, detail["status"]), (etag, "submitted"))

        skill_id = path.rsplit("/", 1)[1]
        with fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT
                    (SELECT count(*) FROM defs.definition_approval
                     WHERE tenant_id = %s AND artifact_id = %s),
                    (SELECT count(*) FROM audit.audit_event
                     WHERE tenant_id = %s AND resource_id = %s AND event_type = 'definition.approved')
            """, (self.tenant_id, skill_id, self.tenant_id, skill_id)).fetchone(), (0, 0))
            self.assertEqual(sql.execute("""
                SELECT outcome, reason_code, action, reference FROM audit.audit_event
                WHERE tenant_id = %s AND resource_id = %s AND actor_id = %s
                  AND resource_type = 'R07' AND event_type = 'access.decision'
            """, (self.tenant_id, skill_id, self.identities["reviewer"].user_id)).fetchall(),
                [("denied", "scope_denied", "R", None)])

    def test_issued_group_review_is_purpose_bound_and_revocable(self):
        fixture = self.fixture
        self.add_group_role("trainer", Role.TRAINER, fixture.group)
        self.add_group_role("trainer", Role.TRAINER, fixture.other_group)
        self.trainer = self.sign_in("trainer")
        self.add_group_role("reviewer", Role.EXPERT_APPROVER, fixture.group)
        reviewer = self.sign_in("reviewer")
        path = self.create_group_draft(fixture.group, "L2-GROUP-REVIEW")
        now = datetime.now(UTC)
        scope = {
            "expert": self.identities["reviewer"].user_id, "program": fixture.program,
            "cohort": fixture.cohort, "group": fixture.group, "valid_from": now - timedelta(seconds=15),
            "valid_until": now + timedelta(minutes=4),
        }
        r02 = self.institutional_reviewer("r02_authority_review")
        self.assertIsNotNone(r02.issue(issuance_key=uuid4(), **scope))
        self.assertIsNone(r02.issue_skill_group_review(issuance_key=uuid4(), **scope))
        etag = self.submit_group_draft(path)
        self.problem(404, "not_found", self.request("GET", path, actor=reviewer))
        self.problem(404, "not_found", self.approve(path, reviewer, etag))

        r07 = self.institutional_reviewer("r07_skill_group_review")
        key = uuid4()
        grant = r07.issue_skill_group_review(issuance_key=key, **scope)
        self.assertIsNotNone(grant)
        self.assertEqual(r07.issue_skill_group_review(issuance_key=key, **scope), grant)
        self.assertIsNone(r07.issue(issuance_key=uuid4(), **scope))
        self.assertIsNone(r07.issue_skill_group_review(
            issuance_key=uuid4(), **{**scope, "group": fixture.other_group},
        ))
        read_tag, detail = self.read(path, reviewer)
        self.assertEqual((read_tag, detail["status"]), (etag, "submitted"))
        self.problem(403, "reauth_required", self.approve(path, reviewer, etag))
        reviewer = self.step_up(reviewer)
        self.problem(404, "not_found", self.request(
            "POST", path + "/reject", actor=reviewer, etag=etag, body=APPROVE_REASON,
        ))
        self.assertEqual(self.read(path, reviewer)[0], etag)
        sibling = self.create_group_draft(fixture.other_group, "L2-SIBLING-REVIEW")
        sibling_etag = self.submit_group_draft(sibling)
        self.problem(404, "not_found", self.request("GET", sibling, actor=reviewer))
        self.problem(404, "not_found", self.approve(sibling, reviewer, sibling_etag))

        approved = self.approve_before_group_withdrawal(r07, grant, path, reviewer, etag)
        self.assertEqual((approved["status"], approved["approved_by"]),
                         ("approved", self.identities["reviewer"].user_id))
        with fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT event.versions FROM audit.audit_event AS event
                JOIN defs.definition_approval AS approval
                  ON (approval.tenant_id, approval.audit_ref) = (event.tenant_id, event.id)
                WHERE (approval.tenant_id, approval.artifact_id) = (%s, %s)
            """, (self.tenant_id, approved["id"])).fetchone(), ([f"r07_group_review:{grant}"],))
        self.problem(404, "not_found", self.request("GET", path, actor=reviewer))
        grant = r07.issue_skill_group_review(issuance_key=uuid4(), **scope)
        self.assertIsNotNone(grant)
        pending = self.create_group_draft(fixture.group, "L2-WITHDRAWN-REVIEW")
        self.problem(404, "not_found", self.request("GET", pending, actor=reviewer))
        pending_etag = self.submit_group_draft(pending)
        self.withdraw_group_before_approval(r07, grant, pending, reviewer, pending_etag)
        self.assertFalse(r07.withdraw_skill_group_review(grant))
        self.assertEqual(self.read(pending, self.trainer)[0], pending_etag)
        expired_grant = r07.issue_skill_group_review(issuance_key=uuid4(), **scope)
        self.assertIsNotNone(expired_grant)
        with fixture.connect() as sql:
            sql.execute("""
                UPDATE gov.independent_delegation
                SET validity = tstzrange(lower(validity), clock_timestamp() - interval '1 second')
                WHERE (tenant_id, id) = (%s, %s)
            """, (self.tenant_id, expired_grant))
        self.problem(404, "not_found", self.request("GET", pending, actor=reviewer))
        self.problem(404, "not_found", self.approve(pending, reviewer, pending_etag))
        # Begin the replacement after the expired grant's interval.
        with fixture.connect() as sql:
            (replacement_start,) = sql.execute("SELECT clock_timestamp()").fetchone()
        self.assertIsNotNone(r07.issue_skill_group_review(
            issuance_key=uuid4(), **{**scope, "valid_from": replacement_start},
        ))
        self.assertEqual(self.read(pending, reviewer)[0], pending_etag)
        with fixture.connect() as sql:
            updated = sql.execute("""
                UPDATE core.staff_assignment
                SET revoked_at = clock_timestamp(), revocation_reason = 'synthetic_duty_withdrawn',
                    version = version + 1
                WHERE (tenant_id, user_id, program_id, cohort_id, duty) = (%s, %s, %s, %s, 'reviewer')
                  AND group_id IS NULL AND revoked_at IS NULL
            """, (self.tenant_id, self.identities["reviewer"].user_id, fixture.program, fixture.cohort))
            self.assertEqual(updated.rowcount, 1)
        self.problem(404, "not_found", self.request("GET", pending, actor=reviewer))
        self.problem(404, "not_found", self.approve(pending, reviewer, pending_etag))
        with fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT count(*) FROM audit.audit_event
                WHERE tenant_id = %s AND event_type = 'definition.approved'
            """, (self.tenant_id,)).fetchone(), (1,))

    def approve_before_group_withdrawal(self, institution, grant, path, reviewer, etag):
        ready, release = Event(), Event()
        pids = []

        @contextmanager
        def hold_approval(proof):
            with self.preflight(proof) as sql:
                yield sql
                pids.append(sql.info.backend_pid)
                ready.set()
                if not release.wait(timeout=8):
                    raise TimeoutError("Group approval commit was not released")

        peer = type(self)()
        self.addCleanup(peer.doCleanups)
        peer._start_server(self.make_handler(open_application=hold_approval))
        with ThreadPoolExecutor(max_workers=2) as pool:
            approving = pool.submit(peer.approve, path, reviewer, etag)
            try:
                self.assertTrue(ready.wait(timeout=5))
                withdrawing = pool.submit(institution.withdraw_skill_group_review, grant)
                self.fixture.await_any_fence_writer(pids[0], "qisha_int001_m01")
                self.assertFalse(withdrawing.done())
            finally:
                release.set()
            _, body = self.expect(200, approving.result(timeout=5))
            self.assertTrue(withdrawing.result(timeout=5))
        return body

    def withdraw_group_before_approval(self, institution, grant, path, reviewer, etag):
        ready, release = Event(), Event()
        pids = []

        @contextmanager
        def hold_withdrawal():
            with institution.open_credential() as sql:
                yield sql
                pids.append(sql.info.backend_pid)
                ready.set()
                if not release.wait(timeout=8):
                    raise TimeoutError("Group withdrawal commit was not released")

        held_institution = InstitutionalDelegationService(hold_withdrawal, institution.capability)
        with ThreadPoolExecutor(max_workers=2) as pool:
            withdrawing = pool.submit(held_institution.withdraw_skill_group_review, grant)
            try:
                self.assertTrue(ready.wait(timeout=5))
                approving = pool.submit(self.approve, path, reviewer, etag)
                self.fixture.await_any_fence_writer(pids[0], postgres.APP)
                self.assertFalse(approving.done())
            finally:
                release.set()
            self.assertTrue(withdrawing.result(timeout=5))
            self.problem(404, "not_found", approving.result(timeout=5))

    def test_authenticated_csrf_denial_persists_without_drafting(self):
        response = self.request("POST", SKILLS, actor=self.trainer, body=self.draft_body,
                                key=str(uuid4()), csrf="synthetic-mismatched-csrf")
        self.problem(403, "csrf_rejected", response)
        request_id = str(UUID(response[2]["request_id"]))
        with self.fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT outcome, reason_code, action, resource_id, actor_id
                FROM audit.audit_event WHERE tenant_id = %s AND resource_type = 'R07'
                  AND reference = %s AND event_type = 'definition.write_denied'
            """, (self.tenant_id, request_id)).fetchall(),
                [("denied", "csrf_rejected", "C", None, self.identities["trainer"].user_id)])
            self.assertEqual(sql.execute("""
                SELECT (SELECT count(*) FROM defs.skill_version WHERE tenant_id = %s),
                       (SELECT count(*) FROM defs.definition_replay WHERE tenant_id = %s),
                       (SELECT count(*) FROM audit.audit_event
                        WHERE tenant_id = %s AND event_type = 'definition.drafted')
            """, (self.tenant_id, self.tenant_id, self.tenant_id)).fetchone(), (0, 0, 0))

    def test_runtime_has_no_direct_writes_on_skill_tables(self):
        with self.fixture.connect() as sql:
            for name in ("skill_version", "definition_replay", "definition_approval", "definition_justification"):
                with self.subTest(table=name):
                    self.assertEqual(sql.execute("""
                        SELECT relrowsecurity, relforcerowsecurity,
                            has_table_privilege('qisha_app', oid, 'INSERT,UPDATE,DELETE,TRUNCATE'),
                            has_any_column_privilege('qisha_app', oid, 'INSERT,UPDATE')
                        FROM pg_class WHERE oid = %s::regclass
                    """, (f"defs.{name}",)).fetchone(), (True, True, False, False))
            self.assertEqual(sql.execute("""
                SELECT has_table_privilege('qisha_app', 'defs.definition_justification', 'SELECT')
            """).fetchone(), (False,))
            self.assertEqual(sql.execute("""
                SELECT has_table_privilege('qisha_app', 'defs.definition_reason_code', 'SELECT'),
                       has_table_privilege('qisha_app', 'defs.definition_reason_code',
                                           'INSERT,UPDATE,DELETE,TRUNCATE'),
                       has_any_column_privilege('qisha_app', 'defs.definition_reason_code', 'INSERT,UPDATE')
            """).fetchone(), (True, False, False))

    def test_competing_approvals_persist_one_decision_and_its_justification(self):
        path, _, etag = self.submit()
        skill_id = path.rsplit("/", 1)[1]
        reviewer = self.step_up(self.reviewer)
        peer = type(self)()
        self.addCleanup(peer.doCleanups)
        peer._start_server(self.make_handler())
        barrier = Barrier(2)
        note = "Synthetic review checked the bilingual outcome."

        def approve(service):
            barrier.wait(timeout=5)
            return service.request("POST", path + "/approve", actor=reviewer, etag=etag,
                                   body={"reason": {**APPROVE_REASON["reason"], "note": note}})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(approve, (self, peer)))
        self.assertEqual(sum(response[0] == 200 for response in responses), 1)
        rejected = next(response for response in responses if response[0] != 200)
        self.assertIn((rejected[0], rejected[2]["code"]),
                      {(409, "state_conflict"), (412, "precondition_failed")})
        for response in responses:
            self.assertNotIn(note, repr(response))
        with self.fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT event.actor_id, event.after_reference, evidence.note, evidence.skill_version
                FROM audit.audit_event AS event
                JOIN defs.definition_justification AS evidence
                  ON (evidence.tenant_id, evidence.id) = (event.tenant_id, event.justification_ref)
                WHERE event.tenant_id = %s AND event.resource_id = %s
                  AND event.event_type = 'definition.approved'
            """, (self.tenant_id, skill_id)).fetchall(), [
                (self.identities["reviewer"].user_id, f"{skill_id}:3", note, 3),
            ])
            self.assertEqual(sql.execute("""
                SELECT count(*) FROM defs.definition_approval WHERE tenant_id = %s AND artifact_id = %s
            """, (self.tenant_id, skill_id)).fetchone(), (1,))

    def revoke_reviewer(self, sql):
        sql.execute("""
            UPDATE gov.role_assignment SET revoked_at = clock_timestamp()
            WHERE tenant_id = %s AND id = %s
        """, (self.tenant_id, self.role_assignments["reviewer", Role.EXPERT_APPROVER]))

    def test_role_revocation_fences_pending_approval(self):
        path, _, etag = self.submit()
        reviewer = self.step_up(self.reviewer)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.fixture.connect() as sql:
                self.revoke_reviewer(sql)
                pending = pool.submit(self.approve, path, reviewer, etag)
                self.fixture.await_any_fence_writer(sql.info.backend_pid, postgres.APP)
                self.assertFalse(pending.done())
            self.problem(401, "unauthenticated", pending.result(timeout=5))
        self.assertEqual(self.read(path, self.trainer)[1]["status"], "submitted")
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM defs.definition_approval WHERE tenant_id = '{self.tenant_id}';
            SELECT count(*) FROM audit.audit_event WHERE tenant_id = '{self.tenant_id}'
              AND event_type = 'definition.approved';
        """), ["0", "0"])

    def test_approval_fences_later_role_revocation_until_success_commits(self):
        path, _, etag = self.submit()
        reviewer = self.step_up(self.reviewer)
        before_commit, release = Event(), Event()
        approval_pid = []

        @contextmanager
        def held_approval(proof):
            with self.preflight(proof) as sql:
                yield sql
                approval_pid.append(sql.info.backend_pid)
                before_commit.set()
                if not release.wait(timeout=8):
                    raise TimeoutError("Synthetic approval commit barrier was not released")

        def revoke():
            with self.fixture.connect() as sql:
                self.revoke_reviewer(sql)

        peer = type(self)()
        self.addCleanup(peer.doCleanups)
        peer._start_server(self.make_handler(open_application=held_approval))
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending_approval = pool.submit(peer.approve, path, reviewer, etag)
            try:
                self.assertTrue(before_commit.wait(timeout=5))
                pending_revocation = pool.submit(revoke)
                self.fixture.await_any_fence_writer(approval_pid[0], postgres.ADMIN)
                self.assertFalse(pending_revocation.done())
            finally:
                release.set()
            _, approved = self.expect(200, pending_approval.result(timeout=5))
            pending_revocation.result(timeout=5)

        self.assertEqual(approved["status"], "approved")
        self.problem(401, "unauthenticated", self.approve(path, reviewer, etag))
        self.assertEqual(self.read(path, self.trainer)[1]["status"], "approved")
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM defs.definition_approval WHERE tenant_id = '{self.tenant_id}';
            SELECT count(*) FROM audit.audit_event WHERE tenant_id = '{self.tenant_id}'
              AND event_type = 'definition.approved';
        """), ["1", "1"])

    def test_logout_and_account_disable_prevent_canonical_approval(self):
        path, _, etag = self.submit()
        reviewer = self.step_up(self.reviewer)
        review_service = self.services["reviewer"]
        with self.subTest(authority="logged_out"):
            self.assertEqual(review_service.logout(reviewer.identifier, self.proof(reviewer)), "revoked")
            self.problem(401, "unauthenticated", self.approve(path, reviewer, etag))

        reviewer = self.step_up(self.sign_in("reviewer"))
        with self.subTest(authority="disabled_account"):
            self.assertTrue(review_service.invalidate_account(
                tenant_id=self.tenant_id, user_id=self.identities["reviewer"].user_id,
                expected_epoch=1, remains_active=False, decision_reference=str(uuid4()),
            ))
            self.problem(401, "unauthenticated", self.approve(path, reviewer, etag))
        self.assertEqual(self.read(path, self.trainer)[1]["status"], "submitted")
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM defs.definition_approval WHERE tenant_id = '{self.tenant_id}';
            SELECT count(*) FROM audit.audit_event WHERE tenant_id = '{self.tenant_id}'
              AND event_type = 'definition.approved';
        """), ["0", "0"])

    def test_committed_create_replays_after_lost_acknowledgement(self):
        from psycopg import OperationalError

        @contextmanager
        def lost_acknowledgement(proof):
            with self.preflight(proof) as sql:
                yield sql
            raise OperationalError("Synthetic lost commit acknowledgement")

        peer = type(self)()
        self.addCleanup(peer.doCleanups)
        peer._start_server(self.make_handler(open_application=lost_acknowledgement))
        key = str(uuid4())
        self.problem(503, "unavailable", peer.request(
            "POST", SKILLS, actor=self.trainer, body=self.draft_body, key=key,
        ))
        headers, skill = self.expect(201, self.request(
            "POST", SKILLS, actor=self.trainer, body=self.draft_body, key=key,
        ))
        self.assertEqual(headers.get("idempotent-replayed"), "true")
        resource = UUID(skill["id"])
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM defs.skill_version WHERE tenant_id = '{self.tenant_id}';
            SELECT count(*) FROM defs.definition_replay WHERE resource_id = '{resource}';
            SELECT event_type FROM audit.audit_event WHERE resource_id = '{resource}'
              AND event_type <> 'access.decision' ORDER BY event_type;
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
            self.problem(503, "unavailable", self.request(
                "POST", path + "/approve", actor=reviewer, etag=etag,
                body={"reason": {**APPROVE_REASON["reason"], "note": "Synthetic audit rollback note."}},
            ))
            self.assertEqual(self.db.rows(postgres.ADMIN, f"""
                SELECT status, version, content_sha256 FROM defs.skill_version
                WHERE tenant_id = '{self.tenant_id}' AND id = '{skill_id}';
                SELECT count(*) FROM defs.definition_approval
                WHERE tenant_id = '{self.tenant_id}' AND artifact_id = '{skill_id}';
                SELECT count(*) FROM audit.audit_event
                WHERE tenant_id = '{self.tenant_id}' AND event_type = 'definition.approved';
                SELECT count(*) FROM defs.definition_justification
                WHERE tenant_id = '{self.tenant_id}' AND skill_id = '{skill_id}';
            """), ["submitted|2|", "0", "0", "0"])
        finally:
            self.db.rows(postgres.ADMIN, """
                DROP TRIGGER fail_skill_approval_audit ON audit.audit_event;
                DROP FUNCTION f05_03_test.fail_skill_approval_audit();
            """)
