"""Guarded PostgreSQL checks for the inactive corrective-action foundation."""
import os
import unittest

from psycopg import errors

import test_s2_bl_006_postgres as baseline
import test_s2_bl_008_postgres as review_fixture


@unittest.skipUnless(os.getenv("QISHA_BL009_PG") == "1", "requires -CorrectiveActions")
class Bl009PostgresTests(unittest.TestCase):
    def setUp(self):
        self.review_fixture = review_fixture.Bl008PostgresTests(
            methodName="test_current_assignment_binds_decision_and_history_is_immutable",
        )
        self.review_fixture.setUp()
        self.fixture = self.review_fixture.fixture

    def test_non_owner_has_no_read_or_write_path(self):
        with baseline.connect("qisha_app") as db:
            self.fixture.bind(db, role="qisha_app")
            self.assertEqual(db.execute("""
                SELECT current_user, NOT rolsuper, NOT rolbypassrls,
                       NOT pg_has_role(current_user, 'qisha_f05_03_owner', 'MEMBER')
                FROM pg_roles WHERE rolname = current_user
                """).fetchone(), ("qisha_app", True, True, True))
            self.assertEqual(db.execute("""
                SELECT relrowsecurity, relforcerowsecurity,
                       NOT has_table_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE'),
                       NOT has_any_column_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE')
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'decision' AND c.relname = 'corrective_action'
                """).fetchone(), (True, True, True, True))
            for statement in (
                "SELECT id FROM decision.corrective_action",
                "INSERT INTO decision.corrective_action DEFAULT VALUES",
                "UPDATE decision.corrective_action SET due_date = CURRENT_DATE",
                "DELETE FROM decision.corrective_action",
            ):
                with self.subTest(statement=statement):
                    with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                        db.execute(statement)

    def test_owner_is_subject_to_forced_tenant_policy(self):
        with baseline.connect() as db:
            self.fixture.bind(db, self.fixture.other_tenant)
            self.assertEqual(db.execute("""
                SELECT current_user, app.current_tenant(),
                       row_security_active('decision.corrective_action')
                """).fetchone(), (baseline.OWNER, self.fixture.other_tenant, True))
            self.assertEqual(db.execute("""
                SELECT roles::text, qual, with_check
                FROM pg_policies
                WHERE schemaname = 'decision' AND tablename = 'corrective_action'
                """).fetchall(), [
                    ("{qisha_f05_03_owner}", "(tenant_id = app.current_tenant())",
                     "(tenant_id = app.current_tenant())"),
                ])

    def test_recorded_accept_does_not_authorize_create(self):
        review = self.review_fixture
        review.seed()
        with baseline.connect() as db:
            self.fixture.bind(db)
            review.cycle(db)
            review.assign(db)
            review_id = review.decide(db)

        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT decision FROM decision.review WHERE (tenant_id, id) = (%s, %s)
                """, (self.fixture.tenant, review_id)).fetchone(), ("accept",))
            with self.assertRaisesRegex(
                errors.InsufficientPrivilege, "Authoritative current corrective-action decision unavailable",
            ), db.transaction():
                db.execute("""
                    INSERT INTO decision.corrective_action (
                        tenant_id, program_id, cohort_id, group_id, recommendation_id,
                        review_id, review_cycle, effective_version, draft_sha256,
                        evidence_link_id, run_id, owner_id, due_date, metric_code,
                        instrument_version, skill_version, follow_up_start, follow_up_end
                    )
                    SELECT r.tenant_id, r.program_id, r.cohort_id, run.group_id, r.id,
                           d.id, c.cycle, c.effective_version, c.draft_sha256,
                           c.evidence_link_id, r.run_id, d.reviewer_id, CURRENT_DATE,
                           'improvement_pp', 'synthetic-instrument', 'synthetic-skill',
                           CURRENT_DATE, CURRENT_DATE
                    FROM decision.recommendation r
                    JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
                    JOIN decision.review d ON (d.tenant_id, d.recommendation_id) = (r.tenant_id, r.id)
                    JOIN decision.review_cycle c ON (c.tenant_id, c.recommendation_id, c.cycle)
                        = (d.tenant_id, d.recommendation_id, d.review_cycle)
                    WHERE (d.tenant_id, d.id) = (%s, %s)
                    """, (self.fixture.tenant, review_id))
            self.assertEqual(db.execute("SELECT count(*) FROM decision.corrective_action").fetchone(), (0,))