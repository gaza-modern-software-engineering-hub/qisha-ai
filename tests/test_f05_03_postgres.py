"""PostgreSQL integration tests using newly authored L2 SYNTHETIC values."""

import os
import re
import subprocess
import unittest
from pathlib import Path


DATABASE = "qisha_f05_03_test"
CLUSTER = "qisha_f05_03_disposable"
TENANT_A = "f0503000-0000-4000-8000-00000000000a"
TENANT_B = "f0503000-0000-4000-8000-00000000000b"
COHORT = "f0503000-0000-4000-8000-000000000010"
FOREIGN_PROGRAM = "f0503000-0000-4000-8000-000000000020"
JOB = "f0503000-0000-4000-8000-000000000030"
ADMIN = "postgres"
APP = "qisha_app"
WORKER = "qisha_worker"


@unittest.skipUnless(os.getenv("QISHA_F05_03_TEST") == "1", "requires local F05-03 PostgreSQL")
class PostgresIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        psql = os.environ.get("QISHA_F05_03_PSQL", "")
        if not psql or not Path(psql).is_file():
            raise RuntimeError("BLOCKED: set QISHA_F05_03_PSQL to the full psql.exe path")
        cls.psql = psql
        cls.port = os.getenv("QISHA_F05_03_PORT", "")
        if not re.fullmatch(r"[1-9][0-9]{0,4}", cls.port) or not 1 <= int(cls.port) <= 65535 or cls.port == "5432":
            raise RuntimeError("BLOCKED: set QISHA_F05_03_PORT to the dedicated nondefault port")
        system_id = os.getenv("QISHA_F05_03_SYSTEM_ID", "")
        if not re.fullmatch(r"[1-9][0-9]{0,19}", system_id):
            raise RuntimeError("BLOCKED: set QISHA_F05_03_SYSTEM_ID from the fresh cluster's pg_controldata")
        passfile = Path(os.getenv("PGPASSFILE", ""))
        if not passfile.is_absolute() or not passfile.is_file():
            raise RuntimeError("BLOCKED: set PGPASSFILE to the private run-specific password file")
        cls.passfile = passfile.resolve()
        if cls.passfile.is_relative_to(Path(__file__).resolve().parents[1]):
            raise RuntimeError("BLOCKED: keep the disposable password file outside the checkout")
        ready = cls.query(ADMIN, """
            SELECT current_database(), inet_server_addr(), current_setting('cluster_name'), system_identifier
            FROM pg_control_system();
        """)
        if ready.returncode or ready.stdout.splitlines() != [f"{DATABASE}|127.0.0.1|{CLUSTER}|{system_id}"]:
            raise RuntimeError("BLOCKED: cannot verify the dedicated loopback test cluster identity")
        # BL-001 and roster fixtures also call this shared cluster check directly.
        if os.getenv("QISHA_F05_03_TEST") == "1":
            cls.profile = os.getenv("QISHA_F05_03_PROFILE")
            cls.verify_profile()

    @classmethod
    def verify_profile(cls):
        profiles = {
            "original": "f|f|f|0|t",
            "post-006": "t|f|t|3|t",
            "roster-007": "t|t|t|3|t",
        }
        if cls.profile not in profiles:
            raise RuntimeError("BLOCKED: set QISHA_F05_03_PROFILE to original, post-006 or roster-007")
        markers = cls.query(ADMIN, """
            SELECT to_regclass('core.program_create_replay') IS NOT NULL,
                   to_regclass('core.roster_version') IS NOT NULL,
                   to_regprocedure('app.lock_program_create_grant()') IS NOT NULL,
                   (SELECT count(*) FROM pg_attribute
                    WHERE attrelid = to_regclass('core.program') AND NOT attisdropped
                      AND attname IN ('title_ar', 'title_en', 'status')),
                   EXISTS (SELECT FROM pg_trigger WHERE tgrelid = to_regclass('core.job')
                           AND tgname = 'worker_completion_requires_live_lease'
                           AND tgenabled IN ('O', 'A') AND tgdeferrable AND tginitdeferred);
        """)
        if markers.returncode or markers.stdout.splitlines() != [profiles[cls.profile]]:
            raise RuntimeError("BLOCKED: F05-03 migration markers do not match the selected profile")
        # Inspect effective privileges as the real login, including column grants.
        privileges = cls.query(APP, """
            SELECT current_user = session_user AND current_user = 'qisha_app',
                   relrowsecurity AND relforcerowsecurity
                       AND relowner = 'qisha_f05_03_owner'::regrole,
                   NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication OR rolinherit),
                   NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = actor.oid),
                   NOT has_table_privilege(relation.oid, 'UPDATE,INSERT,DELETE,TRUNCATE'),
                   has_table_privilege(relation.oid, 'SELECT'),
                   coalesce(string_agg(attname::text, ',' ORDER BY attname::text COLLATE "C")
                       FILTER (WHERE has_column_privilege(relation.oid, attnum, 'UPDATE')), '-'),
                   coalesce(string_agg(attname::text, ',' ORDER BY attname::text COLLATE "C")
                       FILTER (WHERE has_column_privilege(relation.oid, attnum, 'INSERT')), '-')
            FROM pg_class AS relation
            JOIN pg_attribute ON attrelid = relation.oid AND attnum > 0 AND NOT attisdropped
            JOIN pg_roles AS actor ON rolname = current_user
            WHERE relation.oid = 'core.cohort'::regclass
            GROUP BY relation.oid, actor.oid, rolname, rolsuper, rolbypassrls, rolcreaterole, rolinherit,
                     rolcreatedb, rolreplication;
        """)
        columns = ("cohort_code,program_id,tenant_id|-" if cls.profile == "original"
                   else "-|cohort_code,declared_versions,id,period,program_id,tenant_id")
        if privileges.returncode or privileges.stdout.splitlines() != ["t|t|t|t|t|t|" + columns]:
            raise RuntimeError("BLOCKED: effective qisha_app cohort ACL does not match the F05-03 profile")


    @classmethod
    def query(cls, role, sql):
        # Use only the run-specific password file and explicit endpoint parameters.
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
        env.update(PGCONNECT_TIMEOUT="5", PGCLIENTENCODING="UTF8", PGPASSFILE=str(cls.passfile))
        return subprocess.run(
            [cls.psql, "-X", "-w", "-qAt", "-h", "127.0.0.1", "-p", cls.port,
             "-U", role, "-d", DATABASE, "-v", "ON_ERROR_STOP=1",
             "-v", "VERBOSITY=verbose", "-f", "-"],
            input=sql, capture_output=True, text=True, encoding="utf-8", env=env,
            timeout=40, check=False,
        )

    def rows(self, role, sql):
        result = self.query(role, sql)
        self.assertEqual(result.returncode, 0, f"{role}: {result.stderr}")
        return result.stdout.splitlines()

    def rejected(self, role, sql, sqlstate, *, constraint=None):
        result = self.query(role, sql)
        self.assertEqual(result.returncode, 3, f"{role}: expected SQLSTATE {sqlstate}")
        actual = re.findall(r"\b(?:ERROR|FATAL):\s+([0-9A-Z]{5}):", result.stderr)
        self.assertEqual(actual, [sqlstate], result.stderr)
        if constraint is not None:
            self.assertRegex(result.stderr, rf"(?m)^CONSTRAINT NAME:\s+{re.escape(constraint)}$")
        return result.stdout.splitlines()

    def require_schema(self):
        self.assertEqual(
            self.rows(ADMIN, """
                SELECT to_regclass('core.program') IS NOT NULL,
                       to_regclass('core.cohort') IS NOT NULL,
                       to_regclass('core.job') IS NOT NULL,
                       to_regprocedure('app.current_tenant()') IS NOT NULL;
            """),
            ["t|t|t|t"],
            "F05-03 RED: tenant/job schema and protected context resolver are required",
        )

    def seed(self):
        self.require_schema()
        self.rows(ADMIN, "SELECT f05_03_test.reset_fixture();")

    @staticmethod
    def bind(tenant):
        # The opaque proof is issued by the synthetic auth fixture on reset.
        return f"DO $$ BEGIN PERFORM app.bind_session('l2-session-{tenant[-1]}'); END; $$;"

    def test_force_rls_and_unprivileged_runtime_roles(self):
        self.require_schema()
        for relation, role in (("core.program", APP), ("core.cohort", APP), ("core.job", WORKER)):
            with self.subTest(relation=relation, role=role):
                self.assertEqual(self.rows(role, f"""
                    SELECT current_user = session_user,
                           relation.relrowsecurity, relation.relforcerowsecurity,
                           NOT actor.rolsuper, NOT actor.rolbypassrls,
                           NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER')
                    FROM pg_class AS relation
                    JOIN pg_roles AS actor ON actor.rolname = current_user
                    WHERE relation.oid = '{relation}'::regclass;
                """), ["t|t|t|t|t|t"])

    def test_reads_and_updates_only_own_row_with_overlapping_ids(self):
        if self.profile != "original":
            self.check_post006_isolation()
            return
        self.seed()
        for tenant, code in ((TENANT_A, "L2-A"), (TENANT_B, "L2-B")):
            with self.subTest(tenant=tenant):
                self.assertEqual(self.rows(APP, f"""
                    BEGIN;
                    {self.bind(tenant)}
                    SELECT tenant_id, cohort_code FROM core.cohort WHERE id = '{COHORT}';
                    UPDATE core.cohort SET cohort_code = '{code}-updated'
                    WHERE id = '{COHORT}' RETURNING tenant_id, cohort_code;
                    COMMIT;
                """), [f"{tenant}|{code}", f"{tenant}|{code}-updated"])
        self.assertEqual(self.rows(ADMIN, f"""
            SELECT tenant_id, cohort_code FROM core.cohort
            WHERE id = '{COHORT}' ORDER BY tenant_id;
        """), [f"{TENANT_A}|L2-A-updated", f"{TENANT_B}|L2-B-updated"])

    def test_rejects_writes_with_foreign_tenant_or_program(self):
        if self.profile != "original":
            self.check_post006_parentage()
            return
        self.seed()
        self.rejected(APP, f"""
            BEGIN;
            {self.bind(TENANT_A)}
            UPDATE core.cohort SET tenant_id = '{TENANT_B}' WHERE id = '{COHORT}';
            COMMIT;
        """, "42501")
        self.rejected(APP, f"""
            BEGIN;
            {self.bind(TENANT_A)}
            UPDATE core.cohort SET program_id = '{FOREIGN_PROGRAM}' WHERE id = '{COHORT}';
            COMMIT;
        """, "23503")
        self.assertEqual(self.rows(ADMIN, f"""
            SELECT tenant_id, cohort_code FROM core.cohort
            WHERE id = '{COHORT}' ORDER BY tenant_id;
        """), [f"{TENANT_A}|L2-A", f"{TENANT_B}|L2-B"])

    def test_reusing_one_connection_requires_a_new_binding_after_commit_and_rollback(self):
        if self.profile != "original":
            self.check_post006_rebinding()
            return
        self.seed()
        self.assertEqual(self.rows(APP, f"""
            BEGIN;
            {self.bind(TENANT_A)}
            SELECT cohort_code FROM core.cohort WHERE id = '{COHORT}';
            COMMIT;
            BEGIN;
            SELECT 'after commit', count(*) FROM core.cohort;
            WITH changed AS (
                UPDATE core.cohort SET cohort_code = 'L2-unbound-write'
                WHERE id = '{COHORT}' RETURNING id
            ) SELECT 'unbound writes', count(*) FROM changed;
            {self.bind(TENANT_B)}
            SELECT cohort_code FROM core.cohort WHERE id = '{COHORT}';
            ROLLBACK;
            BEGIN;
            SELECT 'after rollback', count(*) FROM core.cohort;
            COMMIT;
        """), ["L2-A", "after commit|0", "unbound writes|0", "L2-B", "after rollback|0"])

    def assert_original_cohort_labels(self):
        self.assertEqual(self.rows(ADMIN, f"""
            SELECT tenant_id, cohort_code FROM core.cohort
            WHERE id = '{COHORT}' ORDER BY tenant_id;
        """), [f"{TENANT_A}|L2-A", f"{TENANT_B}|L2-B"])

    def check_post006_isolation(self):
        self.seed()
        for tenant, code in ((TENANT_A, "L2-A"), (TENANT_B, "L2-B")):
            with self.subTest(tenant=tenant):
                self.assertEqual(self.rows(APP, f"""
                    BEGIN;
                    {self.bind(tenant)}
                    SELECT tenant_id, cohort_code FROM core.cohort WHERE id = '{COHORT}';
                    COMMIT;
                """), [f"{tenant}|{code}"])
                self.rejected(APP, f"""
                    BEGIN;
                    {self.bind(tenant)}
                    UPDATE core.cohort SET cohort_code = '{code}-updated' WHERE id = '{COHORT}';
                    COMMIT;
                """, "42501")
        self.assert_original_cohort_labels()

    def check_post006_parentage(self):
        self.seed()
        for column, value in (("tenant_id", TENANT_B), ("program_id", FOREIGN_PROGRAM)):
            with self.subTest(column=column):
                self.rejected(APP, f"""
                    BEGIN;
                    {self.bind(TENANT_A)}
                    UPDATE core.cohort SET {column} = '{value}' WHERE id = '{COHORT}';
                    COMMIT;
                """, "42501")
        # Admin fixture DML reaches the real FK without the application INSERT
        # trigger's evidence checks. No role permissions or constraints are altered.
        self.assertEqual(self.rows(ADMIN, f"""
            BEGIN;
            SELECT tenant_id FROM core.program WHERE id = '{FOREIGN_PROGRAM}';
            INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
            VALUES ('{TENANT_B}', '{FOREIGN_PROGRAM}', '{FOREIGN_PROGRAM}', 'L2-FK-control',
                    '[2030-01-01,2030-02-01)') RETURNING tenant_id;
            ROLLBACK;
        """), [TENANT_B, TENANT_B])
        self.rejected(ADMIN, f"""
            BEGIN;
            INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
            VALUES ('{TENANT_A}', '{FOREIGN_PROGRAM}', '{FOREIGN_PROGRAM}', 'L2-FK-control',
                    '[2030-01-01,2030-02-01)');
            ROLLBACK;
        """, "23503", constraint="cohort_tenant_id_program_id_fkey")
        self.assert_original_cohort_labels()

    def check_post006_rebinding(self):
        self.seed()
        # Continue after exactly one expected error on the same psql connection.
        # Roll back its failed transaction before rebinding.
        result = self.query(APP, rf"""
            BEGIN;
            {self.bind(TENANT_A)}
            SELECT cohort_code FROM core.cohort WHERE id = '{COHORT}';
            COMMIT;
            BEGIN;
            SELECT 'after commit', count(*) FROM core.cohort;
            \set ON_ERROR_STOP off
            UPDATE core.cohort SET cohort_code = 'L2-unbound-write' WHERE id = '{COHORT}';
            \set ON_ERROR_STOP on
            ROLLBACK;
            BEGIN;
            {self.bind(TENANT_B)}
            SELECT cohort_code FROM core.cohort WHERE id = '{COHORT}';
            ROLLBACK;
            BEGIN;
            SELECT 'after rollback', count(*) FROM core.cohort;
            COMMIT;
        """)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(re.findall(r"\b(?:ERROR|FATAL):\s+([0-9A-Z]{5}):", result.stderr), ["42501"])
        self.assertEqual(result.stdout.splitlines(), ["L2-A", "after commit|0", "L2-B", "after rollback|0"])
        self.assert_original_cohort_labels()

    def test_worker_commits_effect_and_completion_under_a_live_lease(self):
        self.check_worker_completion(expire=False)

    def test_worker_rolls_back_staged_effect_when_lease_expires(self):
        self.check_worker_completion(expire=True)

    def check_worker_completion(self, *, expire):
        self.seed()
        # The privileged fixture issues the proof through the local claim function.
        self.rows(ADMIN, "SELECT f05_03_test.claim_worker_lease();")
        sql = f"""
            BEGIN;
            DO $$ BEGIN PERFORM app.bind_worker_lease('l2-worker-lease'); END; $$;
            UPDATE core.cohort SET cohort_code = 'L2-worker-effect'
            WHERE id = '{COHORT}' RETURNING tenant_id, cohort_code;
        """
        staged = f"{TENANT_A}|L2-worker-effect"
        if expire:
            sql += f"""
                DO $$ DECLARE remaining double precision; BEGIN
                    SELECT extract(epoch FROM lease_expires_at - clock_timestamp())
                    INTO STRICT remaining FROM core.job WHERE id = '{JOB}';
                    IF remaining <= 0 OR remaining > 15 THEN
                        RAISE EXCEPTION 'Fixture must start with a live bounded lease';
                    END IF;
                    PERFORM pg_sleep(remaining + 0.05);
                END; $$;
                SELECT 'lease expired';
            """
        sql += f"DO $$ BEGIN PERFORM app.complete_job('{JOB}'); END; $$; COMMIT;"
        if expire:
            self.assertEqual(self.rejected(WORKER, sql, "42501"), [staged, "lease expired"])
        else:
            self.assertEqual(self.rows(WORKER, sql), [staged])
        # A new observer connection checks durable state for both tenants.
        self.assertEqual(self.rows(ADMIN, f"""
            SELECT cohort.tenant_id, cohort.cohort_code, job.state
            FROM core.cohort AS cohort
            JOIN core.job AS job ON job.tenant_id = cohort.tenant_id AND job.id = '{JOB}'
            WHERE cohort.id = '{COHORT}' ORDER BY cohort.tenant_id;
        """), [
            f"{TENANT_A}|L2-A|leased" if expire else f"{TENANT_A}|L2-worker-effect|succeeded",
            f"{TENANT_B}|L2-B|ready",
        ])

    def test_worker_cannot_commit_cohort_effect_without_completing_job(self):
        self.seed()
        self.rows(ADMIN, "SELECT f05_03_test.claim_worker_lease();")
        self.assertEqual(self.rejected(WORKER, f"""
            BEGIN;
            DO $$ BEGIN PERFORM app.bind_worker_lease('l2-worker-lease'); END; $$;
            UPDATE core.cohort SET cohort_code = 'L2-unfenced-effect'
            WHERE id = '{COHORT}' RETURNING tenant_id, cohort_code;
            COMMIT;
        """, "42501"), [f"{TENANT_A}|L2-unfenced-effect"])
        self.assertEqual(self.rows(ADMIN, f"""
            SELECT cohort.cohort_code, job.state FROM core.cohort AS cohort
            JOIN core.job AS job ON job.tenant_id = cohort.tenant_id AND job.id = '{JOB}'
            WHERE (cohort.tenant_id, cohort.id) = ('{TENANT_A}', '{COHORT}');
        """), ["L2-A|leased"])

    def test_revoked_session_proof_cannot_bind(self):
        self.seed()
        self.rows(ADMIN, f"""
            UPDATE f05_03_private.session_grant SET revoked_at = clock_timestamp()
            WHERE tenant_id = '{TENANT_A}';
        """)
        self.rejected(APP, f"BEGIN; {self.bind(TENANT_A)} COMMIT;", "42501")
        self.assertEqual(self.rows(APP, f"""
            BEGIN;
            {self.bind(TENANT_B)}
            SELECT cohort_code FROM core.cohort WHERE id = '{COHORT}';
            COMMIT;
        """), ["L2-B"])


    def test_reclaimed_job_rejects_the_previous_lease_proof(self):
        self.seed()
        self.rows(ADMIN, f"""
            BEGIN;
            SELECT f05_03_test.claim_worker_lease();
            UPDATE core.job SET lease_expires_at = clock_timestamp() - interval '1 second'
            WHERE (tenant_id, id) = ('{TENANT_A}', '{JOB}');
            SELECT f05_03_private.claim_job('{TENANT_A}', '{JOB}',
                sha256(convert_to('l2-replacement-worker-lease', 'UTF8')));
            COMMIT;
        """)
        self.rejected(WORKER, "SELECT app.bind_worker_lease('l2-worker-lease');", "42501")
        self.assertEqual(self.rows(WORKER, f"""
            BEGIN;
            DO $$ BEGIN PERFORM app.bind_worker_lease('l2-replacement-worker-lease'); END; $$;
            SELECT cohort_code FROM core.cohort WHERE id = '{COHORT}';
            ROLLBACK;
        """), ["L2-A"])

    def test_worker_cannot_discharge_commit_checks_early(self):
        self.check_delayed_worker_commit(early_check=True)

    def test_worker_effect_and_completion_roll_back_if_lease_expires_before_commit(self):
        self.check_delayed_worker_commit(early_check=False)

    def check_delayed_worker_commit(self, *, early_check):
        self.seed()
        self.rows(ADMIN, "SELECT f05_03_test.claim_worker_lease();")
        intervention = "SET CONSTRAINTS ALL IMMEDIATE;"
        expected = ["L2-staged", "completion staged"]
        if not early_check:
            intervention = "DO $$ BEGIN PERFORM pg_sleep(12.1); END; $$; SELECT 'lease elapsed';"
            expected.append("lease elapsed")
        self.assertEqual(self.rejected(WORKER, f"""
            BEGIN;
            DO $$ BEGIN PERFORM app.bind_worker_lease('l2-worker-lease'); END; $$;
            UPDATE core.cohort SET cohort_code = 'L2-staged'
            WHERE id = '{COHORT}' RETURNING cohort_code;
            DO $$ BEGIN PERFORM app.complete_job('{JOB}'); END; $$;
            SELECT 'completion staged';
            {intervention}
            COMMIT;
        """, "42501"), expected)
        self.assertEqual(self.rows(ADMIN, f"""
            SELECT cohort.cohort_code, job.state FROM core.cohort AS cohort
            JOIN core.job AS job ON job.tenant_id = cohort.tenant_id AND job.id = '{JOB}'
            WHERE (cohort.tenant_id, cohort.id) = ('{TENANT_A}', '{COHORT}');
        """), ["L2-A|leased"])
