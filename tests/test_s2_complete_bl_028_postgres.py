import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_BL028_PG"), "PG gated")
class LifecyclePostgresTests(unittest.TestCase):
    def test_period_null_and_rls(self):
        import hashlib
        import psycopg
        tenant = "11111111-1111-4111-8111-111111111111"
        dsn = "host=127.0.0.1 port=55445 dbname=qisha_f05_03_test"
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
            conn.commit()
            conn.execute(
                "INSERT INTO gov.retention_schedule VALUES "
                "(%s,'results',interval '30 days','proposed',"
                "false,'just-1')", (tenant,))
            conn.commit()
            with self.assertRaises(Exception):
                conn.execute(
                    "INSERT INTO gov.retention_schedule VALUES "
                    "(%s,'audit',NULL,'approved',false,'just-2')",
                    (tenant,))
            conn.rollback()
        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            with self.assertRaises(Exception):
                conn.execute(
                    "INSERT INTO gov.retention_schedule VALUES "
                    "(%s,'audit',NULL,'proposed',false,'just-1')",
                    (tenant,))
            conn.rollback()
        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            count = conn.execute(
                "SELECT count(*) FROM gov.retention_schedule"
            ).fetchone()[0]
            self.assertEqual(count, 1)
