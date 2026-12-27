"""Guarded C-05/C-07 tests using canonical M01/M02 and real M12 storage."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
import os
from threading import Barrier
import unittest
from uuid import uuid4

from psycopg import errors

from qisha.composition import create_postgres_reviewer_coordination
from qisha.modules.m02.ports import create_postgres_coordination_authority
from qisha.modules.m03.ports import create_postgres_staff_reader
from qisha.modules.m09.coordination_postgres import (
    CoordinationDisclosureProof, CoordinationPostgres, coordination_release_digest,
)
from qisha.modules.m09.review import ReviewContext, ReviewError, Reviewer, ReviewerAssignment, ReviewScope
from qisha.modules.m12.ports import append_postgres_event

import test_s2_bl_006_postgres as baseline


@unittest.skipUnless(os.getenv("QISHA_BL008_PG") == "1", "requires -Reviews")
class Bl008CoordinationPostgresTests(unittest.TestCase):
    def setUp(self):
        self.fixture = baseline.Bl006PostgresTests(
            methodName="test_draft_evidence_matches_current_m06_provenance",
        )
        self.fixture.setUp()
        self.fixture.prepare_draft()
        self.scope = self.fixture.link_scope
        self.tenant = self.fixture.tenant
        self.actor, self.actor_person = str(uuid4()), str(uuid4())
        self.reviewer = Reviewer(str(uuid4()), str(uuid4()), "ExpertApprover")
        self.roster = frozenset({self.reviewer})
        self.drafter_person, self.requester_person = str(uuid4()), str(uuid4())
        self.allow_release = True
        self.role_assignment = uuid4()
        self.credentials = self._seed_session()
        self.command = self._command()

    def _seed_session(self):
        approver, session, proof, csrf = (str(uuid4()) for _ in range(4))
        program, cohort = self.scope["program_id"], self.scope["cohort_id"]
        with baseline.connect() as db:
            db.execute("INSERT INTO core.user_account VALUES (%s,%s,1,true), (%s,%s,1,true)",
                       (self.tenant, self.actor, self.tenant, approver))
            db.execute("""
                INSERT INTO gov.role_assignment
                    (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'TrainingManager',%s,%s,tstzrange(now()-interval '1 day',NULL),%s,%s,%s)
                """, (self.tenant, self.role_assignment, self.actor, program, cohort, self.actor, approver, uuid4()))
            db.execute("""
                INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,'manager',tstzrange(now()-interval '1 day',NULL))
                """, (self.tenant, uuid4(), self.actor, program, cohort))
            db.execute("""
                INSERT INTO core.session
                    (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,auth_epoch,
                     idle_expires_at,absolute_expires_at,step_up_expires_at)
                VALUES (%s,%s,%s,%s,sha256(convert_to(%s,'UTF8')),sha256(convert_to(%s,'UTF8')),1,
                        now()+interval '1 hour',now()+interval '2 hours',now()+interval '1 hour')
                """, (self.tenant, session, self.actor, self.role_assignment, proof, csrf))
        return {
            "tenant_id": self.tenant, "user_id": self.actor, "role": "TrainingManager",
            "session_id": session, "session_proof": proof, "csrf_proof": csrf,
        }

    def _resolve(self, db, credentials, scope, version):
        review_scope = ReviewScope(scope["tenant_id"], scope["program_id"], scope["cohort_id"], scope["id"])
        head = db.execute("""
            SELECT reviewer_id::text FROM decision.review_coordination_command
            WHERE (tenant_id, recommendation_id, cycle) = (%s, %s, %s)
            ORDER BY revision DESC LIMIT 1
            """, (scope["tenant_id"], scope["id"], version.cycle)).fetchone()
        assignment = ReviewerAssignment(review_scope, version.cycle, self.reviewer) if head and head[0] else None
        return self.actor_person, ReviewContext(
            review_scope, scope["state"], version, assignment,
            self.drafter_person, self.requester_person, frozenset(), self.roster,
        )

    def _release(self, db, credentials, operation, scope, response):
        if not self.allow_release:
            return None
        history = "a" * 64
        return CoordinationDisclosureProof(
            coordination_release_digest(credentials, operation, scope, response, history),
            history, frozenset({"floor_five", "complementary_suppression",
                                 "denominator_inference", "status_inference"}), True, False,
        )

    def _command(self, **overrides):
        if not overrides:
            return create_postgres_reviewer_coordination(
                connect=self.fixture.scoped_connection, resolve_context=self._resolve,
                prove_release=self._release, clock=lambda: datetime.now(UTC),
            )
        bindings = {
            "authorize": create_postgres_coordination_authority(
                reader_factory=create_postgres_staff_reader, record_event=append_postgres_event,
            ),
            "resolve_context": self._resolve,
            "prove_release": self._release,
            "clock": lambda: datetime.now(UTC),
        }
        return CoordinationPostgres(self.fixture.scoped_connection, **(bindings | overrides))

    def _assign(self, *, command=None, credentials=None, version='"1:1:0"', key="assign"):
        return (command or self.command).assign(
            credentials or self.credentials, self.scope["id"], if_match=version, idempotency_key=key,
            reviewer_user_id=self.reviewer.user_id,
        )

    def _escalate(self, *, command=None, version='"1:1:0"', key="escalate"):
        return (command or self.command).escalate(
            self.credentials, self.scope["id"], if_match=version, idempotency_key=key,
        )

    def assert_error(self, code, invoke, **arguments):
        with self.assertRaises(ReviewError) as caught:
            invoke(**arguments)
        self.assertEqual(caught.exception.code, code)

    def _rows(self, db):
        return db.execute("""
            SELECT c.status, a.event_type, a.reason_code FROM decision.review_coordination_command c
            JOIN audit.audit_event a ON (a.tenant_id, a.id) = (c.tenant_id, c.audit_event_id)
            WHERE c.recommendation_id = %s ORDER BY c.revision
            """, (self.scope["id"],)).fetchall()

    def test_c05_assignment_replay_and_c04_serialization(self):
        assigned = self._assign()
        self.assertEqual(assigned["state"], "pending_review")
        self.assertEqual(assigned["version"], '"1:1:1"')
        self.assertEqual(self._assign(), assigned)
        self.assert_error("version_conflict", self._assign, key="stale")
        self.assert_error("version_conflict", self._assign, key="wrong-cycle", version='"1:2:1"')
        self.allow_release = False
        self.assert_error("not_found", self._assign)
        self.assert_error("not_found", self._assign, key="hidden-stale")
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(self._rows(db), [("pending_review", "review.assigned", None)])
            with self.assertRaises(errors.CheckViolation) as caught, db.transaction():
                db.execute("""
                    INSERT INTO decision.recommendation_evidence
                        (tenant_id, recommendation_id, draft_version, actor_id, kind)
                    VALUES (%s, %s, 1, %s, 'no_feedback_evidence')
                    """, (self.tenant, self.scope["id"], self.actor))
            self.assertEqual(caught.exception.diag.constraint_name, "recommendation_evidence_before_coordination")

    def test_c07_concurrent_principal_scoped_replay_requires_empty_roster(self):
        self.assert_error("state_conflict", self._escalate)
        self.roster = frozenset()
        barrier = Barrier(2, timeout=10)

        def invoke():
            barrier.wait()
            return self._escalate()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [future.result(timeout=15) for future in (pool.submit(invoke), pool.submit(invoke))]
        self.assertEqual(first, second)
        self.assertEqual(first["state"], "pending_reviewer")
        self.assert_error("state_conflict", self._escalate, key="duplicate", version='"1:1:1"')
        self.roster = frozenset({self.reviewer})
        self.assert_error("state_conflict", self._escalate)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(self._rows(db), [("pending_reviewer", "escalation.raised", "no_eligible_reviewer")])
            self.assertEqual(db.execute("""
                SELECT reason_code FROM decision.escalation WHERE id = %s
                """, (first["escalation_id"],)).fetchone(), ("no_eligible_reviewer",))

    def test_malformed_input_leaves_one_attributed_denial(self):
        cases = (
            ("invalid_request", lambda: self.command.assign(
                self.credentials, self.scope["id"], if_match='"1:1:0"', idempotency_key="k", reviewer_user_id="x")),
            ("not_found", lambda: self.command.escalate(
                self.credentials, "not-an-identifier", if_match='"1:1:0"', idempotency_key="k")),
            ("if_match_required", lambda: self._assign(version=None)),
            ("version_conflict", lambda: self._escalate(version="1")),
            ("idempotency_key_required", lambda: self._assign(key="")),
            ("invalid_request", lambda: self._escalate(key="two words")),
        )
        for code, invoke in cases:
            self.assert_error(code, invoke)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT reason_code, actor_id, actor_role, resource_id, action FROM audit.audit_event
                WHERE outcome = 'denied' ORDER BY occurred_at
                """).fetchall(), [(code, self.actor, "TrainingManager", None, "UCUCUC"[index])
                                  for index, (code, _) in enumerate(cases)])
            self.assertEqual(self._rows(db), [])

    def test_canonical_scope_session_and_stable_identity_denials(self):
        self.assert_error("review_forbidden", self._assign, credentials=self.credentials | {"role": "MEOfficer"})
        self.assert_error("not_found", self._assign, credentials=self.credentials | {"csrf_proof": "wrong"})
        self.roster = frozenset({replace(self.reviewer, person_id=self.actor_person)})
        self.assert_error("review_forbidden", self._assign)
        self.roster = frozenset({replace(self.reviewer, person_id=self.drafter_person)})
        self.assert_error("review_forbidden", self._assign)
        self.roster = frozenset()
        self.assert_error("review_forbidden", self._assign)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT event_type, actor_id, resource_type, resource_id, action, reason_code, coi_result
                FROM audit.audit_event WHERE outcome = 'denied' ORDER BY occurred_at
                """).fetchall(), [
                    ("access.denied", self.actor, "R16", resource, "U", reason, coi)
                    for resource, reason, coi in (
                        (None, "review_forbidden", None), (None, "not_found", None),
                        (self.scope["id"], "separation_of_duties", "conflict"),
                        (self.scope["id"], "separation_of_duties", "conflict"),
                        (self.scope["id"], "review_forbidden", None))
                ])
        self.roster = frozenset({self.reviewer})
        with baseline.connect() as db:
            db.execute("""
                UPDATE core.staff_assignment SET validity = tstzrange(now()-interval '2 days', now()-interval '1 day')
                WHERE (tenant_id, user_id) = (%s, %s)
                """, (self.tenant, self.actor))
        self.assert_error("not_found", self._assign)
        with baseline.connect() as db:
            db.execute("""
                UPDATE core.staff_assignment SET validity = tstzrange(now()-interval '1 day', NULL)
                WHERE (tenant_id, user_id) = (%s, %s)
                """, (self.tenant, self.actor))
            db.execute("UPDATE gov.role_assignment SET revoked_at = now() WHERE id = %s", (self.role_assignment,))
        self.assert_error("not_found", self._assign)

    def test_audit_failure_rolls_back_command_and_history(self):
        def fail_after_append(db, event):
            self.assertTrue(append_postgres_event(db, event))
            raise OSError("simulated audit failure")

        self.assert_error("audit_unavailable", self._assign, command=self._command(record_event=fail_after_append))
        with baseline.connect() as db:
            self.fixture.bind(db)
            for exists in (
                "SELECT 1 FROM decision.review_assignment",
                "SELECT 1 FROM decision.review_cycle",
                "SELECT 1 FROM decision.review_coordination_command",
                "SELECT 1 FROM audit.audit_event WHERE event_type = 'review.assigned'",
            ):
                self.assertIsNone(db.execute(exists).fetchone())
        self.assertEqual(self._assign()["state"], "pending_review")

    def test_each_authorized_replay_records_its_own_access_decision(self):
        def decisions():
            with baseline.connect() as db:
                self.fixture.bind(db)
                return db.execute("""
                    SELECT count(*) FILTER (WHERE event_type = 'access.decision' AND outcome = 'permitted'),
                           count(*) FILTER (WHERE event_type = 'review.assigned')
                    FROM audit.audit_event WHERE resource_id = %s
                    """, (self.scope["id"],)).fetchone()

        first = self._assign()
        permitted, assigned = decisions()
        self.assertEqual(self._assign(), first)
        replayed, still_assigned = decisions()
        self.assertGreater(replayed, permitted)
        self.assertEqual((assigned, still_assigned), (1, 1))

    def test_private_receipts_and_effective_link_version(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("""
                INSERT INTO decision.recommendation_evidence
                    (tenant_id, recommendation_id, draft_version, actor_id, kind)
                VALUES (%s, %s, 1, %s, 'no_feedback_evidence')
                """, (self.tenant, self.scope["id"], self.actor))
        self.assert_error("version_conflict", self._assign)
        self.assertEqual(self._assign(version='"2:1:0"')["version"], '"2:1:1"')
        with baseline.connect("qisha_app") as db:
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("SELECT 1 FROM decision.review_coordination_command")
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("INSERT INTO decision.review_coordination_command DEFAULT VALUES")
