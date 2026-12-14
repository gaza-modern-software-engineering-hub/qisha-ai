"""S1-BL-001 P-02/P-07 integration using F05-03 and batch-one L2 fixtures.

The scenarios use real M01 sessions and the disposable F05-03 runtime login.
The F05-03 admin connection seeds and observes committed rows only. The optional
read scenario uses synthetic grants until the S1-BL-023 authority is available.
"""

import unittest
from dataclasses import dataclass
from importlib import import_module
from json import loads
from os import getenv
from secrets import token_bytes
from uuid import UUID, uuid4

import test_f05_03_postgres as postgres
from test_f05_04_session import NOW, ORIGIN, POLICY, SYNTHETIC_PASSWORD
from test_s1_bl_001_program_create import COHORT_BODY, PROGRAM_BODY, PROGRAMS, fixture_id

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.program_create_access import LocalProgramCreateAccess


TENANT_A = postgres.TENANT_A
TENANT_B = postgres.TENANT_B
PERIOD_ONLY_COHORT = {
    field: COHORT_BODY[field] for field in ("cohort_code", "period_start", "period_end")
}
WRITE_ADAPTER = "qisha.modules.m03.program_create_postgres"
READ_ADAPTER = "qisha.modules.m03.program_read_postgres"


@dataclass(frozen=True)
class ReadScope:
    program_ids: frozenset[str]
    cohort_ids: frozenset[str]


@unittest.skipUnless(getenv("QISHA_BL001_POSTGRES") == "1",
                     "requires the disposable S1-BL-001 PostgreSQL runner")
class PostgresProgramCreateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse F05-03 cluster identity checks before any fixture reset.
        postgres.PostgresIsolationTests.setUpClass()
        db = postgres.PostgresIsolationTests()
        if db.rows(postgres.APP, "SELECT current_user;") != [postgres.APP]:
            raise RuntimeError("BLOCKED: the disposable PostgreSQL runtime login is unavailable")

    def setUp(self):
        self.db = postgres.PostgresIsolationTests()
        self.db.seed()
        identities = {
            name: session.Identity(tenant, fixture_id(name), role, 1)
            for name, tenant, role in (
                ("postgres-manager-a", TENANT_A, Role.TRAINING_MANAGER),
                ("postgres-manager-b", TENANT_B, Role.TRAINING_MANAGER),
                ("postgres-admin-a", TENANT_A, Role.ORG_ADMIN),
            )
        }
        by_identity = {(actor.tenant_id, actor.user_id): actor for actor in identities.values()}
        self.events = []
        factor = "L2-postgres-fixture-factor"
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP}),
            clock=lambda: NOW,
            current_identity=lambda tenant, user: by_identity.get((tenant, user)),
            authenticate=lambda name, password: (
                identities.get(name) if password == SYNTHETIC_PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: False,
            verify_factor=lambda identity, option, proof: proof == factor,
            record_event=self.events.append,
        )
        self.actors = {}
        for name in identities:
            pre = self.sessions.issue_pre_session()
            result = self.sessions.sign_in(
                pre_session_id=pre.identifier,
                handle=name,
                password=SYNTHETIC_PASSWORD,
                proof=session.RequestProof(pre.csrf_token, ORIGIN, None, "same-origin"),
            )
            self.assertIs(result.status, session.SessionStatus.MFA_PENDING)
            pending = result.session
            result = self.sessions.complete_mfa(
                pending.identifier, factor,
                session.RequestProof(pending.csrf_token, ORIGIN, None, "same-origin"),
            )
            self.assertIs(result.status, session.SessionStatus.ACTIVE)
            self.actors[name] = result.session
        self.manager_a = self.actors["postgres-manager-a"]
        self.manager_b = self.actors["postgres-manager-b"]
        self.admin_a = self.actors["postgres-admin-a"]
        self.application_dsn = (
            f"host=127.0.0.1 port={self.db.port} dbname={postgres.DATABASE} "
            f"user={postgres.APP} connect_timeout=5"
        )
        self.replay_secret = token_bytes(32)
        self.proofs = {TENANT_A: "l2-session-a", TENANT_B: "l2-session-b"}

    def resolve_db_proof(self, identity):
        return self.proofs.get(identity.tenant_id)

    def adapter(self, name, missing):
        try:
            return import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:
                raise
            self.fail(missing)

    def writer(self):
        adapter = self.adapter(
            WRITE_ADAPTER, "Red: the M03 PostgreSQL P-02/P-07 creation adapter is missing."
        )
        return adapter.create_postgres_program_create_handler(
            access=LocalProgramCreateAccess(self.sessions, self.events.append),
            application_dsn=self.application_dsn,
            resolve_db_proof=self.resolve_db_proof,
            clock=lambda: NOW,
            record_audit=self.events.append,
            replay_secret=self.replay_secret,
        )

    def snapshot(self):
        # A separate connection sees only committed state and includes both tenants.
        (result,) = self.db.rows(postgres.ADMIN, """
            SELECT jsonb_build_object(
                'program', (SELECT jsonb_agg(to_jsonb(p) ORDER BY tenant_id, id) FROM core.program p),
                'cohort', (SELECT jsonb_agg(to_jsonb(c) ORDER BY tenant_id, id) FROM core.cohort c)
            );
        """)
        return loads(result)

    def post(self, handler, actor, path, body, *, key=None, csrf=None):
        headers = {
            "Accept-Language": "en",
            "Content-Type": "application/json",
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            "Idempotency-Key": key if key is not None else str(uuid4()),
            "Cookie": f"__Host-qisha_session={actor.identifier}",
            "X-CSRF-Token": actor.csrf_token if csrf is None else csrf,
        }
        return handler("POST", path, headers, dict(body))

    def created(self, response, expected):
        status, _, body = response
        self.assertEqual(status, 201, body)
        for field, value in expected.items():
            self.assertEqual(body[field], value, field)
        self.assertEqual(body["id"], str(UUID(body["id"])))
        return body["id"]

    def assert_problem(self, response, expected_status, code):
        status, _, body = response
        self.assertEqual(status, expected_status, body)
        self.assertEqual(body["status"], expected_status)
        self.assertEqual(body["code"], code)

    def assert_only_insert(self, before, after, table, fields):
        other = "cohort" if table == "program" else "program"
        self.assertEqual(after[other], before[other])
        added = [row for row in after[table] if row not in before[table]]
        self.assertEqual(len(added), 1)
        self.assertCountEqual(after[table], before[table] + added)
        for field, value in fields.items():
            self.assertEqual(added[0][field], value, field)

    def create_program(self, handler, *, key=None):
        return self.created(
            self.post(handler, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key), PROGRAM_BODY
        )

    def create_cohort(self, handler, program_id, *, key=None):
        path = f"{PROGRAMS}/{program_id}/cohorts"
        return self.created(
            self.post(handler, self.manager_a, path, PERIOD_ONLY_COHORT, key=key),
            {**PERIOD_ONLY_COHORT, "program_id": program_id},
        )

    def test_p02_commits_one_bilingual_program_in_the_session_tenant(self):
        before = self.snapshot()
        body = {**PROGRAM_BODY, "program_version": "L2-v1.0"}
        program_id = self.created(self.post(self.writer(), self.manager_a, PROGRAMS, body), body)
        self.assert_only_insert(before, self.snapshot(), "program", {
            "tenant_id": TENANT_A, "id": program_id,
            "program_code": PROGRAM_BODY["program_code"],
            "program_version": body["program_version"],
            "purpose": PROGRAM_BODY["purpose"], "type": PROGRAM_BODY["type"],
            "title_ar": PROGRAM_BODY["title_ar"], "title_en": PROGRAM_BODY["title_en"],
        })

    def test_p07_commits_one_cohort_under_the_new_program(self):
        handler = self.writer()
        program_id = self.create_program(handler)
        before = self.snapshot()
        values = ", ".join(f"('{TENANT_A}', '{program_id}', '{version}')"
                           for version in COHORT_BODY["declared_versions"])
        self.db.rows(postgres.ADMIN, f"""
            INSERT INTO core.program_declared_version (tenant_id, program_id, version_id)
            VALUES {values};
        """)
        cohort_id = self.created(
            self.post(handler, self.manager_a, f"{PROGRAMS}/{program_id}/cohorts", COHORT_BODY),
            {**COHORT_BODY, "program_id": program_id},
        )
        self.assert_only_insert(before, self.snapshot(), "cohort", {
            "tenant_id": TENANT_A, "id": cohort_id, "program_id": program_id,
            "cohort_code": PERIOD_ONLY_COHORT["cohort_code"],
            "declared_versions": COHORT_BODY["declared_versions"],
            "period": f"[{PERIOD_ONLY_COHORT['period_start']},{PERIOD_ONLY_COHORT['period_end']})",
        })

    def assert_one_publication(self, operation, resource_id):
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM core.program_create_replay
            WHERE tenant_id = '{TENANT_A}' AND operation = '{operation}' AND resource_id = '{resource_id}';
            SELECT count(*) FROM core.program_create_event
            WHERE tenant_id = '{TENANT_A}' AND operation = '{operation}' AND resource_id = '{resource_id}';
        """), ["1", "1"])

    def test_p02_replay_through_a_new_handler_preserves_the_committed_rows(self):
        key = str(uuid4())
        program_id = self.create_program(self.writer(), key=key)
        before = self.snapshot()
        self.assertTrue(any(row["id"] == program_id for row in before["program"]))
        replay = self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key)
        self.assertEqual(self.created(replay, PROGRAM_BODY), program_id)
        self.assertEqual(replay[1]["Idempotent-Replayed"], "true")
        self.assert_problem(
            self.post(self.writer(), self.manager_a, PROGRAMS,
                      {**PROGRAM_BODY, "title_en": "Different synthetic title"}, key=key),
            409, "idempotency_key_reused",
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_one_publication("P-02", program_id)

    def test_p07_replay_through_a_new_handler_preserves_the_committed_rows(self):
        handler = self.writer()
        program_id = self.create_program(handler)
        key = str(uuid4())
        cohort_id = self.create_cohort(handler, program_id, key=key)
        before = self.snapshot()
        self.assertTrue(any(row["id"] == cohort_id for row in before["cohort"]))
        path = f"{PROGRAMS}/{program_id}/cohorts"
        replay = self.post(self.writer(), self.manager_a, path, PERIOD_ONLY_COHORT, key=key)
        self.assertEqual(self.created(replay, PERIOD_ONLY_COHORT), cohort_id)
        self.assertEqual(replay[1]["Idempotent-Replayed"], "true")
        self.assert_problem(
            self.post(self.writer(), self.manager_a, path, PERIOD_ONLY_COHORT,
                      key=key, csrf="L2-invalid-proof"),
            403, "csrf_rejected",
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_one_publication("P-07", cohort_id)

    def test_p02_rejects_invalid_or_forbidden_requests_without_writing(self):
        handler = self.writer()
        before = self.snapshot()
        invalid = {field: value for field, value in PROGRAM_BODY.items() if field != "title_en"}
        key = str(uuid4())
        self.assert_problem(
            self.post(handler, self.manager_a, PROGRAMS, invalid, key=key), 422, "validation_failed"
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_problem(
            self.post(handler, self.admin_a, PROGRAMS, PROGRAM_BODY), 403, "forbidden"
        )
        self.assertEqual(self.snapshot(), before)
        self.proofs[TENANT_A] = self.proofs[TENANT_B]
        try:
            self.assert_problem(
                self.post(handler, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key), 403, "forbidden"
            )
            self.assertEqual(self.snapshot(), before)
        finally:
            self.proofs[TENANT_A] = "l2-session-a"
        self.create_program(self.writer(), key=key)

    def test_p07_rejects_invalid_or_foreign_parent_requests_without_writing(self):
        handler = self.writer()
        program_id = self.create_program(handler)
        before = self.snapshot()
        path = f"{PROGRAMS}/{program_id}/cohorts"
        key = str(uuid4())
        invalid = {**PERIOD_ONLY_COHORT, "period_end": PERIOD_ONLY_COHORT["period_start"]}
        self.assert_problem(
            self.post(handler, self.manager_a, path, invalid, key=key), 422, "validation_failed"
        )
        self.assertEqual(self.snapshot(), before)
        foreign = f"{PROGRAMS}/{postgres.FOREIGN_PROGRAM}/cohorts"
        self.assert_problem(
            self.post(handler, self.manager_a, foreign, PERIOD_ONLY_COHORT), 404, "not_found"
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_problem(
            self.post(handler, self.manager_a, path, COHORT_BODY, key=key), 422, "validation_failed"
        )
        self.assertEqual(self.snapshot(), before)
        self.db.rows(postgres.ADMIN, """
            CREATE FUNCTION f05_03_test.fail_cohort_publication() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Synthetic audit failure'; END; $$;
            CREATE CONSTRAINT TRIGGER fail_cohort_publication AFTER INSERT ON core.program_create_event
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.operation = 'P-07')
            EXECUTE FUNCTION f05_03_test.fail_cohort_publication();
        """)
        try:
            self.assert_problem(
                self.post(handler, self.manager_a, path, PERIOD_ONLY_COHORT, key=key), 503, "unavailable"
            )
            self.assertEqual(self.snapshot(), before)
        finally:
            self.db.rows(postgres.ADMIN, """
                DROP TRIGGER fail_cohort_publication ON core.program_create_event;
                DROP FUNCTION f05_03_test.fail_cohort_publication();
            """)
        self.create_cohort(self.writer(), program_id, key=key)

    @unittest.skipUnless(getenv("QISHA_BL001_LINK_READS") == "1",
                         "requires the S1-BL-024 PostgreSQL reader and projection migration")
    def test_own_list_and_detail_show_the_committed_program_and_cohort(self):
        read_adapter = self.adapter(READ_ADAPTER, "Red: link the S1-BL-024 PostgreSQL read adapter.")
        writer = self.writer()
        program_id = self.create_program(writer)
        cohort_id = self.create_cohort(writer, program_id)
        scopes = {
            TENANT_A: ReadScope(frozenset({program_id}), frozenset({cohort_id})),
            TENANT_B: ReadScope(frozenset({postgres.FOREIGN_PROGRAM}), frozenset()),
        }
        reader = read_adapter.create_postgres_program_read_handler(
            sessions=self.sessions, application_dsn=self.application_dsn,
            resolve_scope=lambda identity: scopes.get(identity.tenant_id),
            resolve_db_proof=self.resolve_db_proof,
        )

        def get(actor, path, expected_status):
            status, _, body = reader("GET", path, {
                "Accept-Language": "en",
                "Cookie": f"__Host-qisha_session={actor.identifier}",
            })
            self.assertEqual(status, expected_status, body)
            if expected_status == 404:
                self.assertEqual(body["code"], "not_found")
            return body

        programs_a = get(self.manager_a, PROGRAMS, 200)
        programs_b = get(self.manager_b, PROGRAMS, 200)
        self.assertEqual([row["id"] for row in programs_a["data"]], [program_id])
        self.assertEqual([row["id"] for row in programs_b["data"]], [postgres.FOREIGN_PROGRAM])
        detail = get(self.manager_a, f"{PROGRAMS}/{program_id}", 200)
        self.assertEqual(detail["id"], program_id)
        self.assertEqual(detail["title_ar"], PROGRAM_BODY["title_ar"])
        self.assertEqual(detail["title_en"], PROGRAM_BODY["title_en"])
        cohort_list = f"{PROGRAMS}/{program_id}/cohorts"
        cohorts_a = get(self.manager_a, cohort_list, 200)
        self.assertEqual([row["id"] for row in cohorts_a["data"]], [cohort_id])
        cohort_detail = f"/api/v1/cohorts/{cohort_id}"
        detail = get(self.manager_a, cohort_detail, 200)
        self.assertEqual(detail["id"], cohort_id)
        self.assertEqual(detail["program_id"], program_id)
        self.assertEqual(detail["period_start"], PERIOD_ONLY_COHORT["period_start"])
        self.assertEqual(detail["period_end"], PERIOD_ONLY_COHORT["period_end"])
        for path in (f"{PROGRAMS}/{program_id}", cohort_list, cohort_detail):
            with self.subTest(path=path):
                get(self.manager_b, path, 404)
