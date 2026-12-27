"""C-11 persists a current decision, idempotency receipt and M12 audit atomically."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime
import os
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from qisha.modules.m09.review import ReviewError
from qisha.modules.m09.actions_postgres import CorrectiveActionPostgres
from qisha.modules.m12.ports import append_postgres_event

import test_s2_bl_006_postgres as baseline
import test_s2_bl_010_review_publication_postgres as publication


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1", "requires guarded C-11 PostgreSQL")
class CorrectiveActionCreationTests(unittest.TestCase):
    def setUp(self):
        self.review = publication.ReviewPublicationPostgresTests(
            methodName="test_publishes_exact_current_review_and_atomic_audit",
        )
        self.review.setUp()
        self.review_id = self.review._publish()["id"]
        self.fixture = self.review.fixture
        self.actor = self.review.coordination.actor
        self.credentials = self.review.coordination.credentials
        self.allow = True
        self.command = CorrectiveActionPostgres(
            self.fixture.scoped_connection,
            resolve_requester=lambda *_: str(self.review.registry.second),
            authorize=lambda *_: self.allow,
        )
        self.body = {
            "owner_user_id": self.actor, "due_date": "2031-01-31",
            "basis": "Fixture action basis",
            "indicator": {
                "metric_code": "improvement_pp", "instrument_version_id": str(UUID(int=12)),
                "skill_version_id": str(UUID(int=10)), "target_version_id": str(UUID(int=13)),
            },
            "follow_up_window": {"start": "2031-02-01", "end": "2031-03-01"},
        }

    def _create(self, body=None, key="fixture-1", credentials=None):
        return self.command.create(credentials or self.credentials, self.review_id,
                                   self.body if body is None else body, idempotency_key=key)

    def _reject(self, code, body=None, key="fixture-1", credentials=None):
        with self.assertRaises(ReviewError) as failure:
            self._create(body, key, credentials)
        self.assertEqual(failure.exception.code, code)

    def _denials(self):
        with baseline.connect() as sql:
            self.fixture.bind(sql)
            return sql.execute("""
                SELECT event_type, actor_id, actor_role, resource_type, reference, action, reason_code, coi_result
                FROM audit.audit_event WHERE outcome = 'denied' ORDER BY occurred_at
            """).fetchall()

    def _denial(self, reason, *, coi=None, reference=True):
        return ("access.denied", self.actor, "TrainingManager", "R18",
                self.review_id if reference else None, "C", reason, coi)

    def _mark_stale(self):
        with baseline.connect() as sql:
            self.fixture.bind(sql)
            sql.execute("""
                INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale')
            """, (self.fixture.tenant, self.fixture.link_run))

    def _counts(self):
        with baseline.connect() as sql:
            self.fixture.bind(sql)
            return sql.execute("""
                SELECT (SELECT count(*) FROM decision.corrective_action),
                       (SELECT count(*) FROM decision.corrective_action_command),
                       (SELECT count(*) FROM audit.audit_event WHERE event_type='action.created')
            """).fetchone()

    def test_concurrent_replay_binds_exact_current_publication_and_one_audit(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = (workers.submit(self._create) for _ in range(2))
            result = first.result(timeout=20)
            self.assertEqual(second.result(timeout=20), result)
        self.assertEqual(result["review_id"], self.review_id)
        self.assertEqual(result["owner_user_id"], self.actor)
        self.assertEqual(self._counts(), (1, 1, 1))
        with baseline.connect() as sql:
            self.fixture.bind(sql)
            self.assertEqual(sql.execute("""
                SELECT a.id::text, a.review_id::text, a.run_id::text, a.draft_sha256,
                       c.basis, e.actor_id, e.outcome
                FROM decision.corrective_action a
                JOIN decision.corrective_action_command c ON (c.tenant_id, c.action_id) = (a.tenant_id, a.id)
                JOIN audit.audit_event e ON (e.tenant_id, e.id) = (c.tenant_id, c.audit_event_id)
            """).fetchone(), (result["id"], self.review_id, self.fixture.link_run,
                              self.fixture.draft_hash, self.body["basis"], self.actor, "succeeded"))
        self._reject("idempotency_conflict", {**self.body, "due_date": "2030-12-01"})
        self.allow = False
        self._reject("not_found")
        self.assertEqual(self._counts(), (1, 1, 1))
        self.assertEqual(self._denials(), [self._denial("idempotency_conflict"),
                                           self._denial("not_found", reference=False)])

    def test_invalid_owner_versions_and_stale_decision_do_not_create(self):
        self._reject("not_found", {**self.body, "owner_user_id": str(uuid4())})
        changed = deepcopy(self.body)
        changed["indicator"]["skill_version_id"] = str(uuid4())
        self._reject("indicator_version_mismatch", changed)
        # C-16 takes no follow-up whose window has started.
        self._reject("invalid_request", {**self.body, "follow_up_window": {
            "start": datetime.now(UTC).date().isoformat(), "end": "2031-03-01"}})
        self._mark_stale()
        self._reject("state_conflict")
        self.assertEqual(self._counts(), (0, 0, 0))

    def test_late_audit_failure_rolls_back_success_event_and_command(self):
        def fail_after_append(sql, event):
            self.assertTrue(append_postgres_event(sql, event))
            raise OSError("fixture M12 successor failure")

        with patch("qisha.modules.m09.actions_postgres.append_postgres_event", fail_after_append):
            self._reject("action_authority_unavailable")
        self.assertEqual(self._counts(), (0, 0, 0))
        self._create()
        self.assertEqual(self._counts(), (1, 1, 1))

    def test_authorized_replay_returns_its_receipt_after_the_result_is_stale(self):
        created = self._create()
        self._mark_stale()
        self.assertEqual(self._create(), created)
        self._reject("state_conflict", key="fixture-2")
        self._reject("idempotency_conflict", {**self.body, "basis": "Another basis"})
        self.allow = False
        self._reject("not_found")
        self.assertEqual(self._counts(), (1, 1, 1))

    def test_trainers_of_the_evidence_period_invalidate_independence(self):
        self.review.set_period()
        self.review.bind_trainer_to_reviewer()
        conflict = self._denial("separation_of_duties", coi="conflict")
        for count, row in enumerate((("-70 days", "-50 days", None), ("-70 days", None, "-50 days")), 1):
            with self.subTest(row=row):
                self.review.set_trainer(row)
                self._reject("state_conflict")
                self.assertEqual(self._denials(), [conflict] * count)
        self.review.set_trainer(("-90 days", "-70 days", None))
        self.review.set_period(end=None)
        self._reject("state_conflict")
        self.assertEqual(self._denials()[-1], self._denial("review_authority_unavailable"))
        self.assertEqual(self._counts(), (0, 0, 0))
        self.review.set_period()
        self._create()

    def test_departed_trainer_with_a_revoked_binding_does_not_block_the_action(self):
        self.review.set_period()
        self.review.set_trainer(("-70 days", "-50 days", None))
        self._reject("state_conflict")
        person = uuid4()
        with baseline.connect() as sql:
            self.fixture.bind(sql)
            registry = self.review.registry
            binding = registry.change(sql, registry.third, person)
            registry.change(sql, registry.third, person, "revoke", binding)
        self._create()

    def test_other_roles_are_refused_with_an_attributed_denial(self):
        self._reject("action_forbidden", credentials=self.review.credentials)
        self.assertEqual([(row[0], row[1], row[2], row[4], row[6]) for row in self._denials()], [
            ("access.denied", self.review.reviewer.user_id, "ExpertApprover", None, "action_forbidden")])
        with patch("qisha.modules.m02.refusal.append_postgres_event", side_effect=OSError("fixture M12 failure")):
            self._reject("action_authority_unavailable", credentials=self.review.credentials)
        self.assertEqual(len(self._denials()), 1)
