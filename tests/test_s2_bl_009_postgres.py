"""S2-BL-009 disposable PostgreSQL tests."""
import hashlib
import os
import unittest
import uuid

import psycopg

TENANT = "b0900000-0000-4000-8000-00000000000a"
OWNER = "b0900000-0000-4000-8000-000000000010"
REVIEWER = "b0900000-0000-4000-8000-000000000020"
PORT = os.getenv("QISHA_BL009_PG_PORT", "55437")


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL009_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl009PostgresTests(unittest.TestCase):
    def test_action_requires_accept_and_transitions(self):
        admin = psycopg.connect(dsn("postgres"), autocommit=True)
        with admin.cursor() as cur:
            cur.execute(
                "INSERT INTO core.tenant VALUES "
                "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                (TENANT,))
            digest = hashlib.sha256(b"bl009-session").digest()
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at", (digest, TENANT))
            cur.execute("SET session_replication_role = replica")
            accept_id, reject_id = str(uuid.uuid4()), str(uuid.uuid4())
            for rid, decision in ((accept_id, "accept"),
                                  (reject_id, "reject")):
                cur.execute(
                    "INSERT INTO decision.review "
                    "(tenant_id,id,recommendation_id,reviewer_id,"
                    "rule_drafted_by,generation_requested_by,decision,"
                    "reason_ref,draft_sha256,coi_result) VALUES "
                    "(%s,%s,'rec-' || %s,%s,%s,%s,%s,%s,%s,'clear')",
                    (TENANT, rid, decision, REVIEWER,
                     "b0900000-0000-4000-8000-000000000030",
                     "b0900000-0000-4000-8000-000000000040",
                     decision, "a" * 64, "b" * 64))
            rule_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO decision.recommendation_rule_version "
                "(tenant_id,id,rule_code,version,content,drafter_id,"
                "state,approver_id,content_sha256) VALUES "
                "(%s,%s,'R1',1,'{}',%s,'approved',%s,%s)",
                (TENANT, rule_id, OWNER, REVIEWER, "c" * 64))
            cur.execute(
                "INSERT INTO decision.recommendation "
                "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
                "evidence,state,review_cycle) VALUES "
                "(%s,'rec-accept','b0900000-0000-4000-8000-000000000099',%s,'run1',%s,'{}',"
                "'accepted',1)",
                (TENANT, rule_id, "b" * 64))
            cur.execute("SET session_replication_role = origin")
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl009-session')")
        cohort = "b0900000-0000-4000-8000-000000000099"
        insert = (
            "INSERT INTO decision.corrective_action "
            "(tenant_id,cohort_id,review_id,review_decision,owner_id,"
            "due_date,metric_code,instrument_version,skill_version,"
            "target_version,follow_up_start,follow_up_end) VALUES "
            "(%s,%s,%s,%s,%s,'2027-01-01','improvement','i1','s1',"
            "'t1','2027-02-01','2027-02-28') RETURNING id")
        with self.assertRaises(psycopg.Error):
            conn.execute(insert, (TENANT, cohort, reject_id,
                                  "accept", OWNER))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl009-session')")
        action_id = conn.execute(
            insert, (TENANT, cohort, accept_id, "accept",
                     OWNER)).fetchone()[0]
        conn.commit()
        conn.execute("SELECT app.bind_session('bl009-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.corrective_action SET state='done',"
                "version=2 WHERE id=%s", (action_id,))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl009-session')")
        conn.execute(
            "UPDATE decision.corrective_action "
            "SET state='in_progress',version=2 WHERE id=%s",
            (action_id,))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl009-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(insert, (TENANT, str(uuid.uuid4()),
                                  accept_id, "accept", OWNER))
        conn.rollback()
        # Historical accept superseded by cycle-2 rejection.
        with admin.cursor() as cur:
            cur.execute("SET session_replication_role = replica")
            cur.execute(
                "UPDATE decision.recommendation SET state='rejected',"
                "review_cycle=2 WHERE id='rec-accept'")
            cur.execute("SET session_replication_role = origin")
        conn.execute("SELECT app.bind_session('bl009-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(insert, (TENANT, cohort, accept_id,
                                  "accept", OWNER))
        conn.rollback()
        conn.close()
        admin.close()


if __name__ == "__main__":
    unittest.main()
