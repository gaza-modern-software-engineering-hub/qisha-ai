import hashlib
import os
import unittest
import uuid

import psycopg

TENANT = "f0503000-0000-4000-8000-00000000000a"
UPLOADER = "b0300000-0000-4000-8000-000000000010"
REQUESTER = "b0300000-0000-4000-8000-000000000020"
RESOLVER = "b0300000-0000-4000-8000-000000000030"
PORT = os.getenv("QISHA_BL003C_PG_PORT", "55436")


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL003C_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl003CompletePostgresTests(unittest.TestCase):
    def test_resolution_requires_independent_decision(self):
        admin = psycopg.connect(dsn("postgres"), autocommit=True)
        batch_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        with admin.cursor() as cur:
            assert "PostgreSQL 18" in cur.execute(
                "SELECT version()").fetchone()[0]
            cur.execute("SELECT f05_03_test.reset_fixture()")
            digest = hashlib.sha256(b"bl003c-session").digest()
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at", (digest, TENANT))
            template_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO defs.import_template_version VALUES "
                "(%s,%s,'T-003','{}',%s,'approved')",
                (TENANT, template_id, "c" * 64))
            cur.execute(
                "INSERT INTO \"import\".import_batch "
                "(tenant_id,id,program_id,cohort_id,template_id,"
                "template_digest,creator,replay_key,request_digest,"
                "state) VALUES (%s,%s,"
                "'f0503000-0000-4000-8000-000000000011',"
                "'f0503000-0000-4000-8000-000000000010',%s,%s,%s,"
                "'k1',%s,'committed')",
                (TENANT, batch_id, template_id, "c" * 64, UPLOADER,
                 "d" * 64))
            cur.execute("SET session_replication_role = replica")
            cur.execute(
                "INSERT INTO \"import\".quarantine_case "
                "(tenant_id,batch_id,id,conceptual_key_sha256,"
                "created_version,requester_id) VALUES "
                "(%s,%s,%s,%s,1,%s)",
                (TENANT, batch_id, case_id, "a" * 64, REQUESTER))
            cur.execute("SET session_replication_role = origin")
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl003c-session')")
        # Direct resolve without decision record refused.
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE \"import\".quarantine_case SET "
                "state='resolved',decision='reject_all',version=2 "
                "WHERE id=%s", (case_id,))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl003c-session')")
        # Uploader cannot be resolver (CHECK).
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "INSERT INTO \"import\".quarantine_decision "
                "(tenant_id,case_id,decision,decided_by,uploader_id,"
                "requester_id,reason_ref) VALUES "
                "(%s,%s,'reject_all',%s,%s,%s,%s)",
                (TENANT, case_id, UPLOADER, UPLOADER, REQUESTER,
                 "b" * 64))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl003c-session')")
        conn.execute(
            "INSERT INTO \"import\".quarantine_decision "
            "(tenant_id,case_id,decision,decided_by,uploader_id,"
            "requester_id,reason_ref) VALUES "
            "(%s,%s,'reject_all',%s,%s,%s,%s)",
            (TENANT, case_id, RESOLVER, UPLOADER, REQUESTER,
             "b" * 64))
        conn.execute(
            "UPDATE \"import\".quarantine_case SET "
            "state='resolved',decision='reject_all',version=2 "
            "WHERE id=%s", (case_id,))
        conn.commit()
        conn.close()
        admin.close()

    def test_accepted_record_reenters_measurement_once(self):
        admin = psycopg.connect(dsn("postgres"), autocommit=True)
        batch_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        record_id = str(uuid.uuid4())
        with admin.cursor() as cur:
            cur.execute("SELECT f05_03_test.reset_fixture()")
            digest = hashlib.sha256(b"bl003c-session").digest()
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at", (digest, TENANT))
            template_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO defs.import_template_version VALUES "
                "(%s,%s,'T-003','{}',%s,'approved')",
                (TENANT, template_id, "c" * 64))
            cur.execute(
                "INSERT INTO \"import\".import_batch "
                "(tenant_id,id,program_id,cohort_id,template_id,"
                "template_digest,creator,replay_key,request_digest,"
                "state) VALUES (%s,%s,"
                "'f0503000-0000-4000-8000-000000000011',"
                "'f0503000-0000-4000-8000-000000000010',%s,%s,%s,"
                "'k2',%s,'committed')",
                (TENANT, batch_id, template_id, "c" * 64, UPLOADER,
                 "d" * 64))
            cur.execute("SET session_replication_role = replica")
            cur.execute(
                "INSERT INTO \"import\".source_record "
                "(tenant_id,batch_id,row_locator,id,cells) VALUES "
                "(%s,%s,1,%s,%s)",
                (TENANT, batch_id, record_id,
                 '{"trainee_pseudo_id":"p1","occasion":"post",'
                 '"raw_score":"80","skill_code":"S1",'
                 '"grain":"total"}'))
            cur.execute(
                "INSERT INTO \"import\".quarantine_case "
                "(tenant_id,batch_id,id,conceptual_key_sha256,"
                "created_version,requester_id) VALUES "
                "(%s,%s,%s,%s,1,%s)",
                (TENANT, batch_id, case_id, "e" * 64, REQUESTER))
            cur.execute(
                "INSERT INTO \"import\".quarantine_case_record "
                "VALUES (%s,%s,%s,1)",
                (TENANT, case_id, batch_id))
            cur.execute("SET session_replication_role = origin")
            before = cur.execute(
                "SELECT count(*) FROM measurement.observation "
                "WHERE batch_id=%s", (batch_id,)).fetchone()[0]
            self.assertEqual(before, 0)
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl003c-session')")
        conn.execute(
            "INSERT INTO \"import\".quarantine_decision "
            "(tenant_id,case_id,decision,decided_by,uploader_id,"
            "requester_id,reason_ref,accepted_record_id) VALUES "
            "(%s,%s,'accept_record',%s,%s,%s,%s,%s)",
            (TENANT, case_id, RESOLVER, UPLOADER, REQUESTER,
             "b" * 64, record_id))
        conn.execute(
            "UPDATE \"import\".quarantine_case SET "
            "state='resolved',decision='accept_record',version=2 "
            "WHERE id=%s", (case_id,))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl003c-session')")
        from qisha.modules.m06.snapshot import committed_observations
        rows = committed_observations(conn, TENANT, batch_id,
                                      skill="S1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["score"], "80")
        with admin.cursor() as cur:
            count = cur.execute(
                "SELECT count(*) FROM measurement.observation "
                "WHERE batch_id=%s AND status='accepted'",
                (batch_id,)).fetchone()[0]
            self.assertEqual(count, 1)
        conn.close()
        admin.close()
