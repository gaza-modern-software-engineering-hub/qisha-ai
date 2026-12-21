"""Guarded PostgreSQL 18 tests for private recommendation storage."""
import hashlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg import errors
from psycopg.types.json import Jsonb

from qisha.modules.m06.provenance_postgres import save_run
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
