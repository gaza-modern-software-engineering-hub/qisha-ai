import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_BL020_PG"), "PG gated")
class AggregateExportPostgresTests(unittest.TestCase):
    """gov.commit_export as the non-owner qisha_app role.

    The security-definer function is the only app write path: it
    validates the tenant session binding, same-tenant snapshot and
    grant scope/window, and inserts export_request plus the
    export.executed audit event atomically.  Direct inserts,
    updates and deletes fail; both tables are append-only even
    for the owner.
    """

    def test_commit_export_atomic_as_app_role(self):
        import hashlib
        import json

        import psycopg

        tenant = "11111111-1111-4111-8111-111111111111"
        other = "22222222-2222-4222-8222-222222222222"
        actor = "33333333-3333-4333-8333-333333333333"
        grant = "44444444-4444-4444-8444-444444444444"
        program = "55555555-5555-4555-8555-555555555555"
        cohort = "66666666-6666-4666-8666-666666666666"
        group = "77777777-7777-4777-8777-777777777777"
        report_id = "report-" + "a" * 32
        other_report = "report-" + "b" * 32
        scope = json.dumps({"program_id": program,
                            "cohort_id": cohort, "group_id": group})
        dsn = "host=127.0.0.1 port=55447 dbname=qisha_f05_03_test"
        with psycopg.connect(dsn + " user=postgres") as conn:
            for t in (tenant, other):
                conn.execute(
                    "INSERT INTO core.tenant VALUES "
                    "(%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING",
                    (t,))
            for proof, t in (("proof", tenant),
                             ("other-proof", other)):
                conn.execute(
                    "INSERT INTO f05_03_private.session_grant "
                    "(digest,tenant_id,login_role,expires_at) VALUES "
                    "(%s,%s,'qisha_app',now()+interval '1 hour') "
                    "ON CONFLICT (digest) DO UPDATE SET "
                    "expires_at=EXCLUDED.expires_at",
                    (hashlib.sha256(proof.encode()).digest(), t))
            for t, rid in ((tenant, report_id),
                           (other, other_report)):
                conn.execute(
                    "INSERT INTO gov.report_snapshot (tenant_id,id,"
                    "cohort_id,report_type,calculation_run_id,state,"
                    "history_epoch,projection) VALUES "
                    "(%s,%s,%s,'cohort','run-1','withheld','e-1',"
                    "jsonb_build_object('id',%s::text,"
                    "'state','withheld')) ON CONFLICT DO NOTHING",
                    (t, rid, cohort, rid))
            conn.commit()
            # The function refuses non-app callers (no session
            # binding, wrong session_user).
            with self.assertRaises(Exception):
                conn.execute(
                    "SELECT * FROM gov.commit_export(%s,%s,%s,%s,%s,"
                    "%s,%s::jsonb,now()-interval '1 hour',"
                    "now()+interval '1 hour')",
                    (tenant, "export-" + "9" * 32, actor, report_id,
                     grant, "d" * 64, scope))
            conn.rollback()
            # No content column exists by design.
            columns = [row[0] for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='gov' AND "
                "table_name='export_request'").fetchall()]
            self.assertNotIn("content", columns)
            self.assertNotIn("csv", columns)

        def commit_as(proof, tenant_id, export_id, rid, sha,
                      grant_scope=scope,
                      valid_from="now()-interval '1 hour'",
                      valid_to="now()+interval '1 hour'"):
            with psycopg.connect(dsn + " user=qisha_app") as conn:
                conn.execute("SELECT app.bind_session(%s)", (proof,))
                row = conn.execute(
                    "SELECT * FROM gov.commit_export(%s,%s,%s,%s,%s,"
                    f"%s,%s::jsonb,{valid_from},{valid_to})",
                    (tenant_id, export_id, actor, rid, grant, sha,
                     grant_scope)).fetchone()
                conn.commit()
                return row

        # Atomic pair as qisha_app: export_request + audit event.
        row = commit_as("proof", tenant, "export-" + "c" * 32,
                        report_id, "d" * 64)
        self.assertEqual(row[0], "export-" + "c" * 32)
        self.assertTrue(row[1].startswith("export-audit-"))
        self.assertIsNotNone(row[2])
        # No replay uniqueness: same report/grant/sha is a new row.
        commit_as("proof", tenant, "export-" + "1" * 32,
                  report_id, "d" * 64)
        commit_as("other-proof", other, "export-" + "e" * 32,
                  other_report, "f" * 64)

        failures = [
            # Cross-tenant snapshot under this tenant binding.
            ("proof", tenant, "export-" + "2" * 32, other_report,
             "d" * 64, {}),
            # Tenant argument not matching the session binding.
            ("proof", other, "export-" + "3" * 32, other_report,
             "d" * 64, {}),
            # Bad sha256 (atomic: no audit row either).
            ("proof", tenant, "export-" + "4" * 32, report_id,
             "xyz", {}),
            # Expired grant window at commit time.
            ("proof", tenant, "export-" + "5" * 32, report_id,
             "d" * 64,
             {"valid_from": "now()-interval '2 hours'",
              "valid_to": "now()-interval '1 hour'"}),
            # Grant scope cohort not matching the snapshot cohort.
            ("proof", tenant, "export-" + "6" * 32, report_id,
             "d" * 64,
             {"grant_scope": json.dumps(
                 {"program_id": program,
                  "cohort_id":
                  "88888888-8888-4888-8888-888888888888"})}),
            # Scope without a program bound / with extra keys.
            ("proof", tenant, "export-" + "7" * 32, report_id,
             "d" * 64,
             {"grant_scope": json.dumps({"cohort_id": cohort})}),
            ("proof", tenant, "export-" + "8" * 32, report_id,
             "d" * 64,
             {"grant_scope": json.dumps(
                 {"program_id": program, "tenant_id": tenant})}),
            # Duplicate export id rolls back the pair.
            ("proof", tenant, "export-" + "c" * 32, report_id,
             "d" * 64, {}),
        ]
        for proof, t, export_id, rid, sha, kwargs in failures:
            with self.assertRaises(Exception, msg=export_id):
                commit_as(proof, t, export_id, rid, sha, **kwargs)

        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof')")
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM gov.export_request"
            ).fetchone()[0], 2)  # cross-tenant invisible
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM gov.export_audit_event "
                "WHERE event_type='export.executed'"
            ).fetchone()[0], 2)
            joined = conn.execute(
                "SELECT count(*) FROM gov.export_request r JOIN "
                "gov.export_audit_event a ON a.tenant_id=r.tenant_id "
                "AND a.export_request_id=r.id AND a.sha256=r.sha256 "
                "AND a.grant_id=r.grant_id AND a.actor_id=r.actor_id"
            ).fetchone()[0]
            self.assertEqual(joined, 2)
            conn.rollback()
            # Direct insert/update/delete are not granted.
            for statement in (
                    "INSERT INTO gov.export_request (tenant_id,id,"
                    "actor_id,report_snapshot_id,grant_id,sha256,"
                    "state,data_label) VALUES (%s,%s,%s,%s,%s,%s,"
                    "'executed','SYNTHETIC L2')",
                    "UPDATE gov.export_request SET sha256=%s",
                    "DELETE FROM gov.export_request"):
                with self.assertRaises(Exception):
                    conn.execute("SELECT app.bind_session('proof')")
                    if statement.startswith("INSERT"):
                        conn.execute(statement, (
                            tenant, "export-" + "a" * 32, actor,
                            report_id, grant, "d" * 64))
                    elif statement.startswith("UPDATE"):
                        conn.execute(statement, ("e" * 64,))
                    else:
                        conn.execute(statement)
                conn.rollback()

        # Append-only even for the table owner (trigger), and an
        # owner-inserted export_request without its audit event
        # cannot commit (deferred pair trigger).
        with psycopg.connect(dsn + " user=postgres") as conn:
            conn.execute("SET ROLE qisha_f05_03_owner")
            with self.assertRaises(Exception):
                conn.execute(
                    "UPDATE gov.export_request SET sha256=%s "
                    "WHERE tenant_id=%s", ("e" * 64, tenant))
            conn.rollback()
            conn.execute("SET ROLE qisha_f05_03_owner")
            with self.assertRaises(Exception):
                conn.execute(
                    "DELETE FROM gov.export_audit_event "
                    "WHERE tenant_id=%s", (tenant,))
            conn.rollback()
            conn.execute("SET ROLE qisha_f05_03_owner")
            conn.execute(
                "INSERT INTO gov.export_request (tenant_id,id,"
                "actor_id,report_snapshot_id,grant_id,sha256,state,"
                "data_label) VALUES (%s,%s,%s,%s,%s,%s,'executed',"
                "'SYNTHETIC L2')",
                (tenant, "export-" + "b" * 32, actor, report_id,
                 grant, "d" * 64))
            with self.assertRaises(Exception):
                conn.commit()
            conn.rollback()

@unittest.skipUnless(os.environ.get("QISHA_BL020_PG"), "PG gated")
class CanonicalExportAuthorityTests(unittest.TestCase):
    def test_tenant_only_proof_cannot_attest_export_grant(self):
        import hashlib
        import psycopg
        dsn = 'host=127.0.0.1 port=55447 dbname=qisha_f05_03_test'
        tenant = '11111111-1111-4111-8111-111111111111'
        proof = 'export-tenant-only-proof'
        with psycopg.connect(dsn + ' user=postgres') as admin:
            admin.execute("INSERT INTO core.tenant VALUES (%s,'L2','L2 SYNTHETIC') ON CONFLICT DO NOTHING", (tenant,))
            admin.execute("INSERT INTO f05_03_private.session_grant (digest,tenant_id,login_role,expires_at) VALUES (%s,%s,'qisha_app',now()+interval '1 hour') ON CONFLICT (digest) DO UPDATE SET expires_at=EXCLUDED.expires_at", (hashlib.sha256(proof.encode()).digest(), tenant))
        with psycopg.connect(dsn + ' user=qisha_app') as app:
            app.execute('SELECT app.bind_session(%s)', (proof,))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                app.execute("SELECT * FROM gov.commit_export(%s,%s,%s,%s,%s,%s,%s::jsonb,now()-interval '1 hour',now()+interval '1 hour',%s)", (tenant, 'export-'+'7'*32, '33333333-3333-4333-8333-333333333333', 'report-'+'a'*32, '44444444-4444-4444-8444-444444444444', 'd'*64, '{"program_id":"55555555-5555-4555-8555-555555555555"}', proof))
