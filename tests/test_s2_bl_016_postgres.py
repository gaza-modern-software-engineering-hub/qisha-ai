import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_BL016_PG"), "PG gated")
class I18nPostgresTests(unittest.TestCase):
    def test_preference_rls_and_vocabulary(self):
        import hashlib
        import psycopg
        tenant = "11111111-1111-4111-8111-111111111111"
        dsn = "host=127.0.0.1 port=55444 dbname=qisha_f05_03_test"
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
            with self.assertRaises(Exception):
                conn.execute(
                    "INSERT INTO ref.user_preference VALUES "
                    "(%s,'u-1','fr','western')", (tenant,))
            conn.rollback()
        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            conn.execute(
                "INSERT INTO ref.user_preference VALUES "
                "(%s,'u-1','en','arabic_indic')", (tenant,))
            conn.commit()
            conn.execute("SELECT app.bind_session('proof')")
            row = conn.execute(
                "SELECT locale,digits FROM ref.user_preference"
            ).fetchone()
            self.assertEqual(row, ("en", "arabic_indic"))
            other = "22222222-2222-4222-8222-222222222222"
            with self.assertRaises(Exception):
                conn.execute(
                    "INSERT INTO ref.user_preference VALUES "
                    "(%s,'u-2','ar','western')", (other,))
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
