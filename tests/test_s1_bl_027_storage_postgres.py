"""Internal calculation evidence in the guarded F05-03 imports profile."""
import os
import unittest
from uuid import uuid4

import test_s1_bl_025_postgres as imports
from test_s1_bl_027_provenance import snapshot

from qisha.modules.m03.contracts import roster_scope_key
from qisha.modules.m06.provenance import CalculationRun, reproduce
from qisha.modules.m06.provenance_postgres import load_run, mark_run_stale, save_run


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1", "requires -Imports")
class ProvenanceStorageTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.types.json import Jsonb

        imports.StorageTests.setUpClass()
        fixture = imports.StorageTests()
        fixture.setUp()
        pg = imports.pg
        self.connect = lambda role=pg.ADMIN: psycopg.connect(
            host="127.0.0.1", port=fixture.db.port, dbname=pg.DATABASE,
            user=role, autocommit=True,
        )
        self.scope = dict(fixture.scope, tenant_id=pg.TENANT_A,
                          group_id=str(uuid4()), roster_version_id=str(uuid4()))
        key = roster_scope_key(self.scope)
        self.batch = str(uuid4())
        trainee = str(uuid4())
        data = snapshot()
        data.update(scope=self.scope, source={"batch": self.batch, "destination_sha256": "a" * 64})
        data["versions"]["roster"] = self.scope["roster_version_id"]
        self.run_record = CalculationRun.create(snapshot=data)
        with self.connect() as db, db.transaction():
            db.execute("""
                INSERT INTO core.cohort_group (tenant_id,program_id,cohort_id,id)
                VALUES (%s,%s,%s,%s)
                """, key[:4])
            db.execute("""
                INSERT INTO core.roster_version (tenant_id,program_id,cohort_id,group_id,id)
                VALUES (%s,%s,%s,%s,%s)
                """, key)
            db.execute("""
                INSERT INTO core.trainee_in_program (tenant_id,program_id,id,pseudo_id)
                VALUES (%s,%s,%s,'L2-PSEUDO-SYNTHETIC')
                """, (*key[:2], trainee))
            db.execute("""
                INSERT INTO core.roster_membership
                    (tenant_id,program_id,roster_id,id,trainee_id,eligible)
                VALUES (%s,%s,%s,%s,%s,true)
                """, (*key[:2], key[4], uuid4(), trainee))
            db.execute("""
                UPDATE core.roster_version
                SET version=2,frozen_at=statement_timestamp(),frozen_by=%s
                WHERE (tenant_id,id)=(%s,%s)
                """, (fixture.actor, key[0], key[4]))
            db.execute("""
                INSERT INTO "import".import_batch
                    (tenant_id,id,program_id,cohort_id,template_id,template_digest,creator,
                     replay_key,request_digest,state,destination,destination_digest,validation)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'measurement','synthetic','committed',%s,%s,%s)
                """, (key[0], self.batch, *key[1:3], fixture.template["id"], fixture.digest,
                      fixture.actor, Jsonb({"scope": self.scope}), "a" * 64,
                      Jsonb({"snapshot": {"destination_digest": "a" * 64}})))

    def test_persist_reopen_and_enforce_scope(self):
        import psycopg

        run = self.run_record
        with self.connect() as db, db.transaction():
            self.assertEqual(save_run(db, self.scope, self.batch, run), run)
            self.assertEqual(save_run(db, self.scope, self.batch, run), run)
        with self.connect() as db:
            restored = load_run(db, self.scope, run.id)
            self.assertEqual(restored, run)
            self.assertTrue(reproduce(restored)["match"])
            for alternate in (dict(self.scope, tenant_id=imports.pg.TENANT_B),
                              dict(self.scope, group_id=str(uuid4()))):
                self.assertIsNone(load_run(db, alternate, run.id))
            with self.assertRaises(psycopg.errors.RaiseException):
                db.execute("UPDATE measure.calculation_run SET result_payload='{}'")
        with self.connect(imports.pg.APP) as db:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                load_run(db, self.scope, run.id)

    def test_failed_audit_rolls_back_stale_event_and_retry_is_idempotent(self):
        run = self.run_record

        def audit(db, event):
            db.execute("INSERT INTO audit_probe VALUES (%s)", (event["action"],))

        def failed_audit(db, event):
            audit(db, event)
            raise RuntimeError("synthetic audit failure")

        with self.connect() as db:
            db.execute("CREATE TEMP TABLE audit_probe (action text)")
            with db.transaction():
                save_run(db, self.scope, self.batch, run)
            with self.assertRaisesRegex(RuntimeError, "synthetic audit failure"):
                mark_run_stale(db, self.scope, run.id, reason="source_corrected",
                               record_event=failed_audit)
            self.assertEqual(load_run(db, self.scope, run.id).state, "current")
            self.assertEqual(db.execute("SELECT action FROM audit_probe").fetchall(), [])
            self.assertTrue(mark_run_stale(db, self.scope, run.id, reason="source_corrected",
                                           record_event=audit))
            self.assertFalse(mark_run_stale(db, self.scope, run.id, reason="source_corrected",
                                            record_event=audit))
            restored = load_run(db, self.scope, run.id)
            self.assertEqual(restored.state, "stale")
            self.assertEqual(restored.result, run.result)
            self.assertEqual(db.execute("SELECT action FROM audit_probe").fetchall(),
                             [("calc.marked_stale",)])
