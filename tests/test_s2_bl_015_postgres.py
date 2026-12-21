"""M07 command acceptance on the guarded native PostgreSQL profile."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import NAMESPACE_URL, uuid4, uuid5

import test_f05_03_postgres as pg
import test_qisha_int001_authority as auth


@unittest.skipUnless(os.getenv("QISHA_BL015_PG") == "1", "requires -Triage")
class Bl015PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        auth.AuthorityFoundationTests.setUpClass()

    def setUp(self):
        self.fixture = auth.AuthorityFoundationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.db = self.fixture.connect
        self.tenant, self.program, self.cohort = self.fixture.tenant, self.fixture.program, self.fixture.cohort
        self.response, self.pending, self.foreign, self.staff = (uuid4() for _ in range(4))
        with self.db() as sql:
            sql.execute("""
                UPDATE gov.role_assignment SET role='MEOfficer', group_id=NULL
                WHERE (tenant_id,id)=(%s,%s)
            """, (self.tenant, self.fixture.role))
            sql.execute("""
                INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,'me',tstzrange(clock_timestamp()-interval '1 minute',NULL))
            """, (self.tenant, self.staff, self.fixture.user, self.program, self.cohort))
            sql.execute("""
                INSERT INTO decision.theme_taxonomy_version VALUES (%s,'v1',true),(%s,'draft',false)
            """, (self.tenant, self.tenant))
            sql.execute("""
                INSERT INTO decision.theme_taxonomy_theme VALUES (%s,'v1','assessment'),(%s,'v1','content')
            """, (self.tenant, self.tenant))
            sql.execute("""
                INSERT INTO decision.feedback_response
                (tenant_id,id,program_id,cohort_id,redacted_text,redaction_status,response_state)
                VALUES (%s,%s,%s,%s,'redacted','redacted','responded'),
                       (%s,%s,%s,%s,NULL,'pending','responded'),
                       (%s,%s,%s,%s,'other tenant','redacted','responded')
            """, (self.tenant, self.response, self.program, self.cohort,
                  self.tenant, self.pending, self.program, self.cohort,
                  self.fixture.foreign, self.foreign, self.program, self.cohort))

    def app(self):
        conn = self.db(pg.APP)
        conn.execute("SELECT app.bind_session(%s)", (self.fixture.proofs[self.tenant],))
        return conn

    def read(self, conn, response=None, cohort=None):
        return conn.execute(
            "SELECT * FROM app.m07_read_feedback(%s,%s,%s,%s)",
            (self.fixture.session_proof, self.program, cohort or self.cohort, response),
        ).fetchall()

    def label(self, conn, *, response=None, theme="assessment", kind="theme", taxonomy="v1",
              key="label-key", version=1, csrf=None):
        return conn.execute(
            "SELECT * FROM app.m07_label_feedback(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (self.fixture.session_proof, csrf or self.fixture.csrf_proof, self.program,
             self.cohort, response or self.response, kind, theme, taxonomy, uuid5(NAMESPACE_URL, key), version),
        ).fetchone()

    def counts(self):
        with self.db() as sql:
            return sql.execute("""
                SELECT (SELECT count(*) FROM decision.triage_label WHERE tenant_id=%s),
                       (SELECT count(*) FROM audit.audit_event WHERE tenant_id=%s AND event_type='triage.labelled')
            """, (self.tenant, self.tenant)).fetchone()

    def test_rls_tenant_isolation_and_redacted_reads(self):
        with self.app() as conn:
            self.assertEqual(self.read(conn), [(self.response, self.cohort, "redacted", 1, None, None, None)])
            self.assertEqual(self.read(conn, self.pending), [])
            self.assertEqual(self.read(conn, self.foreign), [])
        with self.assertRaises(self.fixture.driver.errors.InsufficientPrivilege):
            with self.app() as conn:
                self.read(conn, cohort=uuid4())

    def test_label_append_only_and_version_bump(self):
        with self.app() as conn:
            first = self.label(conn)
            second = self.label(conn, theme=None, kind="unclear", key="second", version=2)
            self.assertNotEqual(first[0], second[0])
            self.assertEqual(first[1:4], ("theme", "assessment", "v1"))
            self.assertEqual(first[5:], ("manual", False))
            self.assertEqual(self.read(conn)[0][3:], (3, "unclear", None, "v1"))
        self.assertEqual(self.counts(), (2, 2))

    def test_taxonomy_and_pending_refused(self):
        for kwargs, state in (
            ({"taxonomy": "draft"}, "23514"),
            ({"theme": "unknown_theme"}, "23514"),
            ({"response": self.pending}, "P0002"),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(self.fixture.driver.Error) as error:
                with self.app() as conn:
                    self.label(conn, **kwargs)
            self.assertEqual(error.exception.sqlstate, state)
        self.assertEqual(self.counts(), (0, 0))

    def test_idempotency_replay_and_conflict(self):
        with self.app() as conn:
            original = self.label(conn)
        with self.app() as conn:
            self.assertEqual(self.label(conn), (*original[:-1], True))
        with self.assertRaises(self.fixture.driver.errors.UniqueViolation):
            with self.app() as conn:
                self.label(conn, theme="content")
        self.assertEqual(self.counts(), (1, 1))

    def test_concurrent_expected_version_serializes(self):
        def submit(key):
            try:
                with self.app() as conn:
                    self.label(conn, key=key)
                return "committed"
            except self.fixture.driver.errors.RaiseException as exc:
                return exc.diag.message_primary

        with ThreadPoolExecutor(max_workers=2) as threads:
            self.assertCountEqual(
                list(threads.map(submit, ("first", "second"))), ["committed", "version_conflict"],
            )
        self.assertEqual(self.counts(), (1, 1))

    def test_audit_failure_rolls_back_label_command_and_version(self):
        with self.db() as sql:
            sql.execute("""
                CREATE FUNCTION audit.fail_bl015_test() RETURNS trigger
                LANGUAGE plpgsql SET search_path=pg_catalog AS $$
                BEGIN
                    IF NEW.event_type='triage.labelled' THEN
                        RAISE EXCEPTION 'synthetic audit failure';
                    END IF;
                    RETURN NEW;
                END $$;
                CREATE TRIGGER fail_bl015_test BEFORE INSERT ON audit.audit_event
                FOR EACH ROW EXECUTE FUNCTION audit.fail_bl015_test();
            """)
        try:
            with self.assertRaises(self.fixture.driver.errors.RaiseException):
                with self.app() as conn:
                    self.label(conn)
            self.assertEqual(self.counts(), (0, 0))
        finally:
            with self.db() as sql:
                sql.execute("""
                    DROP TRIGGER fail_bl015_test ON audit.audit_event;
                    DROP FUNCTION audit.fail_bl015_test();
                """)
        with self.app() as conn:
            self.assertFalse(self.label(conn)[-1])

    def test_base_table_access_restricted(self):
        with self.app() as conn:
            rows = conn.execute("""
                SELECT relname, relrowsecurity, relforcerowsecurity,
                       has_table_privilege(current_user, pg_class.oid, 'SELECT, INSERT, UPDATE, DELETE')
                FROM pg_class JOIN pg_namespace ON pg_namespace.oid = relnamespace
                WHERE nspname='decision' AND relkind='r'
            """).fetchall()
        expected = {"theme_taxonomy_version", "theme_taxonomy_theme",
                    "feedback_response", "triage_label", "triage_command"}
        self.assertLessEqual(expected, {row[0] for row in rows})
        for relation, enabled, forced, access in rows:
            with self.subTest(relation=relation):
                self.assertTrue(enabled and forced)
                self.assertFalse(access)

    def test_revoked_assignment_and_invalid_csrf_denied(self):
        with self.assertRaises(self.fixture.driver.errors.InsufficientPrivilege):
            with self.app() as conn:
                self.label(conn, csrf="invalid")
        with self.db() as sql:
            sql.execute("""
                UPDATE core.staff_assignment SET revoked_at=clock_timestamp(), revocation_reason='test'
                WHERE (tenant_id,id)=(%s,%s)
            """, (self.tenant, self.staff))
        for operation in (self.read, self.label):
            with self.assertRaises(self.fixture.driver.errors.InsufficientPrivilege):
                with self.app() as conn:
                    operation(conn)
