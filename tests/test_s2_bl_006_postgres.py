"""Guarded PostgreSQL 18 tests for private recommendation storage."""
import hashlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg import errors
from psycopg.types.json import Jsonb

from qisha.composition import create_postgres_recommendation_feedback_command
from qisha.modules.m02.ports import create_postgres_feedback_authority
from qisha.modules.m03.ports import create_postgres_staff_reader
from qisha.modules.m06.provenance_postgres import save_run
from qisha.modules.m08.evidence_postgres import (
    REQUIRED_FEEDBACK_PROTECTIONS, EvidencePostgres, FeedbackDisclosureProof,
)
from qisha.modules.m08.recommendations import RecommendationError
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event
import test_s1_bl_027_storage_postgres as provenance_fixture


PORT = os.getenv("QISHA_BL006_PG_PORT", "55433")
OWNER = "qisha_f05_03_owner"
TABLES = (
    "recommendation_rule_version", "recommendation",
    "recommendation_evidence", "recommendation_command",
)
CONTENT = {
    "rule_code": "R1", "metric": "improvement_pp", "operator": "lt",
    "threshold": "10", "coverage_threshold": "50", "output_type": "training_action",
    "template_en": 'Consider "practice".', "template_ar": "تدريب",
    "exceptions": [], "required_evidence": ["period", "metric"],
}


def connect(role="postgres"):
    return psycopg.connect(host="127.0.0.1", port=PORT, dbname="qisha_f05_03_test", user=role)


@unittest.skipUnless(os.getenv("QISHA_BL006_PG") == "1", "requires -Recommendations")
class Bl006PostgresTests(unittest.TestCase):
    def setUp(self):
        self.tenant, self.other_tenant = uuid4(), uuid4()
        self.drafter, self.approver = uuid4(), uuid4()
        self.owner_proofs = {}
        with connect() as db:
            self.assertEqual(
                db.execute("SELECT current_setting('server_version_num')").fetchone()[0],
                "180007",
            )
            for tenant in (self.tenant, self.other_tenant):
                db.execute("INSERT INTO core.tenant VALUES (%s, 'L2', 'L2 SYNTHETIC')", (tenant,))
        for tenant, role in ((self.tenant, "postgres"), (self.other_tenant, "postgres"),
                             (self.tenant, "qisha_app")):
            self.add_proof(tenant, role)

    def add_proof(self, tenant, role):
        proof = str(uuid4())
        self.owner_proofs[tenant, role] = proof
        with connect() as db:
            db.execute("""
                INSERT INTO f05_03_private.session_grant (digest, tenant_id, login_role, expires_at)
                VALUES (sha256(convert_to(%s, 'UTF8')), %s, %s, now() + interval '1 hour')
                """, (proof, tenant, role))

    def bind(self, db, tenant=None, role="postgres"):
        tenant = self.tenant if tenant is None else tenant
        db.execute("SELECT app.bind_session(%s)", (self.owner_proofs[tenant, role],))
        if role == "postgres":
            db.execute("SET LOCAL ROLE qisha_f05_03_owner")
            self.assertEqual(db.execute("SELECT current_user").fetchone()[0], OWNER)

    def test_application_role_has_no_access(self):
        with connect("qisha_app") as db:
            self.bind(db, role="qisha_app")
            self.assertEqual(db.execute("""
                SELECT current_user, NOT rolsuper, NOT rolbypassrls,
                       NOT pg_has_role(current_user, 'qisha_f05_03_owner', 'MEMBER')
                FROM pg_roles WHERE rolname = current_user
                """).fetchone(), ("qisha_app", True, True, True))
            for table in TABLES:
                name = f"decision.{table}"
                with self.subTest(table=table):
                    self.assertEqual(db.execute("""
                        SELECT relrowsecurity, relforcerowsecurity,
                            NOT has_table_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
                        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'decision' AND c.relname = %s
                        """, (table,)).fetchone(), (True, True, True))
                    with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                        db.execute("SELECT 1 FROM " + name)

    def insert_rule(self, db, *, content=CONTENT):
        rule = db.execute("""
            INSERT INTO decision.recommendation_rule_version
                (tenant_id, rule_code, version, content, drafter_id)
            VALUES (%s, 'R1', 1, %s, %s) RETURNING id
            """, (self.tenant, Jsonb(content), self.drafter)).fetchone()[0]
        value = json.dumps({"content": content, "version": 1},
                           ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return rule, hashlib.sha256(value.encode()).hexdigest()

    def approve(self, db, rule, digest, approver=None):
        db.execute("""
            UPDATE decision.recommendation_rule_version
            SET state = 'approved', approver_id = %s, content_sha256 = %s WHERE id = %s
            """, (approver or self.approver, digest, rule))

    def test_tenant_scope_rule_digest_sod_and_immutability(self):
        with connect() as db:
            self.bind(db)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.insert_rule(db, content=CONTENT | {"metric": None})
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.insert_rule(db, content=CONTENT | {"gender": "synthetic"})
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.insert_rule(db, content=CONTENT | {"template_en": "Punish the cohort."})
            rule, digest = self.insert_rule(db)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.approve(db, rule, digest, self.drafter)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.approve(db, rule, "0" * 64)
            self.approve(db, rule, digest)
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("DELETE FROM decision.recommendation_rule_version WHERE id = %s", (rule,))
        with connect() as db:
            self.bind(db, self.other_tenant)
            self.assertEqual(db.execute("""
                SELECT id FROM decision.recommendation_rule_version WHERE id = %s
                """, (rule,)).fetchall(), [])
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                self.insert_rule(db)

    def test_draft_evidence_matches_current_m06_provenance(self):
        self.prepare_draft(validate=True)

    def prepare_draft(self, *, validate=False):
        fixture = provenance_fixture.ProvenanceStorageTests(
            methodName="test_persist_reopen_and_enforce_scope",
        )
        fixture.setUp()
        run, scope = fixture.run_record, fixture.scope
        tenant = scope["tenant_id"]
        self.tenant = tenant
        self.add_proof(tenant, "postgres")
        with connect() as db, db.transaction():
            save_run(db, scope, fixture.batch, run)
        with connect() as db:
            self.bind(db)
            rule, digest = self.insert_rule(db)
            self.approve(db, rule, digest)
            evidence = {
                "metric": "improvement_pp", "observed": "5/2", "denominator": 20,
                "coverage_pct": "80", "instrument_version": "v1", "rule_version": 1,
                "rule_version_id": rule.hex, "threshold": CONTENT["threshold"],
                "template_en": CONTENT["template_en"], "template_ar": CONTENT["template_ar"],
                "output_type": CONTENT["output_type"],
                "rule_content_sha256": digest, "period": "2030-Q1", "limitations": "L2",
                "claim_type": "descriptive", "run_id": str(run.id),
                "manifest_sha256": run.storage_payload()["manifest_sha256"],
            }

            def insert_draft(payload, draft_hash):
                db.execute("""
                    INSERT INTO decision.recommendation
                    (tenant_id,id,program_id,cohort_id,rule_id,run_id,draft_sha256,evidence)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """, (tenant, draft_hash[:32], scope["program_id"], scope["cohort_id"],
                          rule, run.id, draft_hash, Jsonb(payload)))

            if not validate:
                self.draft_hash = hashlib.sha256(uuid4().bytes).hexdigest()
                self.link_scope = {**scope, "id": self.draft_hash[:32]}
                self.link_run, self.link_draft = run.id, evidence
                insert_draft(evidence, self.draft_hash)
                return

            for changes in ({"denominator": None}, {"coverage_pct": "101"},
                            {"rule_content_sha256": "0" * 64},
                            {"manifest_sha256": "0" * 64}, {"run_id": str(uuid4())},
                            {"response_id": str(uuid4())}):
                with self.subTest(changes=changes):
                    with self.assertRaises(errors.CheckViolation), db.transaction():
                        insert_draft(evidence | changes, "a" * 64)
            insert_draft(evidence, "a" * 64)
            with self.assertRaises(errors.UniqueViolation), db.transaction():
                insert_draft(evidence, "a" * 64)
            db.execute("""
                INSERT INTO measure.result_status_event (tenant_id, run_id, state)
                VALUES (%s, %s, 'stale')
                """, (tenant, run.id))
            with self.assertRaises(errors.CheckViolation), db.transaction():
                insert_draft(evidence, "b" * 64)

    def store_receipt(self, db, actor, key):
        return db.execute("""
            INSERT INTO decision.recommendation_command
                (tenant_id, actor_id, operation, idempotency_key, request, response)
            VALUES (%s, %s, 'draft_rule', %s, '{}', '{}') ON CONFLICT DO NOTHING
            RETURNING idempotency_key
            """, (self.tenant, actor, key)).fetchone()

    def audit_event(self, event_id, rule):
        return AuditEvent(
            event_id=event_id, occurred_at=datetime.now(UTC), event_type="definition.drafted",
            tenant_id=str(self.tenant), actor_id=str(self.drafter), actor_role="MEOfficer",
            resource_type="R09", resource_id=str(rule), action="C", outcome=AuditOutcome.SUCCEEDED,
            reason_code=None, policy_version="qisha-access-matrix-1.0.0", reference=None,
            before_reference=None, after_reference=None, coi_result=None,
        )

    def test_receipt_serialization_and_m12_transaction_rollback(self):
        start = Barrier(2, timeout=10)
        event_id = str(uuid4())

        def draft():
            with connect() as db:
                self.bind(db)
                start.wait()
                if self.store_receipt(db, self.drafter, "same") is None:
                    return False
                rule, _ = self.insert_rule(db)
                self.assertTrue(append_postgres_event(db, self.audit_event(event_id, rule)))
                return True

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(draft) for _ in range(2)]
            self.assertEqual(sorted(future.result(timeout=15) for future in futures), [False, True])
        with connect() as db:
            self.bind(db)
            self.assertIsNotNone(self.store_receipt(db, self.approver, "same"))
        with self.assertRaises(errors.UniqueViolation), connect() as db:
            self.bind(db)
            self.assertIsNotNone(self.store_receipt(db, self.drafter, "rollback"))
            db.execute("""
                INSERT INTO decision.recommendation_rule_version
                    (tenant_id, rule_code, version, content, drafter_id)
                VALUES (%s, 'ROLLBACK', 1, %s, %s)
                """, (self.tenant, Jsonb(CONTENT | {"rule_code": "ROLLBACK"}), self.drafter))
            append_postgres_event(db, self.audit_event(event_id, uuid4()))
        with connect() as db:
            self.bind(db)
            self.assertEqual(db.execute("""
                SELECT idempotency_key FROM decision.recommendation_command ORDER BY actor_id
                """).fetchall(), [("same",), ("same",)])
            self.assertEqual(db.execute("""
                SELECT rule_code FROM decision.recommendation_rule_version
                """).fetchall(), [("R1",)])
            self.assertEqual(db.execute("""
                SELECT id FROM audit.audit_event WHERE event_type = 'definition.drafted'
                """).fetchall(), [(event_id,)])


    def prepare_link(self):
        self.prepare_draft()
        self.other_tenant = provenance_fixture.imports.pg.TENANT_B
        self.add_proof(self.other_tenant, "postgres")
        taxonomy = str(uuid4())
        with connect() as db:
            self.bind(db)
            db.execute("INSERT INTO decision.theme_taxonomy_version VALUES (%s,%s,true)",
                       (self.tenant, taxonomy))
            db.execute("INSERT INTO decision.theme_taxonomy_theme VALUES (%s,%s,'practice')",
                       (self.tenant, taxonomy))
        self.theme_body = {
            "mode": "theme_aggregate", "taxonomy_version_id": taxonomy, "theme_codes": ["practice"],
        }
        self.proof = FeedbackDisclosureProof(
            recommendation_id=self.link_scope["id"], tenant_id=self.tenant,
            program_id=self.link_scope["program_id"], cohort_id=self.link_scope["cohort_id"],
            taxonomy_version_id=taxonomy, theme_codes=("practice",), release_ref=str(uuid4()),
            projection_sha256="a" * 64, history_sha256="b" * 64,
            protections=REQUIRED_FEEDBACK_PROTECTIONS, label_source="manual",
            current=True, withheld=False,
        )
        self.actor = self.seed_link_actor(self.link_scope["cohort_id"])

    def seed_link_actor(self, cohort):
        actor, approver, assignment = str(uuid4()), str(uuid4()), str(uuid4())
        session, session_proof, csrf = str(uuid4()), str(uuid4()), str(uuid4())
        program = self.link_scope["program_id"]
        with connect() as db:
            db.execute("INSERT INTO core.user_account VALUES (%s,%s,1,true), (%s,%s,1,true)",
                       (self.tenant, actor, self.tenant, approver))
            db.execute("""
                INSERT INTO gov.role_assignment
                    (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'MEOfficer',%s,%s,tstzrange(now()-interval '1 day',NULL),%s,%s,%s)
                """, (self.tenant, assignment, actor, program, cohort, actor, approver, uuid4()))
            db.execute("""
                INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,'me',tstzrange(now()-interval '1 day',NULL))
                """, (self.tenant, uuid4(), actor, program, cohort))
            db.execute("""
                INSERT INTO core.session
                    (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,auth_epoch,
                     idle_expires_at,absolute_expires_at,step_up_expires_at)
                VALUES (%s,%s,%s,%s,sha256(convert_to(%s,'UTF8')),sha256(convert_to(%s,'UTF8')),1,
                        now()+interval '1 hour',now()+interval '2 hours',now()+interval '1 hour')
                """, (self.tenant, session, actor, assignment, session_proof, csrf))
        return {
            "tenant_id": self.tenant, "user_id": actor, "role": "MEOfficer", "session_id": session,
            "session_proof": session_proof, "csrf_proof": csrf,
        }


    @contextmanager
    def scoped_connection(self, principal):
        with connect() as db:
            self.bind(db, principal["tenant_id"])
            yield db

    def link_store(self, *, record_event=None, authority_audit=None):
        if record_event is None and authority_audit is None:
            return create_postgres_recommendation_feedback_command(
                connect=self.scoped_connection, prove_feedback=lambda *_: self.proof,
            )
        authority = create_postgres_feedback_authority(
            reader_factory=create_postgres_staff_reader, record_event=authority_audit or append_postgres_event,
        )
        return EvidencePostgres(
            self.scoped_connection, authorize=authority, prove_feedback=lambda *_: self.proof,
            record_event=record_event or append_postgres_event,
        )

    def link(self, store, *, principal=None, body=None, version='"1"', key="link"):
        return store.link_feedback(
            self.actor if principal is None else principal, self.link_scope["id"],
            self.theme_body if body is None else body, if_match=version, idempotency_key=key,
        )

    def link_fails(self, store, code, **options):
        with self.assertRaises(RecommendationError) as error:
            self.link(store, **options)
        self.assertEqual(error.exception.code, code)

    def assert_link_state(self, links, receipts, events):
        with connect() as db:
            self.bind(db)
            cursors = (
                db.execute("SELECT count(*) FROM decision.recommendation_evidence"),
                db.execute("SELECT count(*) FROM decision.recommendation_command WHERE operation = 'link_feedback'"),
                db.execute("SELECT count(*) FROM audit.audit_event WHERE event_type = 'rec.evidence_linked'"),
            )
            self.assertEqual(tuple(cursor.fetchone()[0] for cursor in cursors), (links, receipts, events))
            self.assertEqual(db.execute("""
                SELECT version, draft_sha256, evidence FROM decision.recommendation WHERE id = %s
                """, (self.link_scope["id"],)).fetchone(), (1, self.draft_hash, self.link_draft))

    def test_c04_concurrent_replay_preserves_draft_and_reproves_release(self):
        self.prepare_link()
        store = self.link_store()
        start = Barrier(2, timeout=10)

        def run_link():
            start.wait()
            return self.link(store)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run_link) for _ in range(2)]
            first, second = [future.result(timeout=15) for future in futures]
        self.assertEqual(first, second)
        self.assertEqual(first["version"], 2)
        self.assertEqual(first["evidence"], {"feedback_evidence": "linked"})
        self.assertEqual(first["draft_sha256"], self.draft_hash)
        self.link_fails(store, "version_conflict", key="different")
        self.link_fails(store, "idempotency_conflict", body={"mode": "no_feedback_evidence"})
        second_actor = self.seed_link_actor(self.link_scope["cohort_id"])
        self.link_fails(store, "version_conflict", principal=second_actor)
        self.proof = replace(self.proof, history_sha256="c" * 64)
        self.link_fails(store, "evidence_not_proved")
        self.assert_link_state(1, 1, 1)
        with connect() as db:
            self.bind(db)
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("DELETE FROM decision.recommendation_evidence")


    def test_c04_denies_scope_expiry_revoke_and_insufficient_proof(self):
        self.prepare_link()
        store = self.link_store()
        valid_proof = self.proof
        for proof in (None, replace(valid_proof, withheld=True),
                      replace(valid_proof, current=False),
                      replace(valid_proof, protections=frozenset({"floor_five"})),
                      replace(valid_proof, cohort_id=str(uuid4()))):
            with self.subTest(proof=proof):
                self.proof = proof
                self.link_fails(store, "evidence_not_proved")
        self.proof = valid_proof
        self.link_fails(store, "not_found", principal=self.actor | {"tenant_id": self.other_tenant})
        self.link_fails(store, "not_found", principal=self.actor | {"csrf_proof": str(uuid4())})
        another_cohort = str(uuid4())
        with connect() as db:
            db.execute("""
                INSERT INTO core.cohort (tenant_id,id,program_id,cohort_code,period)
                VALUES (%s,%s,%s,'L2-C04-other','[2030-01-01,2030-02-01)')
                """, (self.tenant, another_cohort, self.link_scope["program_id"]))
        self.link_fails(store, "not_found", principal=self.seed_link_actor(another_cohort))
        expired = self.seed_link_actor(self.link_scope["cohort_id"])
        with connect() as db:
            db.execute("UPDATE core.session SET idle_expires_at = now() - interval '1 minute' WHERE id = %s",
                       (expired["session_id"],))
            db.execute("UPDATE core.session SET revoked_at = now() WHERE id = %s",
                       (self.actor["session_id"],))
        self.link_fails(store, "not_found", principal=expired)
        self.link_fails(store, "not_found")
        self.assert_link_state(0, 0, 0)

    def test_c04_refusals_commit_one_attributed_denial_each(self):
        self.prepare_link()
        store = self.link_store()
        valid = self.proof
        self.proof = None
        self.link_fails(store, "evidence_not_proved")
        self.proof = valid
        self.link_fails(store, "not_found", principal=self.actor | {"csrf_proof": "wrong"})
        self.link_fails(store, "forbidden", principal=self.actor | {"role": "Trainer"})
        self.link(store)
        self.link_fails(store, "version_conflict", key="late")
        with connect() as db:
            self.bind(db)
            self.assertEqual(db.execute("""
                SELECT event_type, actor_id, actor_role, resource_type, resource_id, action, reason_code
                FROM audit.audit_event WHERE outcome = 'denied' ORDER BY occurred_at
                """).fetchall(), [
                    ("access.denied", self.actor["user_id"], "MEOfficer", "R16", resource, "C", reason)
                    for resource, reason in (
                        (self.link_scope["id"], "evidence_not_proved"), (None, "not_found"),
                        (None, "forbidden"), (self.link_scope["id"], "version_conflict"))
                ])
        self.assert_link_state(1, 1, 1)

    def test_c04_atomic_m12_failure_and_no_feedback_retry(self):
        self.prepare_link()

        def unavailable(db, event):
            self.assertTrue(append_postgres_event(db, event))
            return False

        body = {"mode": "no_feedback_evidence"}
        self.link_fails(self.link_store(authority_audit=unavailable), "audit_unavailable", body=body)
        self.link_fails(self.link_store(record_event=unavailable), "audit_unavailable", body=body)
        self.assert_link_state(0, 0, 0)
        store = self.link_store()
        self.assertEqual(self.link(store, body=body)["evidence"], {"feedback_evidence": "no_feedback_evidence"})
        self.assert_link_state(1, 1, 1)
        with connect() as db:
            db.execute("""
                INSERT INTO measure.result_status_event (tenant_id,run_id,state) VALUES (%s,%s,'stale')
                """, (self.tenant, self.link_run))
        self.link_fails(store, "run_not_current", body=body)
