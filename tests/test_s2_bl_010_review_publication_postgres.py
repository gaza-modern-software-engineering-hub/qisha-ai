"""Focused C-06 PostgreSQL checks at the decision publication boundary."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import timedelta
from threading import Event
import os
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from psycopg import errors

from qisha.composition import create_postgres_review_publication_command
from qisha.modules.m09.coordination_postgres import CoordinationDisclosureProof, coordination_release_digest
from qisha.modules.m09.publication_postgres import ReviewPublicationPostgres
from qisha.modules.m09.review import ReviewAuthority, ReviewError
from qisha.modules.m12.ports import append_postgres_event

import test_s2_bl_006_postgres as baseline
import test_s2_bl_008_coordination_postgres as coordination
import test_s2_bl_010_staff_identity_postgres as registry


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1", "requires guarded C-06 PostgreSQL")
class ReviewPublicationPostgresTests(unittest.TestCase):
    def setUp(self):
        self.coordination = coordination.Bl008CoordinationPostgresTests(
            methodName="test_c05_assignment_replay_and_c04_serialization",
        )
        self.coordination.setUp()
        self.fixture = self.coordination.fixture
        self.tenant = str(self.fixture.tenant)
        self.reviewer = self.coordination.reviewer
        self.registry = registry.StaffIdentityPostgresTests(
            methodName="test_explicit_capability_and_two_distinct_people_are_required",
        )
        self.registry.seed_registry(self.fixture)
        self.recommendation = self.coordination.scope["id"]
        self.release_allowed = True
        self.credentials = self._seed_reviewer()
        self.coordination._assign()
        self.command = ReviewPublicationPostgres(
            self.fixture.scoped_connection, resolve_requester=lambda *_: str(self.registry.second),
            authorize=self._authorize, validate_content=lambda _, reason, __: reason["code"] == "fixture",
            prove_release=self._prove_release,
        )

    def _seed_reviewer(self):
        session, role, proof, csrf = (str(uuid4()) for _ in range(4))
        with baseline.connect() as db:
            self.fixture.bind(db)
            for actor in (self.fixture.drafter, self.reviewer.user_id):
                db.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.tenant, actor))
            self.registry.change(db, self.fixture.drafter, uuid4())
            self.registry.change(db, self.registry.second, uuid4())
            self.binding = self.registry.change(db, self.reviewer.user_id, self.reviewer.person_id)
            db.execute("""
                INSERT INTO gov.role_assignment
                    (tenant_id, id, user_id, role, program_id, cohort_id, validity,
                     requested_by, approved_by, audit_ref)
                VALUES (%s, %s, %s, 'ExpertApprover', %s, %s, tstzrange(now()-interval '1 day', NULL),
                        %s, %s, %s)
                """, (self.tenant, role, self.reviewer.user_id, self.coordination.scope["program_id"],
                      self.coordination.scope["cohort_id"], self.registry.proposer, self.registry.approver, uuid4()))
            db.execute("""
                INSERT INTO core.session
                    (tenant_id, id, user_id, role_assignment_id, token_sha256, csrf_sha256,
                     auth_epoch, idle_expires_at, absolute_expires_at, step_up_expires_at)
                VALUES (%s, %s, %s, %s, sha256(convert_to(%s, 'UTF8')), sha256(convert_to(%s, 'UTF8')),
                        1, now()+interval '1 hour', now()+interval '2 hours', now()+interval '1 hour')
                """, (self.tenant, session, self.reviewer.user_id, role, proof, csrf))
        return {
            "tenant_id": self.tenant, "user_id": self.reviewer.user_id, "role": "ExpertApprover",
            "session_id": session, "session_proof": proof, "csrf_proof": csrf,
        }

    def _authorize(self, _db, _proof, scope, _version, reviewer, now, *, group_id, party_ids):
        self.assertEqual(group_id, str(self.coordination.scope["group_id"]))
        self.assertEqual(party_ids, frozenset({str(self.fixture.drafter), str(self.registry.second)}))
        session = self.credentials["session_id"]
        return ReviewAuthority(scope, reviewer, session, 1, session, 1, now + timedelta(minutes=1))

    def _prove_release(self, _db, credentials, scope, response):
        if not self.release_allowed:
            return None
        history = "a" * 64
        return CoordinationDisclosureProof(
            coordination_release_digest(credentials, "API-C-06", scope, response, history),
            history, frozenset({"floor_five", "complementary_suppression",
                                "denominator_inference", "status_inference"}), True, False,
        )

    def _publish(self):
        return self.command.publish(
            self.credentials, self.recommendation,
            {"decision": "accept", "reason": {"code": "fixture"}, "draft_sha256": self.fixture.draft_hash},
            if_match='"1"',
        )

    def _assert_error(self, expected):
        with self.assertRaises(ReviewError) as caught:
            self._publish()
        self.assertEqual(caught.exception.code, expected)

    def _assert_no_publication(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            for table in ("review", "review_reason", "review_publication"):
                with self.subTest(table=table):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM decision.{table}").fetchone(), (0,))
            self.assertEqual(db.execute("""
                SELECT count(*) FROM audit.audit_event WHERE event_type = 'review.decided'
            """).fetchone(), (0,))

    def test_publishes_exact_current_review_and_atomic_audit(self):
        outcome = self._publish()
        self.assertEqual(outcome["decision"], "accept")
        self.assertEqual(outcome["reason_ref"], outcome["id"])
        self._assert_error("state_conflict")
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT p.review_id, p.binding_id, p.reviewer_id, p.draft_sha256,
                       p.effective_version, r.reason_code, a.outcome, a.justification_ref
                FROM decision.review_publication p
                JOIN decision.review_reason r ON (r.tenant_id, r.review_id) = (p.tenant_id, p.review_id)
                JOIN audit.audit_event a ON (a.tenant_id, a.id) = (p.tenant_id, p.audit_event_id)
                """).fetchone(), (UUID(outcome["id"]), UUID(str(self.binding)), UUID(self.reviewer.user_id),
                                  self.fixture.draft_hash, 1, "fixture", "succeeded", UUID(outcome["id"])))
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("DELETE FROM decision.review_publication WHERE review_id = %s", (outcome["id"],))

    def test_disclosure_denial_and_m12_failure_leave_no_review(self):
        self.release_allowed = False
        self._assert_error("not_found")
        self._assert_no_publication()
        self.release_allowed = True

        def fail_after_append(db, event):
            self.assertTrue(append_postgres_event(db, event))
            raise OSError("fixture M12 failure")

        with patch("qisha.modules.m09.publication_postgres.append_postgres_event", fail_after_append):
            self._assert_error("review_authority_unavailable")
        self._assert_no_publication()

    def test_disclosure_change_after_write_rolls_back_review_and_audit(self):
        def change_after_write(db, credentials, scope, response):
            exists, = db.execute("SELECT EXISTS (SELECT 1 FROM decision.review_publication)").fetchone()
            return self._prove_release(db, credentials, scope, response) if not exists else None

        with patch.object(self.command, "_prove_release", change_after_write):
            self._assert_error("not_found")
        self._assert_no_publication()

    def test_historical_alias_survives_correction_and_revocation_denies(self):
        reviewer_person = self.reviewer.person_id
        with baseline.connect() as db:
            self.fixture.bind(db)
            prior = self.registry.resolve(db, self.registry.second)
            self.registry.change(db, self.registry.second, reviewer_person, "correct", prior.binding_id)
        self._assert_error("review_forbidden")
        with baseline.connect() as db:
            self.fixture.bind(db)
            prior = self.registry.resolve(db, self.registry.second)
            self.registry.change(db, self.registry.second, uuid4(), "correct_new_person", prior.binding_id)
        self._assert_error("review_forbidden")
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.registry.change(db, self.reviewer.user_id, reviewer_person, "revoke", self.binding)
        self._assert_error("review_authority_unavailable")
        self._assert_no_publication()

    def test_publication_waits_for_concurrent_identity_correction_and_denies(self):
        attempted = Event()

        def publish():
            attempted.set()
            self._assert_error("review_forbidden")

        with ThreadPoolExecutor(max_workers=1) as executor:
            with baseline.connect() as db:
                self.fixture.bind(db)
                prior = self.registry.resolve(db, self.registry.second)
                self.registry.change(db, self.registry.second, self.reviewer.person_id, "correct", prior.binding_id)
                result = executor.submit(publish)
                self.assertTrue(attempted.wait(timeout=10))
                with self.assertRaises(TimeoutError):
                    result.result(timeout=0.4)
            result.result(timeout=10)
        self._assert_no_publication()

    def test_canonical_c06_requires_current_cohort_reviewer_assignment(self):
        self.command = create_postgres_review_publication_command(
            connect=self.fixture.scoped_connection, resolve_requester=lambda *_: str(self.registry.second),
            validate_content=lambda _, reason, __: reason["code"] == "fixture",
            prove_release=self._prove_release,
        )
        self._assert_error("review_forbidden")
        self._assert_no_publication()
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("""
                INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
                VALUES (%s, %s, %s, %s, %s, 'reviewer', tstzrange(now()-interval '1 day', NULL))
                """, (self.tenant, uuid4(), self.reviewer.user_id, self.coordination.scope["program_id"],
                      self.coordination.scope["cohort_id"]))
        self.assertEqual(self._publish()["decision"], "accept")
