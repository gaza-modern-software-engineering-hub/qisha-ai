"""S2-BL-006 disposable PostgreSQL tests for migration 015."""
import hashlib
import json
import os
import unittest
import uuid

import psycopg

TENANT_A = "b0600000-0000-4000-8000-00000000000a"
TENANT_B = "b0600000-0000-4000-8000-00000000000b"
DRAFTER = "b0600000-0000-4000-8000-000000000030"
APPROVER = "b0600000-0000-4000-8000-000000000040"
PORT = os.getenv("QISHA_BL006_PG_PORT", "55433")
EVIDENCE = json.dumps({"metric": "improvement_pp", "observed": "5",
                       "denominator": 20, "coverage_pct": "80",
                       "instrument_version": "v1", "rule_version": 1,
                       "period": "2030-Q1", "limitations": "L2",
                       "claim_type": "descriptive", "run_id": "run1"})
CONTENT = {"rule_code": "R1", "metric": "improvement_pp",
           "operator": "lt", "threshold": "10",
           "coverage_threshold": "50",
           "output_type": "training_action",
           "template_en": "Consider practice.",
           "template_ar": "تدريب"}


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL006_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl006PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = psycopg.connect(dsn("postgres"), autocommit=True)
        with cls.admin.cursor() as cur:
            cur.execute("SELECT version()")
            assert "PostgreSQL 18" in cur.fetchone()[0]
            for tenant in (TENANT_A, TENANT_B):
                cur.execute(
                    "INSERT INTO core.tenant VALUES "
                    "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                    (tenant,))
                digest = hashlib.sha256(
                    f"bl006-session-{tenant[-1]}".encode()).digest()
                cur.execute(
                    "INSERT INTO f05_03_private.session_grant "
                    "(digest,tenant_id,login_role,expires_at) VALUES "
                    "(%s,%s,'qisha_app',now()+interval '1 hour') "
                    "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                    "expires_at=EXCLUDED.expires_at", (digest, tenant))

    def app(self, tenant=TENANT_A):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session(%s)",
                     (f"bl006-session-{tenant[-1]}",))
        return conn

    def rebind(self, conn):
        conn.execute("SELECT app.bind_session('bl006-session-a')")

    def make_rule(self, conn):
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',%s,%s,%s)",
            (TENANT_A, rule_id, uuid.uuid4().int % 100000,
             json.dumps(CONTENT), DRAFTER))
        return rule_id

    def test_rls_and_sod_and_immutability(self):
        with self.app() as conn:
            rule_id = self.make_rule(conn)
            conn.commit()
            self.rebind(conn)
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "UPDATE decision.recommendation_rule_version "
                    "SET state='approved',approver_id=%s,"
                    "content_sha256=%s WHERE id=%s",
                    (DRAFTER, "a" * 64, rule_id))
            conn.rollback()
            self.rebind(conn)
            conn.execute(
                "UPDATE decision.recommendation_rule_version "
                "SET state='approved',approver_id=%s,"
                "content_sha256=%s WHERE id=%s",
                (APPROVER, "b" * 64, rule_id))
            conn.commit()
            self.rebind(conn)
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "UPDATE decision.recommendation_rule_version "
                    "SET content='{}' WHERE id=%s", (rule_id,))
            conn.rollback()
        with self.app(TENANT_B) as conn:
            count = conn.execute(
                "SELECT count(*) FROM "
                "decision.recommendation_rule_version").fetchone()[0]
            self.assertEqual(count, 0)

    def test_deterministic_draft_unique_and_audit_atomicity(self):
        with self.app() as conn:
            rule_id = self.make_rule(conn)
            conn.execute(
                "UPDATE decision.recommendation_rule_version "
                "SET state='approved',approver_id=%s,"
                "content_sha256=%s WHERE id=%s",
                (APPROVER, "c" * 64, rule_id))
            digest = hashlib.sha256(b"draft").hexdigest()
            conn.execute(
                "INSERT INTO decision.recommendation "
                "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
                "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
                (TENANT_A, digest[:32], rule_id, digest, EVIDENCE))
            event_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO decision.recommendation_audit_event "
                "(tenant_id,id,action,actor_id,recommendation_id,"
                "outcome) VALUES (%s,%s,'rec.generated',%s,%s,"
                "'succeeded')",
                (TENANT_A, event_id, DRAFTER, digest[:32]))
            conn.commit()
            self.rebind(conn)
            with self.assertRaises(psycopg.errors.UniqueViolation):
                conn.execute(
                    "INSERT INTO decision.recommendation "
                    "(tenant_id,id,cohort_id,rule_id,run_id,"
                    "draft_sha256,evidence) VALUES "
                    "(%s,%s,'c1',%s,'run1',%s,%s)",
                    (TENANT_A, digest[:32], rule_id, digest, EVIDENCE))
            conn.rollback()
            self.rebind(conn)
            # Audit failure rolls back a new draft in the same tx.
            digest2 = hashlib.sha256(b"draft2").hexdigest()
            conn.execute(
                "INSERT INTO decision.recommendation "
                "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
                "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
                (TENANT_A, digest2[:32], rule_id, digest2, EVIDENCE))
            with self.assertRaises(psycopg.errors.UniqueViolation):
                conn.execute(
                    "INSERT INTO decision.recommendation_audit_event "
                    "(tenant_id,id,action,actor_id,recommendation_id,"
                    "outcome) VALUES (%s,%s,'rec.generated',%s,%s,"
                    "'succeeded')",
                    (TENANT_A, event_id, DRAFTER, digest2[:32]))
            conn.rollback()
            count = self.admin.execute(
                "SELECT count(*) FROM decision.recommendation "
                "WHERE id=%s", (digest2[:32],)).fetchone()[0]
            self.assertEqual(count, 0)
