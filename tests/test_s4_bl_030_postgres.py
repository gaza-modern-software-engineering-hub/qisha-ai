import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_BL030_PG"), "PG gated")
class JobsPostgresTests(unittest.TestCase):
    def test_job_rls_and_guards(self):
        import hashlib
        import psycopg
        tenant = "11111111-1111-4111-8111-111111111111"
        program = "22222222-2222-4222-8222-222222222222"
        cohort = "33333333-3333-4333-8333-333333333333"
        job = "44444444-4444-4444-8444-444444444444"
        dsn = "host=127.0.0.1 port=55446 dbname=qisha_f05_03_test"
        with psycopg.connect(dsn + " user=postgres") as conn:
            conn.execute(
                "INSERT INTO core.tenant VALUES "
                "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                (tenant,))
            conn.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour')",
                (hashlib.sha256(b"proof").digest(), tenant))
            conn.execute(
                "INSERT INTO core.program VALUES (%s,%s,'P-1',1) "
                "ON CONFLICT DO NOTHING", (tenant, program))
            conn.execute(
                "INSERT INTO core.cohort VALUES (%s,%s,%s,'C-1',"
                "daterange('2026-01-01','2027-01-01')) "
                "ON CONFLICT DO NOTHING", (tenant, cohort, program))
            conn.execute(
                "INSERT INTO core.job (tenant_id,id,cohort_id,state,"
                "job_type,resource_ref,actor_id,idempotency_key,"
                "attempts,max_attempts) VALUES "
                "(%s,%s,%s,'ready','calc.run','run-1','me-1','k-1',"
                "0,3)", (tenant, job, cohort))
            conn.commit()
            with self.assertRaises(Exception):  # dead w/o attempts
                conn.execute(
                    "UPDATE core.job SET state='dead',"
                    "last_error_code='x' WHERE id=%s", (job,))
            conn.rollback()
        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            count = conn.execute(
                "SELECT count(*) FROM core.job").fetchone()[0]
            self.assertEqual(count, 1)
            with self.assertRaises(Exception):  # SELECT-only
                conn.execute(
                    "UPDATE core.job SET attempts=1 WHERE id=%s",
                    (job,))
            conn.rollback()
