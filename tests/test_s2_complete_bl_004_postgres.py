import hashlib, os, unittest
try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(os.environ.get("QISHA_BL004C_PG") and psycopg,
                     "disposable PG not configured")
class DefinitionsPostgresTests(unittest.TestCase):
    def test_applicability_rls(self):
        admin = psycopg.connect(host="127.0.0.1", port=55441,
                                dbname="qisha_f05_03_test", user="postgres")
        with admin.cursor() as cur:
            cur.execute("INSERT INTO core.tenant VALUES "
                        "('11111111-1111-4111-8111-111111111111',"
                        "'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING")
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,'11111111-1111-4111-8111-111111111111',"
                "'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at",
                (hashlib.sha256(b"bl004-proof").digest(),))
            cur.execute("INSERT INTO defs.applicability_assertion VALUES "
                        "('11111111-1111-4111-8111-111111111111','scope-1','t1','tip-1','valid') "
                        "ON CONFLICT DO NOTHING")
        admin.commit(); admin.close()
        conn = psycopg.connect(host="127.0.0.1", port=55441,
                               dbname="qisha_f05_03_test", user="qisha_app")
        with conn.cursor() as cur:
            cur.execute("SELECT app.bind_session('bl004-proof')")
            cur.execute("SELECT count(*) FROM defs.applicability_assertion")
            self.assertEqual(cur.fetchone()[0], 1)
            with self.assertRaises(Exception):
                cur.execute("INSERT INTO defs.applicability_assertion VALUES "
                            "('11111111-1111-4111-8111-111111111111','scope-1','t1','tip-2','valid')")
        conn.rollback(); conn.close()


if __name__ == "__main__":
    unittest.main()
