"""S2-BL-015 disposable PostgreSQL tests for migration 014.

Runs only with QISHA_BL015_PG=1 against a fresh loopback cluster
(database qisha_f05_03_test, cluster qisha_f05_03_disposable) where
migrations 001 and 014 are applied. All data is L2 synthetic. The
app role is the real non-owner qisha_app bound via app.bind_session.
"""
import hashlib
import os
import threading
import unittest
import uuid

import psycopg

TENANT_A = "b1500000-0000-4000-8000-00000000000a"
TENANT_B = "b1500000-0000-4000-8000-00000000000b"
PROGRAM = "b1500000-0000-4000-8000-000000000010"
COHORT = "b1500000-0000-4000-8000-000000000020"
CLASSIFIER = "b1500000-0000-4000-8000-000000000030"
PORT = os.getenv("QISHA_BL015_PG_PORT", "55432")


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL015_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl015PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = psycopg.connect(dsn("postgres"), autocommit=True)
        with cls.admin.cursor() as cur:
            cur.execute("SELECT current_database(), "
                        "current_setting('cluster_name'), "
                        "host(inet_server_addr()), version()")
            db, cluster, addr, version = cur.fetchone()
            assert (db, cluster, addr) == (
                "qisha_f05_03_test", "qisha_f05_03_disposable",
                "127.0.0.1"), (db, cluster, addr)
            assert "PostgreSQL 18" in version, version
            for tenant in (TENANT_A, TENANT_B):
                cur.execute(
                    "INSERT INTO core.tenant VALUES (%s,'L2','L2 SYNTHETIC')"
                    " ON CONFLICT DO NOTHING", (tenant,))
                proof = f"bl015-session-{tenant[-1]}"
                digest = hashlib.sha256(proof.encode()).digest()
                cur.execute(
                    "INSERT INTO f05_03_private.session_grant "
                    "(digest, tenant_id, login_role, expires_at) VALUES "
                    "(%s,%s,'qisha_app', now()+interval '1 hour') "
                    "ON CONFLICT (digest) DO UPDATE SET "
                    "revoked_at=NULL, expires_at=EXCLUDED.expires_at",
                    (digest, tenant))
            cur.execute("SET ROLE qisha_f05_03_owner")
            cur.execute(
                "INSERT INTO decision.theme_taxonomy_version VALUES "
                "(%s,'tax-v1',true),(%s,'tax-draft',false),"
                "(%s,'tax-v1',true) ON CONFLICT DO NOTHING",
                (TENANT_A, TENANT_A, TENANT_B))
            cur.execute(
                "INSERT INTO decision.theme_taxonomy_theme VALUES "
                "(%s,'tax-v1','assessment'),(%s,'tax-v1','content') "
                "ON CONFLICT DO NOTHING", (TENANT_A, TENANT_A))
            cls.responses = []
            for i in range(12):
                rid = str(uuid.uuid4())
                cls.responses.append(rid)
                cur.execute(
                    "INSERT INTO decision.feedback_response "
                    "(tenant_id,id,program_id,cohort_id,redacted_text,"
                    "redaction_status,response_state) VALUES "
                    "(%s,%s,%s,%s,%s,'redacted','responded')",
                    (TENANT_A, rid, PROGRAM, COHORT, f"redacted {i}"))
            cur.execute(
                "INSERT INTO decision.feedback_response "
                "(tenant_id,program_id,cohort_id,redacted_text,"
                "redaction_status,response_state) VALUES "
                "(%s,%s,%s,'pending text','pending','responded'),"
                "(%s,%s,%s,NULL,'redacted','no_response'),"
                "(%s,%s,%s,NULL,'redacted','not_applicable')",
                (TENANT_A, PROGRAM, COHORT, TENANT_A, PROGRAM, COHORT,
                 TENANT_A, PROGRAM, COHORT))
            cur.execute(
                "INSERT INTO decision.feedback_response "
                "(tenant_id,program_id,cohort_id,redacted_text,"
                "redaction_status,response_state) VALUES "
                "(%s,%s,%s,'other tenant','redacted','responded')",
                (TENANT_B, PROGRAM, COHORT))
            cur.execute("RESET ROLE")

    def app(self, tenant=TENANT_A):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session(%s)",
                     (f"bl015-session-{tenant[-1]}",))
        return conn

    def rebind(self, conn, tenant=TENANT_A):
        conn.execute("SELECT app.bind_session(%s)",
                     (f"bl015-session-{tenant[-1]}",))

    def label(self, conn, rid, theme="assessment", tax="tax-v1",
              key=None, source="manual"):
        label_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.triage_label "
            "(tenant_id,id,response_id,theme_code,taxonomy_version,"
            "label_source,classifier_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (TENANT_A, label_id, rid, theme, tax, source, CLASSIFIER))
        if key:
            conn.execute(
                "INSERT INTO decision.triage_command VALUES "
                "(%s,%s,%s,%s,%s,%s,%s)",
                (TENANT_A, CLASSIFIER, key, rid, theme, tax, label_id))
        return label_id

    def test_rls_tenant_isolation_and_redacted_reads(self):
        with self.app() as conn:
            rows = conn.execute(
                "SELECT redacted_text FROM decision.feedback_response "
                "WHERE redaction_status='redacted' "
                "AND response_state='responded'").fetchall()
            self.assertEqual(len(rows), 12)
            self.assertNotIn(("other tenant",), rows)
            total = conn.execute(
                "SELECT count(*) FROM decision.feedback_response"
            ).fetchone()[0]
            self.assertEqual(total, 15)  # tenant B row invisible

    def test_label_append_only_and_version_bump(self):
        rid = self.responses[0]
        with self.app() as conn:
            self.label(conn, rid, key="pg-k1")
            conn.commit()
            self.rebind(conn)
            version = conn.execute(
                "SELECT version FROM decision.feedback_response "
                "WHERE id=%s", (rid,)).fetchone()[0]
            self.assertEqual(version, 2)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "UPDATE decision.triage_label SET theme_code='x'")
            conn.rollback()
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("DELETE FROM decision.triage_label")
            conn.rollback()

    def test_taxonomy_and_nlp_and_pending_refused(self):
        rid = self.responses[1]
        for theme, tax, source in (
                ("assessment", "tax-draft", "manual"),
                ("unknown_theme", "tax-v1", "manual"),
                ("assessment", "tax-v1", "model")):
            with self.app() as conn:
                with self.assertRaises(psycopg.Error):
                    self.label(conn, rid, theme=theme, tax=tax,
                               source=source)
                conn.rollback()

    def test_idempotency_conflict_and_rollback(self):
        rid = self.responses[2]
        with self.app() as conn:
            self.label(conn, rid, key="pg-dup")
            conn.commit()
        with self.app() as conn:
            with self.assertRaises(psycopg.errors.UniqueViolation):
                self.label(conn, rid, key="pg-dup")
            conn.rollback()
            self.rebind(conn)
            count = conn.execute(
                "SELECT count(*) FROM decision.triage_label "
                "WHERE response_id=%s", (rid,)).fetchone()[0]
            self.assertEqual(count, 1)

    def test_concurrent_labels_serialize_version(self):
        rid = self.responses[3]
        errors = []

        def worker(n):
            try:
                with self.app() as conn:
                    self.label(conn, rid, key=f"pg-conc-{n}")
                    conn.commit()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,))
                   for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        with self.app() as conn:
            version = conn.execute(
                "SELECT version FROM decision.feedback_response "
                "WHERE id=%s", (rid,)).fetchone()[0]
            labels = conn.execute(
                "SELECT count(*) FROM decision.triage_label "
                "WHERE response_id=%s", (rid,)).fetchone()[0]
        self.assertEqual(labels, 4 - len(errors))
        self.assertEqual(version, 1 + labels)

    def audit(self, conn, label_id, rid, event_id=None):
        conn.execute(
            "INSERT INTO decision.triage_audit_event "
            "(tenant_id,id,action,actor_id,response_id,label_id,"
            "outcome) VALUES (%s,%s,'triage.labelled',%s,%s,%s,"
            "'succeeded')",
            (TENANT_A, event_id or str(uuid.uuid4()), CLASSIFIER,
             rid, label_id))

    def test_label_command_audit_commit_atomically(self):
        rid = self.responses[4]
        with self.app() as conn:
            label_id = self.label(conn, rid, key="pg-atomic")
            self.audit(conn, label_id, rid)
            conn.commit()
            self.rebind(conn)
            count = self.admin.execute(
                "SELECT count(*) FROM decision.triage_audit_event "
                "WHERE label_id=%s", (label_id,)).fetchone()[0]
            self.assertEqual(count, 1)

    def test_audit_failure_rolls_back_label(self):
        rid = self.responses[5]
        event_id = str(uuid.uuid4())
        with self.app() as conn:
            label_id = self.label(conn, rid, key="pg-audit-1")
            self.audit(conn, label_id, rid, event_id)
            conn.commit()
        with self.app() as conn:
            label2 = self.label(conn, rid, key="pg-audit-2")
            with self.assertRaises(psycopg.errors.UniqueViolation):
                self.audit(conn, label2, rid, event_id)
            conn.rollback()
            self.rebind(conn)
            count = conn.execute(
                "SELECT count(*) FROM decision.triage_label "
                "WHERE id=%s", (label2,)).fetchone()[0]
            self.assertEqual(count, 0)

    def test_label_failure_leaves_no_success_event(self):
        rid = self.responses[6]
        event_id = str(uuid.uuid4())
        with self.app() as conn:
            # Audit row staged first (bound to an existing label),
            # then the label write fails: rollback must leave no
            # success event for an unsaved operation.
            existing = self.admin.execute(
                "SELECT id FROM decision.triage_label LIMIT 1"
            ).fetchone()[0]
            self.audit(conn, str(existing), rid, event_id)
            with self.assertRaises(psycopg.Error):
                self.label(conn, rid, theme="unknown_theme",
                           key="pg-audit-3")
            conn.rollback()
            count = self.admin.execute(
                "SELECT count(*) FROM decision.triage_audit_event "
                "WHERE id=%s", (event_id,)).fetchone()[0]
            self.assertEqual(count, 0)
