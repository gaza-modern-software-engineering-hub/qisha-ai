"""Guarded checks for the inactive S2-BL-010 storage."""
import os
import unittest

from psycopg import errors, sql

import test_s2_bl_006_postgres as baseline
import test_s2_bl_008_postgres as review_fixture


TABLES = ("follow_up", "follow_up_outcome", "decision_loop_event")


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1", "requires migration 024")
class Bl010PostgresTests(unittest.TestCase):
    def setUp(self):
        review = review_fixture.Bl008PostgresTests(
            methodName="test_current_assignment_binds_decision_and_history_is_immutable",
        )
        review.setUp()
        self.fixture = review.fixture

    def test_non_owner_cannot_access_follow_up_storage(self):
        with baseline.connect("qisha_app") as db:
            self.fixture.bind(db, role="qisha_app")
            self.assertEqual(db.execute("""
                SELECT current_user, NOT rolsuper, NOT rolbypassrls,
                       NOT pg_has_role(current_user, 'qisha_f05_03_owner', 'MEMBER')
                FROM pg_roles WHERE rolname = current_user
                """).fetchone(), ("qisha_app", True, True, True))
            for table in TABLES:
                relation = sql.Identifier("decision", table)
                for operation in (
                    sql.SQL("SELECT * FROM {}"),
                    sql.SQL("INSERT INTO {} DEFAULT VALUES"),
                    sql.SQL("UPDATE {} SET tenant_id = tenant_id"),
                    sql.SQL("DELETE FROM {}"),
                ):
                    with self.subTest(table=table, operation=operation):
                        with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                            db.execute(operation.format(relation))

    def test_owner_is_subject_to_forced_scope_and_cannot_insert(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            for table in TABLES:
                with self.subTest(table=table):
                    relation = sql.Identifier("decision", table)
                    self.assertEqual(db.execute("""
                        SELECT relrowsecurity, relforcerowsecurity, row_security_active(oid)
                        FROM pg_class WHERE oid = %s::regclass
                        """, (f"decision.{table}",)).fetchone(), (True, True, True))
                    with self.assertRaisesRegex(
                        errors.InsufficientPrivilege, "Authoritative follow-up command unavailable",
                    ), db.transaction():
                        db.execute(sql.SQL("INSERT INTO {} (tenant_id) VALUES (%s)").format(
                            relation,
                        ), (self.fixture.tenant,))
                    self.assertEqual(
                        db.execute(sql.SQL("SELECT count(*) FROM {}").format(relation)).fetchone(),
                        (0,),
                    )

    def test_private_history_keeps_insert_and_immutability_guards_enabled(self):
        with baseline.connect() as db:
            for table in TABLES:
                with self.subTest(table=table):
                    self.assertEqual(db.execute("""
                        SELECT t.tgname, t.tgenabled, p.proname
                        FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid
                        WHERE t.tgrelid = %s::regclass AND NOT t.tgisinternal
                        ORDER BY t.tgname
                        """, (f"decision.{table}",)).fetchall(), [
                            ("command_required", "O", "guard_loop_event" if table == "decision_loop_event"
                             else "reject_unbound_follow_up"),
                            ("immutable_history", "O", "reject_recommendation_history_change"),
                            *([("reason_approved", "O", "guard_approved_reason")]
                              if table == "decision_loop_event" else []),
                        ])
