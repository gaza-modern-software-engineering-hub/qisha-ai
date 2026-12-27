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
        self.attach(self.coordination)
        self.coordination._assign()

    def attach(self, prepared, *, bind_drafter=True):
        self.coordination = prepared
        self.fixture = self.coordination.fixture
        self.tenant = str(self.fixture.tenant)
        self.reviewer = self.coordination.reviewer
        self.registry = registry.StaffIdentityPostgresTests(
            methodName="test_explicit_capability_and_two_distinct_people_are_required",
        )
        self.registry.seed_registry(self.fixture)
        self.recommendation = self.coordination.scope["id"]
        self.release_allowed = True
        self.trainers = set()
        self.credentials = self._seed_reviewer(bind_drafter)
        self.command = ReviewPublicationPostgres(
            self.fixture.scoped_connection, resolve_requester=lambda *_: str(self.registry.second),
            authorize=self._authorize, validate_content=lambda _, reason, __: reason["code"] == "fixture",
            prove_release=self._prove_release,
        )

    def bind_drafter(self, db):
        db.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.tenant, self.fixture.drafter))
        self.registry.change(db, self.fixture.drafter, uuid4())

    def _seed_reviewer(self, bind_drafter):
        session, role, proof, csrf = (str(uuid4()) for _ in range(4))
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.tenant, self.reviewer.user_id))
            if bind_drafter:
                self.bind_drafter(db)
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
        self.assertEqual(party_ids, frozenset({
            str(self.fixture.drafter), str(self.registry.second), *self.trainers}))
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

    def _publish(self, credentials=None):
        return self.command.publish(
            credentials or self.credentials, self.recommendation,
            {"decision": "accept", "reason": {"code": "fixture"}, "draft_sha256": self.fixture.draft_hash},
            if_match='"1"',
        )

    def _assert_error(self, expected, credentials=None):
        with self.assertRaises(ReviewError) as caught:
            self._publish(credentials)
        self.assertEqual(caught.exception.code, expected)

    def _denials(self):
        """Every persisted denial, whichever component wrote it."""
        with baseline.connect() as db:
            self.fixture.bind(db)
            return db.execute("""
                SELECT event_type, actor_id, actor_role, resource_type, resource_id, action, reason_code, coi_result
                FROM audit.audit_event WHERE outcome = 'denied' ORDER BY occurred_at
            """).fetchall()

    def _denial(self, reason, *, coi=None, resource=True):
        return ("access.denied", self.reviewer.user_id, "ExpertApprover", "R17",
                self.recommendation if resource else None, "A", reason, coi)

    def set_period(self, start="-60 days", end="-30 days"):
        with baseline.connect() as db:
            db.execute("""
                UPDATE core.cohort SET period = daterange((now() + %s::interval)::date, (now() + %s::interval)::date)
                WHERE (tenant_id, id) = (%s, %s)
            """, (start, end, self.tenant, self.coordination.scope["cohort_id"]))

    def set_trainer(self, *rows):
        """Replace the trainer history; each row is (start, end, revoked) relative to now."""
        with baseline.connect() as db:
            db.execute("DELETE FROM core.staff_assignment WHERE tenant_id = %s AND duty = 'trainer'", (self.tenant,))
            for start, end, revoked in rows:
                db.execute("""
                    INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty,
                                                       validity, revoked_at, revocation_reason)
                    VALUES (%(tenant)s, %(id)s, %(user)s, %(program)s, %(cohort)s, 'trainer',
                            tstzrange(now() + %(start)s::interval, now() + %(end)s::interval),
                            now() + %(revoked)s::interval,
                            CASE WHEN %(revoked)s::interval IS NOT NULL THEN 'admin_revoke' END)
                """, {"tenant": self.tenant, "id": uuid4(), "user": self.registry.third,
                      "program": self.coordination.scope["program_id"], "cohort": self.coordination.scope["cohort_id"],
                      "start": start, "end": end, "revoked": revoked})

    def bind_trainer_to_reviewer(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.registry.change(db, self.registry.third, self.reviewer.person_id, "bind")

    def _assert_no_publication(self, *, existing=0):
        with baseline.connect() as db:
            self.fixture.bind(db)
            for table, count in (("review", existing), ("review_reason", existing), ("review_publication", 0)):
                with self.subTest(table=table):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM decision.{table}").fetchone(), (count,))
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
        self.assertEqual(self._denials(), [self._denial("not_found", resource=False)])
        self.release_allowed = True

        def fail_after_append(db, event):
            self.assertTrue(append_postgres_event(db, event))
            raise OSError("fixture M12 failure")

        with patch("qisha.modules.m09.publication_postgres.append_postgres_event", fail_after_append):
            self._assert_error("review_authority_unavailable")
        self._assert_no_publication()
        self.assertEqual(len(self._denials()), 1)

    def test_disclosure_change_after_write_rolls_back_review_and_audit(self):
        def change_after_write(db, credentials, scope, response):
            exists, = db.execute("SELECT EXISTS (SELECT 1 FROM decision.review_publication)").fetchone()
            return self._prove_release(db, credentials, scope, response) if not exists else None

        with patch.object(self.command, "_prove_release", change_after_write):
            self._assert_error("not_found")
        self._assert_no_publication()
        self.assertEqual(self._denials(), [self._denial("not_found", resource=False)])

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
        conflict = self._denial("separation_of_duties", coi="conflict")
        self.assertEqual(self._denials(), [conflict, conflict, self._denial("review_authority_unavailable")])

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
            connect=self.fixture.scoped_connection,
            validate_content=lambda _, reason, __: reason["code"] == "fixture",
            prove_release=self._prove_release,
        )
        # The draft predates generation provenance, so its requester is unknown.
        self._assert_error("review_authority_unavailable")
        self.command._resolve_requester = lambda *_: str(self.registry.second)
        self._assert_error("review_forbidden")
        self._assert_no_publication()
        self.assertEqual(self._denials(), [self._denial("review_authority_unavailable"),
                                           self._denial("review_forbidden")])
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("""
                INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
                VALUES (%s, %s, %s, %s, %s, 'reviewer', tstzrange(now()-interval '1 day', NULL))
                """, (self.tenant, uuid4(), self.reviewer.user_id, self.coordination.scope["program_id"],
                      self.coordination.scope["cohort_id"]))
        self.assertEqual(self._publish()["decision"], "accept")

    def test_trainers_of_the_evidence_period_remain_parties(self):
        self.set_period()
        self.bind_trainer_to_reviewer()
        conflict = self._denial("separation_of_duties", coi="conflict")
        cases = {
            "ended during the period": ("-70 days", "-50 days", None),
            "revoked during the period": ("-70 days", None, "-50 days"),
            "revoked after the period": ("-70 days", None, "-1 day"),
            "assigned now": ("-1 day", None, None),
        }
        for count, (name, row) in enumerate(cases.items(), 1):
            with self.subTest(name):
                self.set_trainer(row)
                self._assert_error("review_forbidden")
                self.assertEqual(self._denials(), [conflict] * count)
        self._assert_no_publication()
        # Duties that ended or were withdrawn before the period never applied to it.
        self.set_trainer(("-90 days", "-70 days", None), ("-68 days", None, "-63 days"))
        self.assertEqual(self._publish()["decision"], "accept")

    def test_departed_trainer_stays_a_party_without_blocking_the_cohort(self):
        self.set_period()
        self.set_trainer(("-70 days", "-50 days", None))
        self.trainers = {str(self.registry.third)}
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("UPDATE core.user_account SET active = false WHERE id = %s", (self.registry.third,))
        self._assert_error("review_authority_unavailable")
        with baseline.connect() as db:
            self.fixture.bind(db)
            person = self.reviewer.person_id
            binding = self.registry.change(db, self.registry.third, person, "bind")
            self.registry.change(db, self.registry.third, person, "revoke", binding)
        self._assert_error("review_forbidden")
        self._assert_no_publication()
        self.assertEqual(self._denials(), [self._denial("review_authority_unavailable"),
                                           self._denial("separation_of_duties", coi="conflict")])

    def test_revoked_binding_of_an_independent_trainer_does_not_block(self):
        self.set_period()
        self.set_trainer(("-70 days", "-50 days", None))
        self.trainers = {str(self.registry.third)}
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            binding = self.registry.change(db, self.registry.third, person)
            self.registry.change(db, self.registry.third, person, "revoke", binding)
        self.assertEqual(self._publish()["decision"], "accept")

    def test_denial_omits_an_identifier_that_was_not_resolved(self):
        with baseline.connect() as db:
            db.execute("UPDATE core.session SET step_up_expires_at = now() - interval '1 minute' WHERE id = %s",
                       (self.credentials["session_id"],))
        self.recommendation = uuid4().hex
        self._assert_error("step_up_required")
        self.assertEqual(self._denials(), [self._denial("step_up_required", resource=False)])

    def test_unknown_evidence_period_fails_closed(self):
        self.set_period(end=None)
        self._assert_error("review_authority_unavailable")
        self._assert_no_publication()
        self.assertEqual(self._denials(), [self._denial("review_authority_unavailable")])

    def test_refusal_without_its_audit_is_unavailable(self):
        self.release_allowed = False
        with patch("qisha.modules.m02.refusal.append_postgres_event", return_value=False):
            self._assert_error("review_authority_unavailable")
        self._assert_no_publication()
        self.assertEqual(self._denials(), [])

    def test_unassigned_account_cannot_observe_a_stale_result(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale')",
                       (self.tenant, self.fixture.link_run))
        self._assert_error("not_found", self.coordination.credentials)
        self._assert_error("state_conflict")
        self.assertEqual([(row[1], row[6]) for row in self._denials()],
                         [(self.coordination.actor, "not_found"), (self.reviewer.user_id, "state_conflict")])
