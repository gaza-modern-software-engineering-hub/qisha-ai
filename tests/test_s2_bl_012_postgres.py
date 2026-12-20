import hashlib
import os
import unittest

import psycopg


@unittest.skipUnless(os.environ.get("QISHA_BL012_PG"),
                     "disposable PostgreSQL not configured")
class PassportPostgresTests(unittest.TestCase):
    def test_dimension_view_rls_and_states(self):
        tenant = "b1200000-0000-4000-8000-00000000000a"
        dsn = ("host=127.0.0.1 port=55440 dbname=qisha_f05_03_test "
               "user=qisha_app")
        admin_dsn = dsn.replace("user=qisha_app", "user=postgres")
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                "INSERT INTO core.tenant VALUES "
                "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                (tenant,))
            admin.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at",
                (hashlib.sha256(b"bl012-proof").digest(), tenant))
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                "INSERT INTO passport.dimension_record VALUES "
                "(%s,'program-1','tip-1','skill-1','v1',"
                "'attendance','unassessed',NULL) "
                "ON CONFLICT DO NOTHING", (tenant,))
        with psycopg.connect(dsn) as conn:
            conn.execute("SELECT app.bind_session('bl012-proof')")
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM passport.passport_dimension_v"
            ).fetchone()[0], 1)
            conn.commit()
            conn.execute("SELECT app.bind_session('bl012-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "INSERT INTO passport.dimension_record VALUES "
                    "(%s,'program-1','tip-1','skill-1','v1',"
                    "'completion','available',NULL)", (tenant,))
            conn.rollback()
            conn.execute("SELECT app.bind_session('bl012-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "UPDATE passport.dimension_record "
                    "SET state='available'")
            conn.rollback()
