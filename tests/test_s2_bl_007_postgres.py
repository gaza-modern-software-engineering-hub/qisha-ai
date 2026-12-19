"""S2-BL-007 disposable PostgreSQL tests for migration 016."""
import hashlib
import json
import os
import unittest
import uuid

import psycopg

TENANT = "b0700000-0000-4000-8000-00000000000a"
DRAFTER = "b0700000-0000-4000-8000-000000000030"
APPROVER = "b0700000-0000-4000-8000-000000000040"
PORT = os.getenv("QISHA_BL007_PG_PORT", "55434")
CONTENT = {"rule_code": "R1", "metric": "attainment_pct",
           "operator": "lt", "threshold": "10",
           "coverage_threshold": "50",
           "output_type": "training_action",
           "template_en": "Consider practice.", "template_ar": "تدريب"}


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL007_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl007PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = psycopg.connect(dsn("postgres"), autocommit=True)
        with cls.admin.cursor() as cur:
            cur.execute("SELECT version()")
            assert "PostgreSQL 18" in cur.fetchone()[0]
            cur.execute(
                "INSERT INTO core.tenant VALUES "
                "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                (TENANT,))
            digest = hashlib.sha256(b"bl007-session-a").digest()
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at", (digest, TENANT))

    def test_abstention_safe_and_status_event(self):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl007-session-a')")
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',7,%s,%s)",
            (TENANT, rule_id, json.dumps(CONTENT), DRAFTER))
        conn.execute(
            "UPDATE decision.recommendation_rule_version "
            "SET state='approved',approver_id=%s,content_sha256=%s "
            "WHERE id=%s", (APPROVER, "d" * 64, rule_id))
        digest = hashlib.sha256(b"abstain").hexdigest()
        conn.execute(
            "INSERT INTO decision.recommendation "
            "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
            "evidence,state,reason_code) VALUES "
            "(%s,%s,'c1',%s,'run1',%s,%s,'abstained',"
            "'no_approved_target')",
            (TENANT, digest[:32], rule_id, digest,
             json.dumps({"claim_type": "descriptive"})))
        conn.execute(
            "INSERT INTO decision.recommendation_status_event "
            "(tenant_id,recommendation_id,to_state,reason_code) "
            "VALUES (%s,%s,'abstained','no_approved_target')",
            (TENANT, digest[:32]))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl007-session-a')")
        # Hidden values in an abstention are refused.
        digest2 = hashlib.sha256(b"abstain2").hexdigest()
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "INSERT INTO decision.recommendation "
                "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
                "evidence,state,reason_code) VALUES "
                "(%s,%s,'c1',%s,'run1',%s,%s,'abstained',"
                "'insufficient_coverage')",
                (TENANT, digest2[:32], rule_id, digest2,
                 json.dumps({"observed": "5"})))
        conn.rollback()
        conn.close()
