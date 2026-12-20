import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_BL014_PG"), "PG gated")
class AppealsPostgresTests(unittest.TestCase):
    def test_rls_and_separation(self):
        import hashlib
        import psycopg
        tenant = "11111111-1111-4111-8111-111111111111"
        dsn = "host=127.0.0.1 port=55443 dbname=qisha_f05_03_test"
        with psycopg.connect(dsn + " user=postgres") as conn:
            conn.execute(
                "INSERT INTO core.tenant VALUES (%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                (tenant,))
            conn.execute(
                "INSERT INTO f05_03_private.session_grant (digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour')",
                (hashlib.sha256(b"proof").digest(), tenant))
            conn.execute(
                "INSERT INTO passport.correction_appeal VALUES "
                "(%s,'ap-1','program-1','tip-1','ev-1','submitted',1,"
                "'te-1',NULL,'me-1','as-1','wrong',false,NULL,'me-2',NULL,NULL,NULL,NULL)", (tenant,))
            conn.execute(
                "UPDATE passport.correction_appeal SET history="
                "'[{\"state\":\"submitted\",\"handler_role\":null}]'::jsonb "
                "WHERE appeal_id='ap-1'")
            conn.commit()
            with self.assertRaises(Exception):
                conn.execute(
                    "UPDATE passport.correction_appeal SET history="
                    "'[{\"handler\":\"SECRET NAME\"}]'::jsonb "
                    "WHERE appeal_id='ap-1'")
            conn.rollback()
            with self.assertRaises(Exception):
                conn.execute(
                    "INSERT INTO passport.correction_appeal VALUES "
                    "(%s,'ap-2','program-1','tip-1','ev-1','accepted',2,"
                    "'te-1','me-1','me-1','as-1','wrong',false,'0123456789abcdef01234567','me-2','MEOfficer','reason',NULL,NULL,NULL)", (tenant,))
            conn.rollback()
        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            count = conn.execute(
                "SELECT count(*) FROM passport.correction_appeal"
            ).fetchone()[0]
            self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
