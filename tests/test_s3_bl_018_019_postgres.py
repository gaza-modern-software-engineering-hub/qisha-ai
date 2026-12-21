import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_BL018_PG"), "PG gated")
class AssessmentSurveyPostgresTests(unittest.TestCase):
    def test_rls_grains_and_closed_state(self):
        import hashlib
        import psycopg
        tenant = "11111111-1111-4111-8111-111111111111"
        other = "22222222-2222-4222-8222-222222222222"
        dsn = "host=127.0.0.1 port=55446 dbname=qisha_f05_03_test"
        with psycopg.connect(dsn + " user=postgres") as conn:
            for t in (tenant, other):
                conn.execute(
                    "INSERT INTO core.tenant VALUES "
                    "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING", (t,))
            conn.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour')",
                (hashlib.sha256(b"proof").digest(), tenant))
            conn.execute(
                "INSERT INTO assess.assessment_session VALUES "
                "(%s,'as-1','c-1','inst-1','occ-1','pn-1','open',1,"
                "now(),now()+interval '1 day')", (tenant,))
            conn.execute(
                "INSERT INTO assess.assessment_session VALUES "
                "(%s,'as-2','c-1','inst-1','occ-1','pn-1','open',1,"
                "now(),now()+interval '1 day')", (other,))
            conn.execute(
                "INSERT INTO assess.attempt VALUES "
                "(%s,'at-1','as-1','tip-1',1,'submitted')", (tenant,))
            conn.commit()
            with self.assertRaises(Exception):  # duplicate attempt_seq
                conn.execute(
                    "INSERT INTO assess.attempt VALUES "
                    "(%s,'at-2','as-1','tip-1',1,'started')", (tenant,))
            conn.rollback()
            with self.assertRaises(Exception):  # invalid state
                conn.execute(
                    "INSERT INTO assess.survey (tenant_id,survey_id,"
                    "cohort_id,instrument_version,purpose_notice_version,"
                    "state,closes_at) VALUES "
                    "(%s,'sv-1','c-1','sat-1','pn-s1','draft',now())",
                    (tenant,))
            conn.rollback()
            with self.assertRaises(Exception):  # FK to missing session
                conn.execute(
                    "INSERT INTO assess.attempt (tenant_id,attempt_id,"
                    "session_id,trainee_id,attempt_seq,state) VALUES "
                    "(%s,'at-9','as-missing','tip-1',1,'started')",
                    (tenant,))
            conn.rollback()
            conn.execute(
                "INSERT INTO assess.survey (tenant_id,survey_id,cohort_id,"
                "instrument_version,purpose_notice_version,state,"
                "closes_at) VALUES (%s,'sv-1','c-1','sat-1','pn-s1',"
                "'open',now()+interval '1 day')", (tenant,))
            conn.commit()
            with self.assertRaises(Exception):  # free-text answers refused
                conn.execute(
                    "INSERT INTO assess.survey_response (tenant_id,"
                    "response_id,survey_id,trainee_id,answers) VALUES "
                    "(%s,'sr-1','sv-1','tip-1',"
                    "'{\"q-1\": \"free text here\"}'::jsonb)", (tenant,))
            conn.rollback()
        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            count = conn.execute(
                "SELECT count(*) FROM assess.assessment_session"
            ).fetchone()[0]
            self.assertEqual(count, 1)  # cross-tenant invisible
            with self.assertRaises(Exception):  # SELECT-only app role
                conn.execute(
                    "INSERT INTO assess.survey (tenant_id,survey_id,"
                    "cohort_id,instrument_version,purpose_notice_version,"
                    "state,closes_at) VALUES "
                    "(%s,'sv-1','c-1','sat-1','pn-s1','open',now())",
                    (tenant,))
            conn.rollback()
