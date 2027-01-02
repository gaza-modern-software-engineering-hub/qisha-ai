"""Guarded API-I-13 PostgreSQL checks through the non-owner application login."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import test_f05_03_postgres as pg


PROGRAM = "f0503000-0000-4000-8000-000000000011"
REASON = "further_independent_review_needed"
CSRF = "synthetic-quarantine-csrf"


@unittest.skipUnless(os.getenv("QISHA_BL003C_PG") == "1", "requires the guarded quarantine PostgreSQL profile")
class QuarantinePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.PostgresIsolationTests.setUpClass()
        cls.fixture = pg.PostgresIsolationTests()

    def setUp(self):
        from psycopg import connect
        from qisha.modules.m05.lifecycle import Finding
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        from test_s1_bl_025_postgres import StorageTests

        imports = StorageTests()
        imports.db = self.fixture
        imports.setUp()
        self.batch = imports.create()
        imports.upload(self.batch, b"pseudo_id\nSYN-L2-913\nSYN-L2-913\n")
        job = imports.command(self.batch, "validate", 2)
        proof = str(uuid4())
        self.fixture.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                                   f"sha256(convert_to('{proof}', 'UTF8')))")
        findings = [Finding("same-key", "1"), Finding("same-key", "2")]
        with connect(host="127.0.0.1", port=self.fixture.port, dbname=pg.DATABASE,
                     user=pg.WORKER, passfile=str(self.fixture.passfile), autocommit=True) as db:
            counts = perform(db, proof, job, lambda *_: True,
                             lambda db, batch, rows, destination: (findings, {"synthetic": True}),
                             ingest_committed, imports.audit)
        self.assertEqual(counts["quarantined_conflict"], 2)
        self.case = imports.store.quarantine_cases(imports.scope, self.batch)[0]["id"]
        self.actor, self.proof, self.session, self.staff = self.seed_actor()
        self.key = uuid4()

    def seed_actor(self):
        actor, proof, session, role, staff, approver = (uuid4() for _ in range(6))
        self.fixture.rows(pg.ADMIN, f"""
            INSERT INTO core.user_account VALUES
                ('{pg.TENANT_A}','{actor}',1,true),
                ('{pg.TENANT_A}','{approver}',1,true);
            INSERT INTO gov.role_assignment
                (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
            VALUES ('{pg.TENANT_A}','{role}','{actor}','MEOfficer','{PROGRAM}','{pg.COHORT}',
                    tstzrange(now()-interval '1 day',NULL),'{actor}','{approver}','{uuid4()}');
            INSERT INTO core.staff_assignment
                (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
            VALUES ('{pg.TENANT_A}','{staff}','{actor}','{PROGRAM}','{pg.COHORT}','me',
                    tstzrange(now()-interval '1 day',NULL));
            INSERT INTO core.session
                (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,auth_epoch,
                 idle_expires_at,absolute_expires_at,step_up_expires_at)
            VALUES ('{pg.TENANT_A}','{session}','{actor}','{role}',
                    sha256(convert_to('{proof}','UTF8')),sha256(convert_to('{CSRF}','UTF8')),1,
                    now()+interval '1 hour', now()+interval '2 hours',now()+interval '1 hour');
        """)
        return actor, proof, session, staff

    def connect(self):
        import psycopg

        return psycopg.connect(
            host="127.0.0.1", port=self.fixture.port, dbname=pg.DATABASE,
            user=pg.APP, passfile=str(self.fixture.passfile), autocommit=True, connect_timeout=5,
        )

    def escalate(self, *, version=1, note="Private synthetic note", key=None,
                 proof=None, csrf=CSRF, tenant_proof="l2-session-a", program=PROGRAM, case=None):
        with self.connect() as db, db.transaction():
            db.execute("SELECT app.bind_session(%s)", (tenant_proof,))
            return db.execute(
                "SELECT app.quarantine_escalate(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (str(proof or self.proof), csrf, program, pg.COHORT, case or self.case,
                 version, REASON, note, key),
            ).fetchone()[0]

    def test_persists_only_case_history_and_sanitized_audit(self):
        self.assertEqual(self.escalate(key=self.key), {
            "id": str(self.case), "state": "escalated", "version": 2,
        })
        self.assertEqual(self.fixture.rows(pg.ADMIN, """
            SELECT c.state, c.version, e.actor_id, e.reason_note, a.resource_type,
                   a.action, a.reason_code, a.reference = e.id::text,
                   position(e.reason_note IN to_jsonb(a)::text) = 0
            FROM "import".quarantine_case c
            JOIN "import".quarantine_escalation e ON (e.tenant_id,e.case_id) = (c.tenant_id,c.id)
            JOIN audit.audit_event a ON (a.tenant_id,a.id) = (e.tenant_id,e.audit_id)
            WHERE a.event_type = 'quarantine.escalated'
        """), [f"escalated|2|{self.actor}|Private synthetic note|R11|U|{REASON}|t|t"])
        self.assertEqual(self.fixture.rows(pg.ADMIN, """
            SELECT (SELECT count(*) FROM measurement.observation),
                   (SELECT count(*) FROM measure.result_status_event)
        """), ["0|0"])

    def test_requires_current_session_step_up_csrf_and_exact_scope(self):
        self.assertEqual(self.escalate(csrf="bad"), {"code": "csrf_rejected"})
        self.assertEqual(self.escalate(program=pg.FOREIGN_PROGRAM), {"code": "not_found"})
        self.assertEqual(self.escalate(case=uuid4()), {"code": "not_found"})
        self.assertEqual(self.escalate(tenant_proof="l2-session-b"), {"code": "unauthenticated"})
        self.fixture.rows(pg.ADMIN, f"""
            UPDATE core.staff_assignment SET revoked_at = now(), revocation_reason = 'synthetic'
            WHERE id = '{self.staff}';
        """)
        self.assertEqual(self.escalate(), {"code": "not_found"})
        _, proof, session, _ = self.seed_actor()
        self.fixture.rows(pg.ADMIN, f"""
            UPDATE core.session SET step_up_expires_at = now() - interval '1 second'
            WHERE id = '{session}';
        """)
        self.assertEqual(self.escalate(proof=proof), {"code": "forbidden"})
        self.assertEqual(self.fixture.rows(pg.ADMIN, 'SELECT state FROM "import".quarantine_case'), ["open"])

    def test_principal_replay_and_concurrent_escalation(self):
        self.assertEqual(self.escalate(version=9), {"code": "version_conflict"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.escalate(key=self.key), range(2)))
        self.assertCountEqual(results, [
            {"id": str(self.case), "state": "escalated", "version": 2},
            {"id": str(self.case), "state": "escalated", "version": 2, "replayed": True},
        ])
        self.assertEqual(self.escalate(key=self.key, note="A different note"), {"code": "idempotency_conflict"})
        _, other_proof, _, _ = self.seed_actor()
        self.assertEqual(self.escalate(key=self.key, proof=other_proof), {"code": "version_conflict"})
        self.assertEqual(self.escalate(version=2), {"code": "state_conflict"})
        self.assertEqual(self.fixture.rows(pg.ADMIN, """
            SELECT (SELECT count(*) FROM "import".quarantine_escalation),
                   (SELECT count(*) FROM audit.audit_event WHERE event_type = 'quarantine.escalated')
        """), ["1|1"])

    def test_non_owner_permissions_and_history_immutability(self):
        from psycopg.errors import InsufficientPrivilege

        with self.connect() as db, db.transaction():
            self.assertEqual(db.execute("SELECT current_user, session_user").fetchone(), (pg.APP, pg.APP))
            db.execute("SELECT app.bind_session('l2-session-a')")
            with self.assertRaises(InsufficientPrivilege), db.transaction():
                db.execute('SELECT reason_note FROM "import".quarantine_escalation')
            with self.assertRaises(InsufficientPrivilege), db.transaction():
                db.execute('UPDATE "import".quarantine_case SET version = version WHERE id = %s', (self.case,))
            self.assertEqual(db.execute("""
                SELECT has_table_privilege(current_user, '"import".quarantine_escalation', 'INSERT'),
                       has_schema_privilege(current_user, n.oid, 'USAGE'),
                       has_table_privilege(current_user, o.oid, 'SELECT'),
                       e.relrowsecurity, e.relforcerowsecurity
                FROM pg_class e
                CROSS JOIN pg_namespace n
                JOIN pg_class o ON o.relnamespace = n.oid AND o.relname = 'observation'
                WHERE e.oid = '"import".quarantine_escalation'::regclass AND n.nspname = 'measurement'
            """).fetchone(), (False, False, False, True, True))
        self.escalate()
        self.fixture.rejected(pg.ADMIN, 'DELETE FROM "import".quarantine_escalation;', "42501")

    def test_audit_failure_rolls_back_escalation_and_replay(self):
        from psycopg.errors import CheckViolation

        self.fixture.rows(pg.ADMIN, """
            ALTER TABLE audit.audit_event ADD CONSTRAINT quarantine_audit_test_failure
                CHECK (event_type <> 'quarantine.escalated') NOT VALID;
        """)
        try:
            with self.assertRaises(CheckViolation):
                self.escalate(key=self.key)
            self.assertEqual(self.fixture.rows(pg.ADMIN, """
                SELECT state, version, (SELECT count(*) FROM "import".quarantine_escalation)
                FROM "import".quarantine_case
            """), ["open|1|0"])
        finally:
            self.fixture.rows(pg.ADMIN, """
                ALTER TABLE audit.audit_event DROP CONSTRAINT quarantine_audit_test_failure;
            """)
        self.assertEqual(self.escalate(key=self.key)["state"], "escalated")
