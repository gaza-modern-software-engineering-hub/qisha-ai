"""C-10 loop events, reopened review cycles and generation provenance."""

import os
import unittest
from uuid import uuid4

from psycopg import errors

from qisha.composition import create_postgres_decision_loop_command, create_postgres_review_publication_command
from qisha.modules.m08.generation_postgres import record_generation
from qisha.modules.m08.recommendations import RecommendationError
from qisha.modules.m09.review import ReviewError

import test_s2_bl_006_postgres as baseline
import test_s2_bl_008_coordination_postgres as coordination
import test_s2_bl_010_review_publication_postgres as publication


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1", "requires guarded C-10 PostgreSQL")
class DecisionLoopPostgresTests(unittest.TestCase):
    def setUp(self):
        prepared = coordination.Bl008CoordinationPostgresTests(
            methodName="test_c05_assignment_replay_and_c04_serialization")
        prepared.setUp()
        self.review = publication.ReviewPublicationPostgresTests(
            methodName="test_publishes_exact_current_review_and_atomic_audit")
        self.review.attach(prepared)
        self.fixture, self.coordination = prepared.fixture, prepared
        self.recommendation = self.review.recommendation
        self.requester = self.fixture.seed_link_actor(self.coordination.scope["cohort_id"])
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.review.registry.change(db, self.requester["user_id"], uuid4())
            db.execute("""
                INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
                VALUES (%s, %s, %s, %s, %s, 'reviewer', tstzrange(now() - interval '1 day', NULL))
                """, (self.review.tenant, uuid4(), self.review.reviewer.user_id,
                      self.coordination.scope["program_id"], self.coordination.scope["cohort_id"]))
        self.review.command = create_postgres_review_publication_command(
            connect=self.fixture.scoped_connection, prove_release=self.review._prove_release,
            validate_content=lambda _, reason, __: reason["code"] == "fixture")
        self.command = create_postgres_decision_loop_command(
            connect=self.fixture.scoped_connection, validate_reason=lambda _, reason: reason["code"] == "fixture")

    def generate(self, credentials=None):
        with baseline.connect() as db:
            self.fixture.bind(db)
            record_generation(db, session_proof=(credentials or self.requester)["session_proof"],
                              recommendation_id=self.recommendation)

    def event(self, event, version, code="fixture", credentials=None):
        return self.command.record(credentials or self.review.credentials, self.recommendation,
                                   {"event": event, "reason": {"code": code}}, if_match=version)

    def refused(self, expected, *arguments, **options):
        with self.assertRaises(ReviewError) as caught:
            self.event(*arguments, **options)
        self.assertEqual(caught.exception.code, expected)

    def query(self, statement, *values):
        with baseline.connect() as db:
            self.fixture.bind(db)
            return db.execute(statement, values).fetchall()

    def test_provenance_is_authenticated_first_and_required_for_review(self):
        with self.assertRaises(RecommendationError):
            self.generate(self.coordination.credentials)
        with self.assertRaises(RecommendationError):
            self.generate({"session_proof": "unknown"})
        self.generate()
        with self.assertRaises(errors.UniqueViolation):
            self.generate()
        self.assertEqual([(str(row[0]), *row[1:]) for row in self.query("""
            SELECT g.requested_by, e.event_type, e.actor_role FROM decision.recommendation_generation g
            JOIN audit.audit_event e ON (e.tenant_id, e.id) = (g.tenant_id, g.audit_event_id)
        """)], [(self.requester["user_id"], "rec.generated", "MEOfficer")])
        self.coordination._assign()
        self.assertEqual(self.review._publish()["decision"], "accept")

    def test_unrecorded_requester_blocks_review_and_cannot_be_added_later(self):
        self.coordination._assign()
        self.review._assert_error("review_authority_unavailable")
        with self.assertRaises(errors.CheckViolation):
            self.generate()

    def test_reopening_adds_a_reviewable_cycle_and_keeps_the_old_decision(self):
        self.generate()
        self.coordination._assign()
        self.refused("state_conflict", "close", '"1:1:0"')
        first = self.review._publish()
        self.refused("state_conflict", "reopen", '"1:1:0"')
        self.refused("invalid_request", "close", '"1:1:0"', code="unapproved")
        self.refused("review_forbidden", "close", '"1:1:0"', credentials=self.coordination.credentials)
        closed, tag = self.event("close", '"1:1:0"')
        self.assertEqual((closed["event"], closed["decided_by_role"], tag), ("close", "ExpertApprover", '"1:1:1"'))
        self.refused("version_conflict", "reopen", '"1:1:0"')
        self.refused("state_conflict", "close", tag)
        reopened, tag = self.event("reopen", tag)
        self.assertEqual(tag, '"1:2:2"')
        self.refused("state_conflict", "close", tag)
        self.assertEqual(self.query("""
            SELECT cycle, loop_event_id::text, previous_review_id::text FROM decision.review_cycle_opening
        """), [(2, reopened["id"], first["id"])])
        assigned = self.coordination._assign(version='"1:2:0"', key="second-cycle")
        self.assertEqual(assigned["version"], '"1:2:1"')
        second = self.review._publish()
        self.assertEqual([(str(row[0]), row[1]) for row in self.query(
            "SELECT id, review_cycle FROM decision.review ORDER BY review_cycle")],
            [(first["id"], 1), (second["id"], 2)])
        self.assertEqual(self.query("""
            SELECT event_type, reason_code, actor_id FROM audit.audit_event
            WHERE event_type LIKE 'loop.%%' ORDER BY occurred_at
        """), [(name, "fixture", self.review.reviewer.user_id) for name in ("loop.closed", "loop.reopened")])

    def test_stale_result_cannot_reopen_and_no_cycle_starts_without_reopening(self):
        self.generate()
        self.coordination._assign()
        self.review._publish()
        _, tag = self.event("close", '"1:1:0"')
        with self.assertRaises(errors.CheckViolation):
            self.query("""
                INSERT INTO decision.review_cycle (tenant_id, recommendation_id, cycle, draft_sha256, effective_version)
                VALUES (%s, %s, 2, %s, 1) RETURNING cycle
            """, self.review.tenant, self.recommendation, self.fixture.draft_hash)
        with self.assertRaises(errors.InsufficientPrivilege):
            self.query("DELETE FROM decision.decision_loop_event RETURNING id")
        self.query("INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale') "
                   "RETURNING state", self.review.tenant, self.fixture.link_run)
        self.refused("state_conflict", "reopen", tag)
        self.assertEqual(self.query("SELECT count(*) FROM decision.review_cycle"), [(1,)])

    def test_step_up_and_independence_are_required(self):
        self.generate()
        self.coordination._assign()
        self.review._publish()
        with baseline.connect() as db:
            self.fixture.bind(db)
            registry = self.review.registry
            prior = registry.resolve(db, self.requester["user_id"])
            registry.change(db, self.requester["user_id"], self.review.reviewer.person_id, "correct", prior.binding_id)
        self.refused("review_forbidden", "close", '"1:1:0"')
        with baseline.connect() as db:
            db.execute("UPDATE core.session SET step_up_expires_at = now() - interval '1 minute' WHERE id = %s",
                       (self.review.credentials["session_id"],))
        self.refused("step_up_required", "close", '"1:1:0"')
        self.assertEqual(self.review._denials(), [
            self.review._denial("separation_of_duties", coi="conflict"),
            self.review._denial("step_up_required", resource=False)])
