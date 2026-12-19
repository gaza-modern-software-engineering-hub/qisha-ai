"""S2-BL-008 disposable PostgreSQL tests for migration 017."""
import hashlib
import json
import os
import unittest
import uuid

import psycopg

TENANT = "b0800000-0000-4000-8000-00000000000a"
DRAFTER = "b0800000-0000-4000-8000-000000000030"
APPROVER = "b0800000-0000-4000-8000-000000000040"
REVIEWER = "b0800000-0000-4000-8000-000000000050"
PORT = os.getenv("QISHA_BL008_PG_PORT", "55435")
CONTENT = {"rule_code": "R1", "metric": "attainment_pct",
           "operator": "lt", "threshold": "10",
           "coverage_threshold": "50",
           "output_type": "training_action",
           "template_en": "Consider practice.", "template_ar": "تدريب"}
EVIDENCE = json.dumps({"metric": "attainment_pct", "observed": "5",
                       "denominator": 20, "coverage_pct": "80",
                       "instrument_version": "v1", "rule_version": 1,
                       "period": "2030-Q1", "limitations": "L2",
                       "claim_type": "descriptive", "run_id": "run1"})


def dsn(user):
    return (f"host=127.0.0.1 port={PORT} dbname=qisha_f05_03_test "
            f"user={user}")


@unittest.skipUnless(os.getenv("QISHA_BL008_PG") == "1",
                     "requires disposable PostgreSQL")
class Bl008PostgresTests(unittest.TestCase):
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
            digest = hashlib.sha256(b"bl008-session-a").digest()
            cur.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour') "
                "ON CONFLICT (digest) DO UPDATE SET revoked_at=NULL,"
                "expires_at=EXCLUDED.expires_at", (digest, TENANT))

    def test_coi_checks_and_escalation(self):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',8,%s,%s)",
            (TENANT, rule_id, json.dumps(CONTENT), DRAFTER))
        conn.execute(
            "UPDATE decision.recommendation_rule_version "
            "SET state='approved',approver_id=%s,content_sha256=%s "
            "WHERE id=%s", (APPROVER, "e" * 64, rule_id))
        digest = hashlib.sha256(b"draft8").hexdigest()
        conn.execute(
            "INSERT INTO decision.recommendation "
            "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
            "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
            (TENANT, digest[:32], rule_id, digest, EVIDENCE))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        # COI: drafter cannot review (row CHECK).
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "INSERT INTO decision.review "
                "(tenant_id,recommendation_id,reviewer_id,"
                "rule_drafted_by,generation_requested_by,decision,"
                "reason_ref,draft_sha256,coi_result) VALUES "
                "(%s,%s,%s,%s,%s,'accept',%s,%s,'clear')",
                (TENANT, digest[:32], DRAFTER, DRAFTER, APPROVER,
                 "f" * 64, digest))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='pending_review',assigned_reviewer_id=%s "
            "WHERE id=%s", (REVIEWER, digest[:32]))
        conn.execute(
            "INSERT INTO decision.review "
            "(tenant_id,recommendation_id,reviewer_id,"
            "rule_drafted_by,generation_requested_by,decision,"
            "reason_ref,draft_sha256,coi_result) VALUES "
            "(%s,%s,%s,%s,%s,'accept',%s,%s,'clear')",
            (TENANT, digest[:32], REVIEWER, DRAFTER, APPROVER,
             "f" * 64, digest))
        conn.execute(
            "INSERT INTO decision.escalation "
            "(tenant_id,recommendation_id,reason_code,state,"
            "raised_by) VALUES (%s,%s,'no_eligible_reviewer',"
            "'pending_reviewer',%s)",
            (TENANT, digest[:32], APPROVER))
        conn.commit()
        conn.close()

    def test_no_approval_without_review_row(self):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',9,%s,%s)",
            (TENANT, rule_id, json.dumps(CONTENT), DRAFTER))
        conn.execute(
            "UPDATE decision.recommendation_rule_version "
            "SET state='approved',approver_id=%s,content_sha256=%s "
            "WHERE id=%s", (APPROVER, "e" * 64, rule_id))
        digest = hashlib.sha256(b"draft9").hexdigest()
        rec_id = digest[:32]
        conn.execute(
            "INSERT INTO decision.recommendation "
            "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
            "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
            (TENANT, rec_id, rule_id, digest, EVIDENCE))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        # Direct approval without a human review row must fail.
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.recommendation SET "
                "state='accepted' WHERE id=%s", (rec_id,))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='pending_review',assigned_reviewer_id=%s "
            "WHERE id=%s", (REVIEWER, rec_id))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.recommendation SET "
                "state='accepted' WHERE id=%s", (rec_id,))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        # With a valid review row the transition succeeds.
        conn.execute(
            "INSERT INTO decision.review "
            "(tenant_id,recommendation_id,reviewer_id,"
            "rule_drafted_by,generation_requested_by,decision,"
            "reason_ref,draft_sha256,coi_result) VALUES "
            "(%s,%s,%s,%s,%s,'accept',%s,%s,'clear')",
            (TENANT, rec_id, REVIEWER, DRAFTER, APPROVER,
             "a" * 64, digest))
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='accepted' WHERE id=%s", (rec_id,))
        conn.commit()
        conn.close()

    def test_previous_review_cannot_authorize_new_cycle(self):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',10,%s,%s)",
            (TENANT, rule_id, json.dumps(CONTENT), DRAFTER))
        conn.execute(
            "UPDATE decision.recommendation_rule_version "
            "SET state='approved',approver_id=%s,content_sha256=%s "
            "WHERE id=%s", (APPROVER, "e" * 64, rule_id))
        digest = hashlib.sha256(b"draft10").hexdigest()
        rec_id = digest[:32]
        conn.execute(
            "INSERT INTO decision.recommendation "
            "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
            "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
            (TENANT, rec_id, rule_id, digest, EVIDENCE))
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='pending_review',assigned_reviewer_id=%s "
            "WHERE id=%s", (REVIEWER, rec_id))
        conn.execute(
            "INSERT INTO decision.review "
            "(tenant_id,recommendation_id,reviewer_id,"
            "rule_drafted_by,generation_requested_by,decision,"
            "reason_ref,draft_sha256,coi_result,review_cycle) "
            "VALUES (%s,%s,%s,%s,%s,'accept',%s,%s,'clear',1)",
            (TENANT, rec_id, REVIEWER, DRAFTER, APPROVER,
             "a" * 64, digest))
        conn.execute(
            "UPDATE decision.recommendation SET state='accepted' "
            "WHERE id=%s", (rec_id,))
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='needs_re_review',review_cycle=review_cycle+1 "
            "WHERE id=%s", (rec_id,))
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='pending_review' WHERE id=%s", (rec_id,))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        # Same reviewer, previous decision: must fail.
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.recommendation SET "
                "state='accepted' WHERE id=%s", (rec_id,))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        # Fresh decision in the new cycle succeeds; history kept.
        conn.execute(
            "INSERT INTO decision.review "
            "(tenant_id,recommendation_id,reviewer_id,"
            "rule_drafted_by,generation_requested_by,decision,"
            "reason_ref,draft_sha256,coi_result,review_cycle) "
            "VALUES (%s,%s,%s,%s,%s,'accept',%s,%s,'clear',2)",
            (TENANT, rec_id, REVIEWER, DRAFTER, APPROVER,
             "b" * 64, digest))
        conn.execute(
            "UPDATE decision.recommendation SET state='accepted' "
            "WHERE id=%s", (rec_id,))
        count = conn.execute(
            "SELECT count(*) FROM decision.review "
            "WHERE recommendation_id=%s", (rec_id,)).fetchone()[0]
        self.assertEqual(count, 2)
        conn.commit()
        conn.close()

    def test_future_or_past_cycle_review_refused(self):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',11,%s,%s)",
            (TENANT, rule_id, json.dumps(CONTENT), DRAFTER))
        conn.execute(
            "UPDATE decision.recommendation_rule_version "
            "SET state='approved',approver_id=%s,content_sha256=%s "
            "WHERE id=%s", (APPROVER, "e" * 64, rule_id))
        digest = hashlib.sha256(b"draft11").hexdigest()
        rec_id = digest[:32]
        conn.execute(
            "INSERT INTO decision.recommendation "
            "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
            "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
            (TENANT, rec_id, rule_id, digest, EVIDENCE))
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='pending_review',assigned_reviewer_id=%s "
            "WHERE id=%s", (REVIEWER, rec_id))
        conn.commit()
        for cycle in (2, 0):
            conn.execute("SELECT app.bind_session('bl008-session-a')")
            with self.assertRaises(psycopg.Error):
                conn.execute(
                    "INSERT INTO decision.review "
                    "(tenant_id,recommendation_id,reviewer_id,"
                    "rule_drafted_by,generation_requested_by,"
                    "decision,reason_ref,draft_sha256,coi_result,"
                    "review_cycle) VALUES "
                    "(%s,%s,%s,%s,%s,'accept',%s,%s,'clear',%s)",
                    (TENANT, rec_id, REVIEWER, DRAFTER, APPROVER,
                     "c" * 64, digest, cycle))
            conn.rollback()
        # Cycle cannot change outside re-review transition.
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "UPDATE decision.recommendation SET review_cycle=5 "
                "WHERE id=%s", (rec_id,))
        conn.rollback()
        conn.close()


    def test_initial_cycle_and_one_decision_per_cycle(self):
        conn = psycopg.connect(dsn("qisha_app"))
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        rule_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO decision.recommendation_rule_version "
            "(tenant_id,id,rule_code,version,content,drafter_id) "
            "VALUES (%s,%s,'R1',12,%s,%s)",
            (TENANT, rule_id, json.dumps(CONTENT), DRAFTER))
        conn.execute(
            "UPDATE decision.recommendation_rule_version "
            "SET state='approved',approver_id=%s,content_sha256=%s "
            "WHERE id=%s", (APPROVER, "e" * 64, rule_id))
        digest = hashlib.sha256(b"draft12").hexdigest()
        rec_id = digest[:32]
        conn.commit()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "INSERT INTO decision.recommendation "
                "(tenant_id,id,cohort_id,rule_id,run_id,"
                "draft_sha256,evidence,review_cycle) VALUES "
                "(%s,%s,'c1',%s,'run1',%s,%s,999)",
                (TENANT, rec_id, rule_id, digest, EVIDENCE))
        conn.rollback()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        conn.execute(
            "INSERT INTO decision.recommendation "
            "(tenant_id,id,cohort_id,rule_id,run_id,draft_sha256,"
            "evidence) VALUES (%s,%s,'c1',%s,'run1',%s,%s)",
            (TENANT, rec_id, rule_id, digest, EVIDENCE))
        conn.execute(
            "UPDATE decision.recommendation SET "
            "state='pending_review',assigned_reviewer_id=%s "
            "WHERE id=%s", (REVIEWER, rec_id))
        conn.execute(
            "INSERT INTO decision.review "
            "(tenant_id,recommendation_id,reviewer_id,"
            "rule_drafted_by,generation_requested_by,decision,"
            "reason_ref,draft_sha256,coi_result,review_cycle) "
            "VALUES (%s,%s,%s,%s,%s,'accept',%s,%s,'clear',1)",
            (TENANT, rec_id, REVIEWER, DRAFTER, APPROVER,
             "d" * 64, digest))
        conn.commit()
        conn.execute("SELECT app.bind_session('bl008-session-a')")
        with self.assertRaises(psycopg.Error):
            conn.execute(
                "INSERT INTO decision.review "
                "(tenant_id,recommendation_id,reviewer_id,"
                "rule_drafted_by,generation_requested_by,decision,"
                "reason_ref,draft_sha256,coi_result,review_cycle) "
                "VALUES (%s,%s,%s,%s,%s,'reject',%s,%s,'clear',1)",
                (TENANT, rec_id, REVIEWER, DRAFTER, APPROVER,
                 "e" * 64, digest))
        conn.rollback()
        conn.close()
