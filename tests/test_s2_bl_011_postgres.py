import hashlib
import os
import unittest
import uuid

import psycopg


@unittest.skipUnless(os.environ.get("QISHA_BL011_PG"),
                     "disposable PostgreSQL not configured")
class ReportPostgresTests(unittest.TestCase):
    def test_snapshot_ledger_rls_append_only(self):
        tenant = "b1100000-0000-4000-8000-00000000000a"
        report_id = "report-" + "a" * 32
        dsn = ("host=127.0.0.1 port=55439 dbname=qisha_f05_03_test "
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
                (hashlib.sha256(b"bl011-proof").digest(), tenant))
        with psycopg.connect(dsn) as conn:
            conn.execute("SELECT app.bind_session('bl011-proof')")
            conn.execute(
                "INSERT INTO gov.report_snapshot "
                "(tenant_id,id,cohort_id,report_type,"
                "calculation_run_id,loop_id,state,history_epoch,"
                "projection_digest,projection) "
                "VALUES (%s,%s,'c1','decision_loop','run1','loop1',"
                "'available','epoch-1',%s,%s::jsonb)",
                (tenant, report_id, "b" * 64,
                 '{"id":"%s","state":"available",'
                 '"report_type":"decision_loop",'
                 '"context":{"calculation_run_id":"run1",'
                 '"cohort_id":"c1","skill_code":"skill-1",'
                 '"period":"2026-A","result_status":"OK",'
                 '"temporal_state":"current"},'
                 '"versions":{"roster":"r1",'
                 '"definitions":"d1","instrument":"i1"},'
                 '"source_refs":["s1"],"denominators":'
                 '{"E":{"state":"withheld"},"K":{"state":"withheld"},'
                 '"V":{"state":"withheld"},"A":{"state":"withheld"}},'
                 '"metrics":{"pair_coverage_pct":{"state":"withheld"},'
                 '"evidence_coverage_pct":{"state":"withheld"},'
                 '"attainment_pct":{"state":"withheld"},'
                 '"missing_or_insufficient":{"state":"withheld"}},'
                 '"exclusions":{},"labels":{"pair_coverage_pct":"Pair coverage","evidence_coverage_pct":"Evidence coverage","attainment_pct":"Attainment","missing_or_insufficient":"Missing or insufficient","withheld":"Suppressed for privacy","unavailable":"Unavailable"},"rows":[]}'
                 % report_id))
            conn.execute(
                "INSERT INTO gov.released_cell_ledger "
                "(tenant_id,report_id,cohort_id,semantic_cell,"
                "history_epoch,projection_digest) "
                "VALUES (%s,%s,'c1','report-projection','epoch-1',%s)",
                (tenant, report_id, "b" * 64))
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM gov.report_snapshot"
            ).fetchone()[0], 1)
            conn.commit()
            conn.execute("SELECT app.bind_session('bl011-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "UPDATE gov.report_snapshot SET state='withheld'")
            conn.rollback()
            conn.execute("SELECT app.bind_session('bl011-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute("DELETE FROM gov.released_cell_ledger")
            conn.rollback()
            conn.execute("SELECT app.bind_session('bl011-proof')")
            conn.rollback()
            conn.execute("SELECT app.bind_session('bl011-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "INSERT INTO gov.report_snapshot "
                    "(tenant_id,id,cohort_id,report_type,"
                    "calculation_run_id,state,history_epoch,projection) "
                    "VALUES (%s,%s,'c1','cohort','run1','available',"
                    "'epoch-1',"
                    "'{\"id\":\"%s\",\"state\":\"available\"}'"
                    "::jsonb)",
                    (tenant, "report-" + "d" * 32,
                     "report-" + "d" * 32))
            conn.rollback()
            conn.execute("SELECT app.bind_session('bl011-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "INSERT INTO gov.report_snapshot "
                    "(tenant_id,id,cohort_id,report_type,"
                    "calculation_run_id,state,history_epoch,"
                    "projection_digest,projection) "
                    "SELECT tenant_id,'report-' || repeat('e',32),"
                    "cohort_id,'cohort',calculation_run_id,'available',"
                    "history_epoch,projection_digest,"
                    "jsonb_set(projection,'{context,creator_id}',"
                    "'\"x\"'::jsonb) FROM gov.report_snapshot "
                    "WHERE id=%s", (report_id,))
            conn.rollback()
            conn.execute("SELECT app.bind_session('bl011-proof')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "INSERT INTO gov.report_snapshot "
                    "(tenant_id,id,cohort_id,report_type,"
                    "calculation_run_id,state,history_epoch,projection) "
                    "VALUES (%s,%s,'c1','cohort','run1','withheld',"
                    "'epoch-1',"
                    "'{\"id\":\"%s\",\"state\":\"withheld\","
                    "\"extra\":1}'::jsonb)",
                    (tenant, "report-" + "c" * 32,
                     "report-" + "c" * 32))


if __name__ == "__main__":
    unittest.main()
