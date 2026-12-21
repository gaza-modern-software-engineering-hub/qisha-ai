"""Guarded PostgreSQL tests for the private review storage foundation."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

from psycopg import errors, sql

import test_s2_bl_006_postgres as baseline
import test_s2_bl_007_postgres as abstention


TABLES = ("review_cycle", "review_assignment", "escalation", "review", "review_reason")


@unittest.skipUnless(os.getenv("QISHA_BL008_PG") == "1", "requires -Reviews")
class Bl008PostgresTests(unittest.TestCase):
    def setUp(self):
        self.fixture = baseline.Bl006PostgresTests(
            methodName="test_draft_evidence_matches_current_m06_provenance",
        )
        self.fixture.setUp()
        self.reviewer = uuid4()
        self.alternate = uuid4()
        self.assigner = uuid4()

    def seed(self):
        self.fixture.prepare_draft()
        self.tenant = self.fixture.tenant
        self.rec = self.fixture.link_scope["id"]

    def cycle(self, db, *, rec=None, digest=None, version=1, link=None):
        db.execute("""
            INSERT INTO decision.review_cycle (
                tenant_id, recommendation_id, cycle, draft_sha256, effective_version, evidence_link_id
            ) VALUES (%s, %s, 1, %s, %s, %s)
            """, (self.tenant, rec or self.rec, digest or self.fixture.draft_hash, version, link))

    def assign(self, db, *, reviewer=None, sequence=1):
        db.execute("""
            INSERT INTO decision.review_assignment (
                tenant_id, recommendation_id, cycle, sequence, reviewer_id, assigned_by
            ) VALUES (%s, %s, 1, %s, %s, %s)
            """, (self.tenant, self.rec, sequence, reviewer or self.reviewer, self.assigner))

    def decide(self, db, *, reviewer=None, sequence=1, reason=True):
        review = db.execute("""
            INSERT INTO decision.review (
                tenant_id, recommendation_id, review_cycle, assignment_sequence, reviewer_id, decision
            ) VALUES (%s, %s, 1, %s, %s, 'accept') RETURNING id
            """, (self.tenant, self.rec, sequence, reviewer or self.reviewer)).fetchone()[0]
        if reason:
            db.execute("""
                INSERT INTO decision.review_reason (tenant_id, review_id, reason_code, reason_note)
                VALUES (%s, %s, 'test-code', 'Restricted reason')
                """, (self.tenant, review))
        return review

    def test_non_owner_has_no_read_or_write_path(self):
        with baseline.connect("qisha_app") as db:
            self.fixture.bind(db, role="qisha_app")
            self.assertEqual(db.execute("""
                SELECT current_user, NOT rolsuper, NOT rolbypassrls,
                       NOT pg_has_role(current_user, 'qisha_f05_03_owner', 'MEMBER')
                FROM pg_roles WHERE rolname = current_user
                """).fetchone(), ("qisha_app", True, True, True))
            for table in TABLES:
                with self.subTest(table=table):
                    self.assertEqual(db.execute("""
                        SELECT relrowsecurity, relforcerowsecurity,
                               NOT has_table_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
                        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'decision' AND c.relname = %s
                        """, (table,)).fetchone(), (True, True, True))
                    qualified = sql.Identifier("decision", table)
                    with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                        db.execute(sql.SQL("SELECT 1 FROM {}").format(qualified))
                    with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                        db.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES").format(qualified))

    def test_current_assignment_binds_decision_and_history_is_immutable(self):
        self.seed()
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.cycle(db)
            db.execute("""
                INSERT INTO decision.escalation (tenant_id, recommendation_id, cycle, reason_code, raised_by)
                VALUES (%s, %s, 1, 'reviewer_disagreement', %s)
                """, (self.tenant, self.rec, self.assigner))
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.assign(db, reviewer=self.fixture.drafter)
            self.assign(db)
            self.assign(db, reviewer=self.alternate, sequence=2)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.decide(db)
            with self.assertRaises(errors.ForeignKeyViolation), db.transaction():
                self.decide(db, sequence=2)
            review = self.decide(db, reviewer=self.alternate, sequence=2)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.assign(db, sequence=3)
            for table in TABLES:
                with self.subTest(table=table):
                    qualified = sql.Identifier("decision", table)
                    with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                        db.execute(sql.SQL("DELETE FROM {} WHERE tenant_id = %s").format(qualified),
                                   (self.tenant,))
            self.assertEqual(db.execute("""
                SELECT reason_note FROM decision.review_reason WHERE review_id = %s
                """, (review,)).fetchone(), ("Restricted reason",))
        # The accepted provenance fixture resets the disposable tenant tables.
        with baseline.connect() as db:
            db.execute("""
                INSERT INTO core.tenant VALUES (%s, 'L2', 'L2 SYNTHETIC')
                """, (self.fixture.other_tenant,))
        self.fixture.add_proof(self.fixture.other_tenant, "postgres")
        with baseline.connect() as db:
            self.fixture.bind(db, self.fixture.other_tenant)
            self.assertIsNone(db.execute("""
                SELECT 1 FROM decision.review_reason WHERE (tenant_id, review_id) = (%s, %s)
                """, (self.tenant, review)).fetchone())

    def test_effective_version_and_exact_feedback_link(self):
        self.seed()
        with baseline.connect() as db:
            self.fixture.bind(db)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.cycle(db, digest="0" * 64)
            self.cycle(db)
            self.assign(db)
            link = db.execute("""
                INSERT INTO decision.recommendation_evidence
                    (tenant_id, recommendation_id, draft_version, actor_id, kind)
                VALUES (%s, %s, 1, %s, 'no_feedback_evidence') RETURNING id
                """, (self.tenant, self.rec, self.assigner)).fetchone()[0]
            self.assertIsNotNone(link)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.decide(db)

    def test_terminal_abstention_cannot_open_cycle(self):
        helper = abstention.Bl007PostgresTests(methodName="test_one_immutable_event_and_no_evidence_link")
        helper.fixture = self.fixture
        helper.seed()
        self.tenant = self.fixture.tenant
        self.rec = self.fixture.link_scope["id"]
        with baseline.connect() as db:
            self.fixture.bind(db)
            rec, = helper.insert_abstention(db)
            digest, = db.execute("SELECT draft_sha256 FROM decision.recommendation WHERE id = %s",
                                 (rec,)).fetchone()
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.cycle(db, rec=rec, digest=digest)

    def test_missing_reason_rolls_back_and_concurrent_decisions_serialize(self):
        self.seed()
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.cycle(db)
            self.assign(db)
        with closing(baseline.connect()) as db:
            with self.assertRaises(errors.ForeignKeyViolation), db.transaction():
                self.fixture.bind(db)
                self.decide(db, reason=False)
        ready = Barrier(2, timeout=10)

        def compete():
            try:
                with baseline.connect() as db:
                    self.fixture.bind(db)
                    ready.wait()
                    result = self.decide(db)
                return result
            except errors.CheckViolation:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            committed = [outcome for outcome in workers.map(lambda _: compete(), range(2)) if outcome]
        self.assertEqual(len(committed), 1)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT r.id FROM decision.review r JOIN decision.review_reason p
                ON (r.tenant_id, r.id) = (p.tenant_id, p.review_id)
                WHERE r.recommendation_id = %s
                """, (self.rec,)).fetchall(), [(committed[0],)])
