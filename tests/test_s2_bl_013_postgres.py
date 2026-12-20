import hashlib, os, unittest
try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(os.environ.get("QISHA_BL013_PG") and psycopg,
                     "disposable PG not configured")
class CompetencyPostgresTests(unittest.TestCase):
    def test_decision_rls_and_separation(self):
        tenant = "11111111-1111-4111-8111-111111111111"
        admin = psycopg.connect(host="127.0.0.1", port=55442,
                                dbname="qisha_f05_03_test", user="postgres")
        with admin.cursor() as cur:
            cur.execute("INSERT INTO core.tenant VALUES (%s,'L2','L2 SYNTHETIC') "
                        "ON CONFLICT DO NOTHING", (tenant,))
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at",
                (hashlib.sha256(b"bl013-proof").digest(), tenant))
            cur.execute(
                "INSERT INTO passport.competency_decision VALUES "
                "(%s,'cd-1','program-1','tip-1','rubric-1','skill-1','v1','0123456789abcdef01234567','reviewed_met',"
                "'ex-1',ARRAY['as-1'],'tr-1','plan-1','observed_performance') ON CONFLICT DO NOTHING",
                (tenant,))
        admin.commit()
        with admin.cursor() as cur:
            with self.assertRaises(Exception):
                cur.execute(
                    "INSERT INTO passport.competency_decision VALUES "
                    "(%s,'cd-2','program-1','tip-1','rubric-1','skill-2','v1','0123456789abcdef01234567',"
                    "'reviewed_met','ex-1',ARRAY['ex-1'],'tr-1','plan-1','observed_performance')",
                    (tenant,))
        admin.rollback(); admin.close()
        conn = psycopg.connect(host="127.0.0.1", port=55442,
                               dbname="qisha_f05_03_test", user="qisha_app")
        with conn.cursor() as cur:
            cur.execute("SELECT app.bind_session('bl013-proof')")
            cur.execute("SELECT count(*) FROM passport.competency_decision")
            self.assertEqual(cur.fetchone()[0], 1)
        conn.rollback(); conn.close()


if __name__ == "__main__":
    unittest.main()
