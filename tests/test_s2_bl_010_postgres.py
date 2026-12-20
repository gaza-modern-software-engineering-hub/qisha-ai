"""S2-BL-009 disposable PostgreSQL tests."""
import hashlib
import os
import unittest
import uuid

import psycopg

TENANT = "b1000000-0000-4000-8000-00000000000a"
OWNER = "b1000000-0000-4000-8000-000000000010"
REVIEWER = "b1000000-0000-4000-8000-000000000020"
PORT = os.getenv("QISHA_BL010_PG_PORT", "55438")


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl010PostgresTests(unittest.TestCase):
    def test_action_requires_accept_and_transitions(self):
        admin = psycopg.connect(dsn("postgres"), autocommit=True)
        with admin.cursor() as cur:
            cur.execute(
                "INSERT INTO core.tenant VALUES "
                "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                (TENANT,))
            digest = hashlib.sha256(b"bl010-session").digest()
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
                     "b1000000-0000-4000-8000-000000000030",
                     "b1000000-0000-4000-8000-000000000040",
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
                "(%s,'rec-accept','b1000000-0000-4000-8000-000000000099',%s,'run1',%s,'{}',"
                "'accepted',1)",
                (TENANT, rule_id, "b" * 64))
            cur.execute("SET session_replication_role = origin")
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl010-session')")
        cohort = "b1000000-0000-4000-8000-000000000099"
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
        conn.execute("SELECT app.bind_session('bl010-session')")
        action_id = conn.execute(
            insert, (TENANT, cohort, accept_id, "accept",
                     OWNER)).fetchone()[0]
        conn.commit()
        conn.execute("SELECT app.bind_session('bl010-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.corrective_action SET state='done',"
                "version=2 WHERE id=%s", (action_id,))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl010-session')")
        conn.execute(
            "UPDATE decision.corrective_action "
            "SET state='in_progress',version=2 WHERE id=%s",
            (action_id,))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl010-session')")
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
        conn.execute("SELECT app.bind_session('bl010-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(insert, (TENANT, cohort, accept_id,
                                  "accept", OWNER))
        conn.rollback()
        # Single follow-up per action+indicator.
        conn.execute("SELECT app.bind_session('bl010-session')")
        fu = ("INSERT INTO decision.follow_up "
              "(tenant_id,action_id,metric_code,baseline_run_id,"
              "window_start,window_end) VALUES "
              "(%s,%s,'improvement','base','2027-02-01',"
              "'2027-02-28')")
        conn.execute(fu, (TENANT, action_id))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl010-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(fu, (TENANT, action_id))
        conn.rollback()
        # Loop close/reopen bound to loop events.
        with admin.cursor() as cur:
            cur.execute("SET session_replication_role = replica")
            cur.execute(
                "UPDATE decision.recommendation SET state='accepted',"
                "review_cycle=1 WHERE id='rec-accept'")
            cur.execute("SET session_replication_role = origin")
        conn.execute("SELECT app.bind_session('bl010-session')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.recommendation SET state='closed' "
                "WHERE id='rec-accept'")
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl010-session')")
        conn.execute(
            "INSERT INTO decision.decision_loop_event "
            "(tenant_id,recommendation_id,event,reason_ref,"
            "review_cycle) VALUES (%s,'rec-accept','close',%s,1)",
            (TENANT, "d" * 64))
        conn.execute(
            "UPDATE decision.recommendation SET state='closed' "
            "WHERE id='rec-accept'")
        conn.commit()
        conn.execute("SELECT app.bind_session('bl010-session')")
        conn.execute(
            "INSERT INTO decision.decision_loop_event "
            "(tenant_id,recommendation_id,event,reason_ref,"
            "review_cycle) VALUES (%s,'rec-accept','reopen',%s,2)",
            (TENANT, "e" * 64))
        conn.execute(
            "UPDATE decision.recommendation "
            "SET state='needs_re_review',review_cycle=2 "
            "WHERE id='rec-accept'")
        conn.commit()
        conn.close()
        admin.close()


if __name__ == "__main__":
    unittest.main()
