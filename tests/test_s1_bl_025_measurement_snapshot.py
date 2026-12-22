"""S1-BL-026 committed-input check using the guarded import profile."""
import os
import unittest
from datetime import datetime, timezone
from fractions import Fraction
from hashlib import sha256
from json import dumps
from uuid import uuid4

import test_s1_bl_025_postgres as imports


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1", "requires -Imports")
class MeasurementSnapshotTests(unittest.TestCase):
    def test_committed_worked_example(self):
        import psycopg
        from psycopg.types.json import Jsonb
        from qisha.modules.m05.composition import make_validate_rows
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        from qisha.modules.m06.provenance import reproduce
        from qisha.modules.m06.provenance_postgres import load_run, save_run
        from qisha.modules.m06.snapshot import compute_committed, create_committed_run
        from qisha.modules.m15.numbers import parse_number

        imports.StorageTests.setUpClass()
        fixture = imports.StorageTests()
        fixture.setUp()
        pg = imports.pg
        scope = dict(fixture.scope, tenant_id=pg.TENANT_A, group_id=str(uuid4()),
                     roster_version_id=str(uuid4()))
        members = {f"L2-PSEUDO-91{i}": str(uuid4()) for i in (3, 4, 5)}
        roster = {"scope": scope, "status": "frozen", "memberships": [
            {"trainee_in_program_id": subject, "trainee_pseudo_id": pseudo, "eligible": True}
            for pseudo, subject in members.items()
        ]}
        ids = {kind: str(uuid4()) for kind in
               ("skills", "instruments", "skill-maps", "targets", "attempt-policies")}
        content = {
            "skills": {},
            "instruments": {"measurement_type": "knowledge", "scale_l": 0, "scale_u": 100},
            "skill-maps": {"skill_version_id": ids["skills"],
                           "instrument_version_id": ids["instruments"]},
            "targets": {"skill_version_id": ids["skills"], "instrument_version_id": ids["instruments"],
                        "map_version_id": ids["skill-maps"], "value": 80,
                        "valid_from": "2029-01-01", "valid_until": "2031-01-01"},
            "attempt-policies": {"instrument_version_id": ids["instruments"],
                                 "selection_rule": "first_valid"},
        }
        contents = {kind: dumps(row, sort_keys=True, separators=(",", ":"))
                    for kind, row in content.items()}
        versions = {kind: {"id": ids[kind], "sha256": sha256(row.encode()).hexdigest()}
                    for kind, row in contents.items()}
        definitions = {
            "scope": (pg.TENANT_A, scope["program_id"], scope["cohort_id"], scope["group_id"]),
            "versions": versions, "instrument": ("test", "v1"), "content": contents,
            "policy_approved_at": datetime(2029, 1, 1, tzinfo=timezone.utc),
        }
        destination = {
            "scope": scope, "versions": versions, "target": ids["targets"],
            "policy": ids["attempt-policies"], "as_of": "2030-01-01",
            "validation": {"eligible": members, "instrument": ["test", "v1"],
                           "bounds": [0, 100], "items": ["I1"], "assessors": [],
                           "occurrences": {"pre": "before", "post": "after"}, "separator": ","},
        }
        batch = fixture.store.create(fixture.scope, fixture.template["id"], "measurement",
                                     destination=destination)
        sample = [
            ("913", "pre", "70", {}), ("913", "post", "100", {}),
            ("914", "pre", "70", {}), ("914", "post", "60", {}),
            ("915", "pre", "70", {}), ("915", "post", "0", {}),
            ("915", "post", "100", {}),  # Same attempt conflicts and is quarantined.
            ("915", "post", "100", {"instrument_version": "v2"}),
            ("915", "post", "100", {"item_code": "I1"}),
        ]
        csv = "pseudo_id\n" + "".join(f"L2-PSEUDO-{member}\n" for member, *_ in sample)
        self.assertEqual(fixture.upload(batch, csv.encode())["status"], 201)
        connect = lambda user: psycopg.connect(
            host="127.0.0.1", port=fixture.db.port, dbname=pg.DATABASE,
            user=user, autocommit=True,
        )

        def work(job):
            proof = str(uuid4())
            with connect(pg.ADMIN) as db:
                db.execute("SELECT f05_03_private.claim_job(%s,%s,sha256(convert_to(%s,'UTF8')))",
                           (pg.TENANT_A, job, proof))
            with connect(pg.WORKER) as db:
                return perform(db, proof, job, lambda *args: True, make_validate_rows(parse_number),
                               ingest_committed, fixture.audit,
                               verify_destination=lambda *args: destination)

        rule = {"scope": scope, "target": versions["targets"], "universal": True}
        with connect(pg.ADMIN) as db:
            for i, (member, occasion, score, overrides) in enumerate(sample, 1):
                cells = dict(trainee_pseudo_id=f"L2-PSEUDO-{member}", occasion=occasion,
                             raw_score=score, attempt_seq="1", instrument_code="test",
                             instrument_version="v1", result_status="submitted",
                             assessment_timestamp="2030-01-01T12:00:00Z")
                cells.update(overrides)
                db.execute('UPDATE "import".source_record SET cells=%s WHERE batch_id=%s AND row_locator=%s',
                           (Jsonb(cells), batch, i))
            counts = work(fixture.command(batch, "validate", 2))
            self.assertEqual(counts["quarantined_conflict"], 2)
            self.assertEqual(counts["rejected"], 1)
            inputs = dict(scope=scope, roster=roster, definitions=definitions, applicability=rule)
            with self.assertRaises(PermissionError):
                compute_committed(db, batch, **inputs)
            with self.assertRaises(PermissionError):
                create_committed_run(db, batch, **inputs)
            work(fixture.command(batch, "commit", 4, counts, "measurement-commit"))
            group_key = tuple(scope[key] for key in ("tenant_id", "program_id", "cohort_id", "group_id"))
            db.execute("""
                INSERT INTO core.cohort_group (tenant_id, program_id, cohort_id, id)
                VALUES (%s, %s, %s, %s)
                """, group_key)
            db.execute("""
                INSERT INTO core.roster_version (tenant_id, program_id, cohort_id, group_id, id)
                VALUES (%s, %s, %s, %s, %s)
                """, (*group_key, scope["roster_version_id"]))
            for pseudo, subject in members.items():
                db.execute("""
                    INSERT INTO core.trainee_in_program (tenant_id, program_id, id, pseudo_id)
                    VALUES (%s, %s, %s, %s)
                    """, (*group_key[:2], subject, pseudo))
                db.execute("""
                    INSERT INTO core.roster_membership
                      (tenant_id, program_id, roster_id, id, trainee_id, eligible)
                    VALUES (%s, %s, %s, %s, %s, true)
                    """, (*group_key[:2], scope["roster_version_id"], uuid4(), subject))
            db.execute("""
                UPDATE core.roster_version
                SET version=2, frozen_at=statement_timestamp(), frozen_by=%s
                WHERE (tenant_id, id)=(%s, %s)
                """, (fixture.actor, scope["tenant_id"], scope["roster_version_id"]))
            result = compute_committed(db, batch, **inputs)
            run = create_committed_run(db, batch, **inputs)
            self.assertEqual(run.result, result)
            with db.transaction():
                save_run(db, scope, batch, run)
            # Concrete aggregation uses current M01/M03 SQL authority and the
            # just-committed M05 source, not a permit or receipt callback.
            from contextlib import contextmanager
            from qisha.composition import create_postgres_aggregation_profile
            @contextmanager
            def application(proof):
                with connect(pg.APP) as app, app.transaction():
                    app.execute("SELECT app.bind_session('l2-session-a')")
                    yield app
            service = create_postgres_aggregation_profile(open_application=application)
            request = dict(scope, run_id=run.id)
            en = service.aggregate(fixture.proof, [request], language="en")
            ar = service.aggregate(fixture.proof, [request], language="ar")
            self.assertEqual(en["operation"], "completed")
            self.assertEqual(en["disclosure"], "withheld")
            self.assertEqual(en["projection"]["metrics"], ar["projection"]["metrics"])
            self.assertNotIn("members", str(en))
            with self.assertRaises(Exception):
                service.aggregate(fixture.proof, [request, dict(request, cohort_id=str(uuid4()))])
            with self.assertRaises(PermissionError):
                service.aggregate(fixture.proof, [request, request])
            db.execute("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(), "
                       "revocation_reason='scope_revoked' WHERE tenant_id=%s AND user_id=%s",
                       (scope["tenant_id"], fixture.actor))
            with self.assertRaises(Exception):
                service.aggregate(fixture.proof, [request])

            self.assertEqual(db.execute("SELECT count(*) FROM measure.aggregate_read_context").fetchone()[0], 0)
            self.assertGreaterEqual(db.execute(
                "SELECT count(*) FROM audit.audit_event WHERE actor_id=%s "
                "AND event_type='measurement.aggregate_access' AND outcome='denied' "
                "AND resource_id IS NULL", (fixture.actor,)).fetchone()[0], 2)
            with connect(pg.APP) as unprivileged:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    unprivileged.execute("SELECT * FROM measure.aggregate_read_context")
            persisted = load_run(db, scope, run.id)
            self.assertTrue(reproduce(persisted)["match"])
            self.assertEqual(tuple(result[k] for k in ("E", "K", "V", "A")), (3, 2, 2, 1))
            self.assertEqual(result["improvement_pp"], Fraction(10))
            self.assertEqual(result["mean_gap_pp"], Fraction(10))
            self.assertEqual(result["exclusions"], {"EX-MISSING-POST": 1})
            inputs["applicability"] = dict(rule, target={"id": str(uuid4())})
            self.assertEqual(compute_committed(db, batch, **inputs)["V"], 0)
            no_applicability = create_committed_run(db, batch, **inputs)
            self.assertEqual(no_applicability.result["V"], 0)
            self.assertTrue(reproduce(no_applicability)["match"])
            self.assertNotEqual(run.input_manifest_sha256, no_applicability.input_manifest_sha256)
            inputs["scope"] = dict(scope, roster_version_id=str(uuid4()))
            inputs["roster"] = dict(roster, scope=inputs["scope"])
            with self.assertRaises(PermissionError):
                compute_committed(db, batch, **inputs)
