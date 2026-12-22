"""Guarded PostgreSQL 18 checks for private abstention history."""
import hashlib
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.types.json import Jsonb

from qisha.modules.m12.ports import append_postgres_event
import test_s2_bl_006_postgres as baseline


@unittest.skipUnless(os.getenv("QISHA_BL006_PG") == "1", "requires -Recommendations")
class Bl007PostgresTests(unittest.TestCase):
    def setUp(self):
        self.fixture = baseline.Bl006PostgresTests(
            methodName="test_draft_evidence_matches_current_m06_provenance"
        )
        self.fixture.setUp()

    def seed(self):
        self.fixture.prepare_draft()
        draft = self.fixture.link_draft
        self.scope = self.fixture.link_scope
        self.rule = UUID(draft["rule_version_id"])
        self.run = self.fixture.link_run
        self.evidence = {key: draft[key] for key in (
            "run_id", "manifest_sha256", "rule_version_id", "rule_version",
            "rule_content_sha256", "claim_type",
        )}

    def insert_abstention(self, db, *, reason="evidence_unavailable", evidence=None,
                          digest=None, idempotent=False):
        evidence = self.evidence if evidence is None else evidence
        if digest is None:
            fields = ("abstention", "v1", self.fixture.tenant, self.scope["program_id"],
                      self.scope["cohort_id"], self.run, self.rule,
                      evidence["manifest_sha256"], evidence["rule_content_sha256"], reason)
            digest = hashlib.sha256(":".join(map(str, fields)).encode()).hexdigest()
        sql = """
            INSERT INTO decision.recommendation (
                tenant_id, id, program_id, cohort_id, rule_id, run_id,
                draft_sha256, evidence, state, reason_code
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'abstained', %s)
        """
        if idempotent:
            sql += " ON CONFLICT (tenant_id, id) DO NOTHING"
        return db.execute(sql + " RETURNING id", (
            self.fixture.tenant, digest[:32], self.scope["program_id"],
            self.scope["cohort_id"], self.rule, self.run, digest, Jsonb(evidence), reason,
        )).fetchone()

    def test_application_role_has_no_status_history_access(self):
        with baseline.connect("qisha_app") as db:
            self.fixture.bind(db, role="qisha_app")
            row = db.execute("""
                SELECT relrowsecurity, relforcerowsecurity,
                       NOT has_table_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'decision' AND c.relname = 'recommendation_status_event'
                """).fetchone()
            self.assertEqual(row, (True, True, True))
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("SELECT 1 FROM decision.recommendation_status_event")
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("""
                    INSERT INTO decision.recommendation_status_event
                        (tenant_id,recommendation_id,to_state,reason_code)
                    VALUES (%s,'missing','abstained','evidence_unavailable')
                    """, (self.fixture.tenant,))

    def test_one_immutable_event_and_no_evidence_link(self):
        self.seed()
        with baseline.connect() as db:
            self.fixture.bind(db)
            rec_id, = self.insert_abstention(db)
            self.assertIsNone(self.insert_abstention(db, idempotent=True))
            self.assertEqual(db.execute("""
                SELECT recommendation_id,to_state,reason_code
                FROM decision.recommendation_status_event
                WHERE tenant_id = %s AND recommendation_id = %s
                """, (self.fixture.tenant, rec_id)).fetchall(),
                [(rec_id, "abstained", "evidence_unavailable")])
            for operation in (
                "UPDATE decision.recommendation SET state = 'pending_review' WHERE id = %s",
                "DELETE FROM decision.recommendation_status_event WHERE recommendation_id = %s",
            ):
                with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                    db.execute(operation, (rec_id,))
            with self.assertRaises(errors.CheckViolation), db.transaction():
                db.execute("""
                    INSERT INTO decision.recommendation_evidence
                        (tenant_id,recommendation_id,draft_version,actor_id,kind)
                    VALUES (%s,%s,1,%s,'no_feedback_evidence')
                    """, (self.fixture.tenant, rec_id, self.fixture.drafter))
        # The provenance fixture resets the disposable tenant and session tables.
        with baseline.connect() as db:
            db.execute(
                "INSERT INTO core.tenant VALUES (%s, 'L2', 'L2 SYNTHETIC')",
                (self.fixture.other_tenant,),
            )
        self.fixture.add_proof(self.fixture.other_tenant, "postgres")
        with baseline.connect() as db:
            self.fixture.bind(db, self.fixture.other_tenant)
            self.assertEqual(db.execute("""
                SELECT id FROM decision.recommendation_status_event
                WHERE recommendation_id = %s
                """, (rec_id,)).fetchall(), [])

        actor = self.fixture.seed_link_actor(self.scope["cohort_id"])
        command = self.fixture.link_store()
        for recommendation_id in (rec_id, uuid4().hex):
            with self.assertRaises(baseline.RecommendationError) as error:
                command.link_feedback(
                    actor, recommendation_id, {"mode": "no_feedback_evidence"},
                    if_match='"1"', idempotency_key="same-rejection",
                )
            self.assertEqual((error.exception.status, error.exception.code), (404, "not_found"))

    def test_exact_reason_scope_and_evidence_shape(self):
        self.seed()
        with baseline.connect() as db:
            self.fixture.bind(db)
            for changes in (
                {"reason": "unknown_reason"},
                {"digest": "a" * 64},
                {"evidence": self.evidence | {"observed": "1"}},
                {"evidence": self.evidence | {"manifest_sha256": "0" * 64}},
                {"evidence": self.evidence | {"rule_content_sha256": "0" * 64}},
            ):
                with self.subTest(changes=changes):
                    with self.assertRaises(errors.CheckViolation), db.transaction():
                        self.insert_abstention(db, **changes)
            db.execute("""
                INSERT INTO measure.result_status_event (tenant_id,run_id,state)
                VALUES (%s,%s,'stale')
                """, (self.fixture.tenant, self.run))
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.insert_abstention(db)

    def test_new_rule_requires_an_exact_reviewed_bilingual_pair(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            for field, variant in (
                ("template_en", 'CONSIDER "PRACTICE".'),
                ("template_en", 'Consider "practice"!'),
                ("template_ar", "تدريب."),
                ("template_ar", "تدري\u200dب"),
            ):
                with self.subTest(field=field, variant=variant):
                    with self.assertRaises(errors.CheckViolation), db.transaction():
                        self.fixture.insert_rule(db, content=baseline.CONTENT | {field: variant})
            self.assertIsNotNone(self.fixture.insert_rule(db)[0])

    def test_guarded_status_receipt_and_m12_commit_or_rollback(self):
        self.seed()
        start = Barrier(2, timeout=10)
        tenant, actor = self.fixture.tenant, self.fixture.drafter
        event_id = str(uuid4())

        def command(key, reason, other_actor=actor, rendezvous=False):
            with baseline.connect() as db:
                self.fixture.bind(db)
                if rendezvous:
                    start.wait()
                receipt = db.execute("""
                    INSERT INTO decision.recommendation_command
                        (tenant_id,actor_id,operation,idempotency_key,request,response)
                    VALUES (%s,%s,'generate',%s,%s,%s)
                    ON CONFLICT DO NOTHING RETURNING idempotency_key
                    """, (tenant, other_actor, key, Jsonb({"run_id": str(self.run)}),
                          Jsonb({"state": "withheld"}))).fetchone()
                if receipt is None:
                    return False
                rec_id, = self.insert_abstention(db, reason=reason)
                event = replace(self.fixture.audit_event(event_id, self.rule),
                                actor_id=str(other_actor), event_type="rec.abstained",
                                resource_type="R16", resource_id=str(self.run),
                                reference=rec_id, action="R")
                self.assertTrue(append_postgres_event(db, event))
                return True

        # First create a real audit record. Reusing that event reference on
        # this genuinely new command makes the M12 append fail in PostgreSQL.
        event = self.fixture.audit_event(event_id, self.rule)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertTrue(append_postgres_event(db, event))
        with self.assertRaises(errors.UniqueViolation):
            command("audit-fails", "no_approved_target", self.fixture.approver)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT count(*) FROM decision.recommendation_status_event
                WHERE tenant_id = %s
                """, (tenant,)).fetchone(), (0,))
            self.assertEqual(db.execute("""
                SELECT count(*) FROM decision.recommendation
                WHERE tenant_id = %s AND state = 'abstained'
                """, (tenant,)).fetchone(), (0,))
            self.assertEqual(db.execute("""
                SELECT count(*) FROM decision.recommendation_command
                WHERE tenant_id = %s AND idempotency_key = 'audit-fails'
                """, (tenant,)).fetchone(), (0,))

            self.assertEqual(db.execute("""
                SELECT count(*) FROM audit.audit_event
                WHERE tenant_id = %s AND event_type = 'rec.abstained'
                """, (tenant,)).fetchone(), (0,))

        event_id = str(uuid4())
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(command, "same", "evidence_unavailable", actor, True)
                     for _ in range(2)]
            self.assertEqual(sorted(call.result(timeout=15) for call in calls), [False, True])
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT count(*) FROM decision.recommendation_status_event
                WHERE tenant_id = %s
                """, (tenant,)).fetchone(), (1,))
            self.assertEqual(db.execute("""
                SELECT count(*)
                FROM audit.audit_event AS audit
                JOIN decision.recommendation_status_event AS status
                  ON (status.tenant_id, status.recommendation_id) = (audit.tenant_id, audit.reference)
                WHERE audit.tenant_id = %s AND audit.event_type = 'rec.abstained'
                  AND audit.outcome = 'succeeded'
                """, (tenant,)).fetchone(), (1,))
