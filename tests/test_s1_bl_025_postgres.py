"""Disposable loopback integration using the F05-03 identity check."""
import os
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import test_f05_03_postgres as pg


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1", "requires -Imports")
class StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.PostgresIsolationTests.setUpClass()
        cls.db = pg.PostgresIsolationTests()

    def setUp(self):
        import psycopg
        from qisha.modules.m05.import_gate import template_content_sha256
        from qisha.modules.m05.storage import Store
        self.db.seed()
        self.template = {
            "id": str(uuid4()), "format": "csv", "status": "approved",
            "fields": {"pseudo_id": {"classification": "required", "type": "pseudo_id"}},
            "max_rows": 10, "max_cell_chars": 100, "max_columns": 3, "max_bytes": 1024,
        }
        self.actor = str(uuid4())
        self.scope = {"program_id": "f0503000-0000-4000-8000-000000000011", "cohort_id": pg.COHORT}
        self.digest = template_content_sha256(self.template)
        self.proof = str(uuid4())
        approver, role = str(uuid4()), str(uuid4())
        from json import dumps
        self.db.rows(pg.ADMIN, f"""
            INSERT INTO core.user_account VALUES
                ('{pg.TENANT_A}','{self.actor}',1,true),
                ('{pg.TENANT_A}','{approver}',1,true);
            INSERT INTO gov.role_assignment
              (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
              VALUES ('{pg.TENANT_A}','{role}','{self.actor}','MEOfficer',
                      '{self.scope["program_id"]}','{pg.COHORT}',
                      tstzrange(now()-interval '1 day',NULL),'{self.actor}','{approver}','{uuid4()}');
            INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
              VALUES ('{pg.TENANT_A}','{uuid4()}','{self.actor}','{self.scope["program_id"]}','{pg.COHORT}',
                      'me',tstzrange(now()-interval '1 day',NULL));
            INSERT INTO core.session
              (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,auth_epoch,
               idle_expires_at,absolute_expires_at,step_up_expires_at)
              VALUES ('{pg.TENANT_A}','{uuid4()}','{self.actor}','{role}',
                      sha256(convert_to('{self.proof}','UTF8')),sha256(convert_to('synthetic-csrf','UTF8')),
                      1,now()+interval '1 hour',now()+interval '2 hours',now()+interval '1 hour');
            INSERT INTO defs.import_template_version
            VALUES ('{pg.TENANT_A}', '{self.template["id"]}', 'T-08',
                    '{dumps(self.template)}', '{self.digest}', 'approved');
        """)
        self.connect = lambda: psycopg.connect(host="127.0.0.1", port=self.db.port,
                                               dbname=pg.DATABASE, user=pg.APP, autocommit=True)
        self.allowed = True
        self.fail = False
        self.store = Store(self.connect, self.authority, self.audit, lambda *args: self.allowed)

    def authority(self, db, scope, action):
        db.execute("SELECT app.bind_session('l2-session-a')")
        db.execute("SELECT set_config('qisha.import_session_proof', %s, true)", (self.proof,))
        if self.allowed and scope == self.scope:
            return pg.TENANT_A, self.actor

    def audit(self, db, event, batch, **provenance):
        if self.fail:
            raise RuntimeError
        from qisha.modules.m12.ports import append_import_event
        append_import_event(db, event, batch, **provenance)

    def create(self, key="one"):
        return self.store.create(self.scope, self.template["id"], key)

    def test_replay(self):
        from qisha.modules.m05.lifecycle import Conflict
        first = self.create()
        self.assertEqual(first, self.create())
        with self.assertRaises(Conflict):
            self.store.create(self.scope, str(uuid4()), "one")
        self.allowed = False
        with self.assertRaises(PermissionError):
            self.create()

    def test_rollback(self):
        self.fail = True
        with self.assertRaises(RuntimeError):
            self.create()
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT count(*) FROM "import".import_batch'), ["0"])

    def test_tenant(self):
        self.create()
        self.assertEqual(self.db.rows(pg.APP, "BEGIN;" + self.db.bind(pg.TENANT_B)
                                     + 'SELECT count(*) FROM "import".import_batch; COMMIT;'), ["0"])

    def test_concurrent_create(self):
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(len(set(pool.map(self.create, ["same", "same"]))), 1)

    def upload(self, batch, body, state="awaiting_upload"):
        from dataclasses import replace
        from test_f05_06_import_gate import ImportGateTests, NOW, PURPOSE
        fixture = ImportGateTests()
        fixture.setUp()
        principal = replace(fixture.principal, tenant_id=pg.TENANT_A, user_id=self.actor)
        resource = replace(fixture.batch, tenant_id=pg.TENANT_A, resource_id=batch,
                           program_id=self.scope["program_id"], cohort_id=pg.COHORT,
                           state=state, created_by=self.actor, owner_id=self.actor)
        from types import SimpleNamespace
        return self.store.upload(self.scope, resource, principal, PURPOSE, "text/csv",
                                 lambda limit: body[:limit],
                                 lambda **_: SimpleNamespace(decision="permit", reason_code=None),
                                 lambda: NOW)

    def test_upload_race(self):
        batch = self.create()
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.upload(batch, b"pseudo_id\nSYN-L2-913\n"), range(2)))
        self.assertEqual(sorted(r["status"] for r in results), [200, 201])
        self.assertEqual(self.upload(batch, b"pseudo_id\nSYN-L2-913\n", "staged")["status"], 200)
        self.assertEqual(self.upload(batch, b"pseudo_id\nSYN-L2-914\n", "staged")["status"], 409)
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT count(*) FROM "import".source_record'), ["1"])

    def test_rejection_and_audit_failure(self):
        batch = self.create()
        result = self.upload(batch, b"pseudo_id,email\nSYN-L2-913,private\n")
        self.assertEqual(result["status"], 422)
        self.assertNotIn("private", str(result))
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["rejected"])
        batch = self.create("replacement")
        self.fail = True
        with self.assertRaises(RuntimeError):
            self.upload(batch, b"pseudo_id\nSYN-L2-913\n")
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT count(*) FROM "import".source_record'), ["0"])

    def test_no_direct_commit(self):
        batch = self.create()
        with self.connect() as db, db.transaction():
            self.authority(db, self.scope, "upload")
            with self.assertRaises(Exception) as error, db.transaction():
                db.execute("""UPDATE "import".import_batch SET state='committed' WHERE id=%s""", (batch,))
            self.assertEqual(error.exception.sqlstate, "42501")

    def test_revoked_during_audit(self):
        self.store.audit = lambda *_: setattr(self, "allowed", False)
        with self.assertRaises(PermissionError):
            self.create()
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT count(*) FROM "import".import_batch'), ["0"])

    def test_duplicate_intent(self):
        body = b"pseudo_id\nSYN-L2-913\n"
        first = self.create()
        self.assertEqual(self.upload(first, body)["status"], 201)
        duplicate = self.create("duplicate")
        self.assertEqual(self.upload(duplicate, body)["id"], first)
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch '
                                     'WHERE reimport_of IS NOT NULL'), ["discarded"])

    def command(self, batch, action, version, counts=None, key="check"):
        return self.store.command(self.scope, batch, action, version, counts, key)

    def work(self, job, *, fail=False):
        import psycopg
        from qisha.modules.m05.lifecycle import Finding
        from qisha.modules.m05.worker import perform
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"""
            SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}',
                sha256(convert_to('{proof}', 'UTF8')))
        """)
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            self.fail = fail
            from qisha.modules.m06.ports import ingest_committed
            def ingest(db, batch, rows):
                ingest_committed(db, batch, rows)
                self.effects.extend(rows)
            return perform(db, proof, job, lambda *args: self.allowed,
                           lambda db, batch, rows: ([Finding(row["pseudo_id"], "1") for row in rows],
                                                    {"synthetic": getattr(self, "snapshot", "snapshot")}),
                           ingest, self.audit)

    def validated(self):
        batch = self.create()
        self.upload(batch, b"pseudo_id\nSYN-L2-913\nSYN-L2-913\n")
        self.effects = []
        job = self.command(batch, "validate", 2)
        self.assertEqual(job, self.command(batch, "validate", 2))
        counts = self.work(job)
        self.assertEqual(counts["duplicate_collapsed"], 1)
        self.assertEqual(self.effects, [])
        return batch, counts

    def test_atomic_commit(self):
        from qisha.modules.m05.lifecycle import Conflict
        batch, counts = self.validated()
        with self.assertRaises(Conflict):
            self.command(batch, "commit", 4, dict(counts, accepted=2), "stale")
        with ThreadPoolExecutor(2) as pool:
            jobs = list(pool.map(lambda _: self.command(batch, "commit", 4, counts, "commit"), range(2)))
        self.assertEqual(jobs[0], jobs[1])
        self.work(jobs[0])
        self.assertEqual(len(self.effects), 1)
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM audit.audit_event "
                                     "WHERE event_type='import.committed'"), ["1"])
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM measurement.observation"), ["1"])
        self.assertEqual(self.store.read(self.scope, batch, "diagnostics")[0]["reason_code"],
                         "EX-DUP-IDENTICAL")
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["committed"])

    def test_worker_rollback(self):
        batch, counts = self.validated()
        job = self.command(batch, "commit", 4, counts, "commit")
        with self.assertRaises(RuntimeError):
            self.work(job, fail=True)
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["commit_pending"])
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM \"import\".record_status_event WHERE provenance='commit'"), ["0"])
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM measurement.observation"), ["0"])

    def test_cancel(self):
        batch = self.create()
        code, note = "import_cancelled_by_request", "Synthetic cancellation."
        self.store.command(self.scope, batch, "cancel", 1, None, "cancel",
                           reason_code=code, reason_note=note)
        self.store.command(self.scope, batch, "cancel", 1, None, "cancel",
                           reason_code=code, reason_note=note)
        self.assertEqual(self.db.rows(pg.ADMIN, """
            SELECT count(*) FROM audit.audit_event e JOIN "import".justification j
            ON (j.tenant_id,j.id,j.audit_ref)=(e.tenant_id,e.justification_ref,e.id)
            WHERE e.event_type='import.discarded' AND e.reason_code='import_cancelled_by_request'
              AND j.note='Synthetic cancellation.'
        """), ["1"])
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["discarded"])

    def test_network(self):
        from http.client import HTTPConnection
        from json import dumps, loads
        from threading import Thread
        from wsgiref.simple_server import make_server
        from qisha.modules.m05.http import application

        app = application(lambda env, action, batch: self.store
                          if env.get("HTTP_AUTHORIZATION") == "Synthetic" else None,
                          lambda *args: self.scope, lambda *args: None)
        with make_server("127.0.0.1", 0, app) as server:
            t = Thread(target=server.serve_forever, daemon=True)
            t.start()
            def send(method, path, body=None, auth=True, **headers):
                client = HTTPConnection("127.0.0.1", server.server_port, timeout=8)
                try:
                    if auth:
                        headers["Authorization"] = "Synthetic"
                    headers["Content-Type"] = "application/json"
                    client.request(method, "/api/v1/import-batches" + path,
                                   dumps(body) if body is not None else None, headers)
                    response = client.getresponse()
                    return response.status, loads(response.read())
                finally:
                    client.close()
            try:
                self.assertEqual(send("GET", "", auth=False)[0], 401)
                body = {"scope": self.scope, "template_version_id": self.template["id"]}
                headers = {"Idempotency-Key": str(uuid4())}
                self.assertEqual(send("POST", "", dict(body, tenant_id=pg.TENANT_B), **headers)[0], 400)
                status, result = send("POST", "", body, **headers)
                self.assertEqual(status, 201)
                path = "/" + result["id"]
                self.assertEqual(send("GET", path)[1]["state"], "awaiting_upload")
                self.assertEqual(len(send("GET", "")[1]["data"]), 1)
                self.assertEqual(send("GET", path + "/diagnostics")[1]["data"], [])
                self.assertEqual(send("GET", path + "/records")[1]["data"], [])
                self.assertEqual(send("POST", path + "/commit", {})[0], 428)
                self.assertEqual(send("GET", "?state=validated")[1]["data"], [])
                self.assertEqual(send("GET", path + "/records?pseudo_id_prefix=ab")[0], 400)
                self.assertEqual(send("POST", path + "/cancel", {"reason": {"code": "import_cancelled_by_request"}},
                                      **{"If-Match": '"2"'})[0], 412)
            finally:
                server.shutdown()
                t.join()

    def test_cancel_validation(self):
        batch = self.create()
        self.upload(batch, b"pseudo_id\nSYN-L2-913\n")
        job = self.command(batch, "validate", 2)
        self.command(batch, "cancel", 3, key="cancel")
        self.assertEqual(self.db.rows(pg.ADMIN, f"SELECT state FROM core.job WHERE id='{job}'"), ["cancelled"])


    def test_destination_persisted_and_chain_and_denial(self):
        destination = {"scope": self.scope, "target": "t", "validation": {
            "eligible": {}, "instrument": ["t", "v1"], "occurrences": {},
            "items": [], "assessors": [], "bounds": [0, 10]}}
        batch = self.store.create(self.scope, self.template["id"], "dest",
                                  destination=destination)
        self.assertEqual(self.store.create(self.scope, self.template["id"], "dest",
                                           destination=destination), batch)
        rows = self.db.rows(pg.ADMIN, 'SELECT destination_digest IS NOT NULL FROM "import".import_batch')
        self.assertEqual(rows, ["t"])
        chain = self.db.rows(pg.ADMIN, "SELECT count(*) FROM audit.audit_event "
                                       "WHERE event_hash IS NOT NULL AND prev_hash IS NOT NULL")
        self.assertNotEqual(chain, ["0"])
        self.allowed = False
        with self.assertRaises(PermissionError):
            self.command(batch, "cancel", 1, key="deny")
        self.allowed = True
        denied = self.db.rows(pg.ADMIN, "SELECT count(*) FROM audit.audit_event "
                                        "WHERE event_type='import.denied' AND outcome='denied'")
        self.assertTrue(denied == ["1"], denied)

    def test_validation_error_is_left_to_the_retry_rules(self):
        import psycopg
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        batch = self.create()
        self.upload(batch, b"pseudo_id\nSYN-L2-913\n")
        job = self.command(batch, "validate", 2)
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                               f"sha256(convert_to('{proof}', 'UTF8')))")
        def boom(db, batch_id, rows, destination):
            raise RuntimeError("synthetic validation failure")
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            # The error reaches the worker process, which decides between retry and failure.
            with self.assertRaisesRegex(RuntimeError, "synthetic validation failure"):
                perform(db, proof, job, lambda *args: True, boom, ingest_committed, self.audit)
        self.assertEqual(self.job(job), "leased|0|3|")
        self.crash(job)
        self.assertEqual(self.reap()[0], "ready")
        self.work(job)
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["validated"])

    def test_cancel_wins_during_validation(self):
        import psycopg
        from qisha.modules.m05.lifecycle import Conflict, Finding
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        batch = self.create()
        self.upload(batch, b"pseudo_id\nSYN-L2-913\n")
        job = self.command(batch, "validate", 2)
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                               f"sha256(convert_to('{proof}', 'UTF8')))")
        def cancelling(db, batch_id, rows, destination):
            self.command(batch, "cancel", 3, key="cancel-active")
            return [Finding("SYN-L2-913", "1")], {"synthetic": "snapshot"}
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            with self.assertRaises((Conflict, PermissionError)):
                perform(db, proof, job, lambda *args: True, cancelling,
                        ingest_committed, self.audit)
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'),
                         ["discarded"])

    def test_stale_snapshot(self):
        batch, counts = self.validated()
        job = self.command(batch, "commit", 4, counts, "commit")
        self.snapshot = "changed"
        self.work(job)
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["commit_failed"])
        self.assertEqual(self.effects, [])

    def test_quarantine_case_status_events_and_scoped_reads(self):
        import psycopg
        from qisha.modules.m05.lifecycle import Finding
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        batch = self.create()
        self.upload(batch, b"pseudo_id\nSYN-L2-913\nSYN-L2-913\nSYN-L2-914\n")
        self.assertEqual(self.store.trainees(self.scope), [])
        job = self.command(batch, "validate", 2)
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                               f"sha256(convert_to('{proof}', 'UTF8')))")
        findings = [Finding("key-1", "1"), Finding("key-1", "2"),
                    Finding("key-2", None, "missing_incomplete", "EX-MISSING-PRE")]
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            counts = perform(db, proof, job, lambda *args: True,
                             lambda db, b, rows, dest: (findings, {"s": 1}),
                             ingest_committed, self.audit)
        self.assertEqual(counts["quarantined_conflict"], 2)
        self.assertEqual(counts["missing_incomplete"], 1)
        cases = self.store.quarantine_cases(self.scope, batch)
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["state"], "open")
        self.assertEqual(len(cases[0]["record_ids"]), 2)
        detail = self.store.read_case(self.scope, cases[0]["id"])
        self.assertEqual(detail["record_ids"], cases[0]["record_ids"])
        self.assertRegex(detail["conceptual_key_sha256"], r"^[a-f0-9]{64}$")
        events = self.db.rows(pg.ADMIN, """
            SELECT status || ':' || reason_code
            FROM "import".record_status_event ORDER BY row_locator
        """)
        self.assertEqual(events, ["quarantined_conflict:EX-CONFLICT-QUARANTINE",
                                  "quarantined_conflict:EX-CONFLICT-QUARANTINE",
                                  "missing_incomplete:EX-MISSING-PRE"])
        self.assertEqual(self.store.quarantine_cases(
            self.scope, batch, after=cases[0]["id"]), [])
        with self.assertRaises(PermissionError):
            self.store.read_case(self.scope, str(uuid4()))
        self.allowed = False
        with self.assertRaises(PermissionError):
            self.store.quarantine_cases(self.scope, batch)
        self.allowed = True

        # Revalidation replaces the pre-commit generation atomically.
        job = self.command(batch, "validate", 4, key="revalidate-quarantine")
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                               f"sha256(convert_to('{proof}', 'UTF8')))")
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            def reject_audit(*args):
                raise RuntimeError("synthetic audit failure")

            with self.assertRaises(RuntimeError):
                perform(db, proof, job, lambda *args: True,
                        lambda db, b, rows, dest: (findings, {"s": 1}),
                        ingest_committed, reject_audit)
            self.assertEqual(self.db.rows(pg.ADMIN,
                'SELECT id::text FROM "import".quarantine_case'), [cases[0]["id"]])
            perform(db, proof, job, lambda *args: True,
                    lambda db, b, rows, dest: (findings, {"s": 1}),
                    ingest_committed, self.audit)
        with self.assertRaises(PermissionError):
            self.store.read_case(self.scope, cases[0]["id"])
        self.assertEqual(len(self.store.quarantine_cases(self.scope, batch)), 1)

        # Commit keeps quarantined records out of measurement; missing stays
        # missing (never zero) and is the only eligible linkage.
        job = self.command(batch, "commit", 6, counts, "commit-q")
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                               f"sha256(convert_to('{proof}', 'UTF8')))")
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            perform(db, proof, job, lambda *args: True,
                    lambda db, b, rows, dest: (findings, {"s": 1}),
                    ingest_committed, self.audit)
        self.assertEqual(self.db.rows(pg.ADMIN,
            "SELECT status FROM measurement.observation"), ["missing_incomplete"])
        self.assertEqual(self.db.rows(pg.ADMIN,
            'SELECT state FROM "import".quarantine_case'), ["open"])

    HEADERS = ("raw_score", "assessment_timestamp", "trainee_pseudo_id", "occasion", "result_status",
               "instrument_code", "instrument_version", "attempt_seq")

    def score_batch(self, key="scores"):
        """Stage a mixed T-08 file whose header order differs from the template."""
        from json import dumps
        from qisha.modules.m05.import_gate import template_content_sha256
        types = {"trainee_pseudo_id": "pseudo_id", "raw_score": "decimal", "attempt_seq": "integer",
                 "assessment_timestamp": "iso8601_datetime"}
        template = dict(self.template, id=str(uuid4()), max_columns=12, max_bytes=4096, fields={
            name: {"classification": "required", "type": types.get(name, "code")}
            for name in sorted(self.HEADERS)} | {
            "item_code": {"classification": "optional", "type": "code"},
            "withheld": {"classification": "prohibited"}})
        self.db.rows(pg.ADMIN, f"""
            INSERT INTO defs.import_template_version VALUES ('{pg.TENANT_A}', '{template["id"]}',
                'T-08', '{dumps(template)}', '{template_content_sha256(template)}', 'approved')
        """)
        destination = {"scope": self.scope, "target": "t", "validation": {
            "eligible": {f"SYN-L2-90{n}": f"m{n}" for n in range(5)}, "instrument": ["t", "v1"],
            "occurrences": {"pre": "o1", "post": "o2"}, "items": [], "assessors": [],
            "bounds": [0, 10], "separator": "."}}
        batch = self.store.create(self.scope, template["id"], key, destination=destination)
        when = "2030-01-01T10:00:00Z"
        rows = [("7", when, "SYN-L2-900", "post"), ("99", when, "SYN-L2-901", "post"),
                ("", when, "SYN-L2-902", "post"), ("7", when, "SYN-L2-900", "post"),
                ("5", when, "SYN-L2-903", "post"), ("6", when, "SYN-L2-903", "post"),
                ("5", when, "SYN-L2-777", "post"), None, ("5", when[:-1], "SYN-L2-904", "pre")]
        body = "\n".join([",".join(self.HEADERS)] + [
            ",".join(row + ("submitted", "t", "v1", "1")) if row else "" for row in rows]) + "\n\n"
        return batch, self.upload(batch, body.encode())

    def validate_scores(self, job):
        import psycopg
        from qisha.modules.m05.composition import make_validate_rows
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        from qisha.modules.m15.numbers import parse_number
        proof = str(uuid4())
        self.db.rows(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                               f"sha256(convert_to('{proof}', 'UTF8')))")
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.WORKER, autocommit=True) as db:
            return perform(db, proof, job, lambda *args: True, make_validate_rows(parse_number),
                           ingest_committed, self.audit)

    def test_diagnostics_locate_every_row_and_reconcile(self):
        batch, response = self.score_batch()
        self.assertEqual(response["status"], 201)
        self.assertEqual(self.db.rows(pg.ADMIN,
            'SELECT array_to_string(header_order, \',\') FROM "import".import_batch'),
            [",".join(self.HEADERS)])
        counts = self.validate_scores(self.command(batch, "validate", 2))
        expected = [
            (2, 1, "raw_score", "EX-INVALID-RANGE", "rejected"),
            (3, 1, "raw_score", "EX-MISSING-POST", "missing_incomplete"),
            (4, None, None, "EX-DUP-IDENTICAL", "duplicate_collapsed"),
            (5, None, None, "EX-CONFLICT-QUARANTINE", "quarantined_conflict"),
            (6, None, None, "EX-CONFLICT-QUARANTINE", "quarantined_conflict"),
            (7, 3, "trainee_pseudo_id", "EX-NOT-ELIGIBLE", "rejected"),
            (8, None, None, "IMP-ROW-EMPTY", "rejected"),
            (9, 2, "assessment_timestamp", "IMP-ROW-DATE-AMBIGUOUS", "rejected"),
        ]
        fields = ("row_locator", "column_position", "permitted_header", "reason_code", "fate")
        expected = [dict(zip(fields, row), severity="error") for row in expected]
        self.assertEqual(self.store.read(self.scope, batch, "diagnostics"), expected)
        summary = self.store.read(self.scope, batch)
        self.assertEqual(summary["rows"], {"read": 10, "materialized": 9, "staged": 9})
        self.assertEqual(sum(summary["fate_counts"].values()), summary["rows"]["staged"])
        self.assertEqual(len(expected) + counts["accepted"], summary["rows"]["staged"])
        for fate, count in counts.items():
            if fate != "accepted":
                self.assertEqual(sum(row["fate"] == fate for row in expected), count, fate)
        evidence = "".join(self.db.rows(pg.ADMIN,
            'SELECT to_jsonb(d) - \'tenant_id\' - \'batch_id\' FROM "import".row_diagnostic d')
            + self.db.rows(pg.ADMIN, "SELECT to_jsonb(e) FROM audit.audit_event e"))
        for value in ("SYN-L2", "2030-01-01", '"99"'):
            self.assertNotIn(value, evidence)
        self.assertEqual(self.db.rows(pg.APP, "BEGIN;" + self.db.bind(pg.TENANT_B)
            + 'SELECT count(*) FROM "import".row_diagnostic; COMMIT;'), ["0"])

        self.validate_scores(self.command(batch, "commit", 4, counts, "commit"))
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["committed"])
        self.assertEqual(self.store.read(self.scope, batch, "diagnostics"), expected)

    def refused(self, user, sql, state):
        import psycopg
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=user, autocommit=True) as db:
            with self.assertRaises(psycopg.Error) as error, db.transaction():
                if user == pg.APP:
                    self.authority(db, self.scope, "upload")
                db.execute(sql)
            self.assertEqual(error.exception.sqlstate, state, sql)

    def test_header_order_is_permitted_and_fixed_at_staging(self):
        batch = self.create()
        stage = ('UPDATE "import".import_batch SET state=\'staged\', version=2, rows_read=0, '
                 "trailing_blanks=0, source_sha256=repeat('a',64), header_order=%s WHERE id='" + batch + "'")
        for order in ("NULL", "'{}'", "'{pseudo_id,pseudo_id}'", "'{pseudo_id,email}'",
                      "'{pseudo_id,NULL}'", "'{{pseudo_id}}'"):
            with self.subTest(order=order):
                self.refused(pg.APP, stage % order, "23514")
        self.assertEqual(self.upload(batch, b"pseudo_id\nSYN-L2-913\n")["status"], 201)
        self.refused(pg.APP, 'UPDATE "import".import_batch SET state=\'discarded\', version=3, '
                             f"header_order=NULL WHERE id='{batch}'", "42501")
        scores, _ = self.score_batch()
        self.assertEqual(self.db.rows(pg.ADMIN, f"""
            SELECT header_order[3] FROM "import".import_batch WHERE id='{scores}'
        """), ["trainee_pseudo_id"])

    def test_diagnostic_rows_cannot_misstate_a_column(self):
        batch, _ = self.score_batch()
        insert = ('INSERT INTO "import".row_diagnostic (tenant_id,batch_id,row_locator,reason_code,'
                  f"fate,column_position,permitted_header) VALUES ('{pg.TENANT_A}','{batch}',1,"
                  "'EX-INVALID-RANGE',%s)")
        for values in ("'rejected',2,'raw_score'", "'rejected',NULL,'raw_score'",
                       "'rejected',1,NULL", "'rejected',1,'SYN-L2-900'",
                       "'rejected',NULL,'item_code'", "'corrected',1,'raw_score'"):
            with self.subTest(values=values):
                self.refused(pg.ADMIN, insert % values, "23514")
        self.refused(pg.ADMIN, insert % "NULL,1,'raw_score'", "23502")
        self.refused(pg.APP, insert % "'rejected',1,'raw_score'", "42501")

    # What later migrations attach to the job table. Function bodies are indented, so they never match.
    LATER = re.compile(r"^(?:CREATE (?:(TRIGGER) (\w+)[^;]*? ON (\S+)|(POLICY) (\w+) ON (\S+))|ALTER TABLE core\.job|"
                       r"ALTER POLICY \w+ ON core\.job|GRANT [^;]*? ON core\.job)\b[^;]*;", re.MULTILINE)

    def shape(self):
        """Every trigger, policy, constraint, function and column of the schema, with who may use it."""
        return self.db.rows(pg.ADMIN, """
            WITH space AS (SELECT oid FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema')
            SELECT jsonb_build_array('trigger', tgname, pg_get_triggerdef(t.oid)) FROM pg_trigger t
                JOIN pg_class c ON c.oid = tgrelid WHERE NOT tgisinternal AND relnamespace IN (SELECT oid FROM space)
            UNION ALL SELECT jsonb_build_array('policy', p) FROM pg_policies p
            UNION ALL SELECT jsonb_build_array('constraint', conrelid::regclass, conname, pg_get_constraintdef(oid))
                FROM pg_constraint WHERE connamespace IN (SELECT oid FROM space)
            UNION ALL SELECT jsonb_build_array('function', oid::regprocedure,
                md5(replace(pg_get_functiondef(oid), chr(13), '')),
                (SELECT array_agg(a::text ORDER BY a::text) FROM unnest(proacl) a))
                FROM pg_proc WHERE pronamespace IN (SELECT oid FROM space) AND prokind = 'f'
            UNION ALL SELECT jsonb_build_array('column', attrelid::regclass, attname, format_type(atttypid, atttypmod),
                attnotnull, (SELECT array_agg(a::text ORDER BY a::text) FROM unnest(attacl) a))
                FROM pg_attribute JOIN pg_class c ON c.oid = attrelid
                WHERE attnum > 0 AND NOT attisdropped AND relnamespace IN (SELECT oid FROM space)
            ORDER BY 1""")

    def assert_shape(self, expected):
        changed = sorted(set(self.shape()) ^ set(expected))
        if changed:
            raise AssertionError("The upgrade changed the schema:\n" + "\n".join(changed)[:4000])

    def reapply(self, name, undo):
        """Return the populated schema to its previous shape, then upgrade it."""
        import psycopg
        from pathlib import Path
        folder = Path(__file__).parents[1] / "infra/local"
        migration = folder / name
        later = [found for table, source in (("recompute_request", "062_m06_observation_lineage.sql"),
                                             ("run_request", "067_m06_run_request.sql"))
                 if self.db.rows(pg.ADMIN, f"SELECT to_regclass('measure.{table}')") != [""]
                 for found in self.LATER.finditer((folder / source).read_text(encoding="utf-8"))
                 if re.search(r"core\.job\b|job_closed_here", found[0])]
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.ADMIN, autocommit=True) as db, db.transaction():
            for found in later:
                kind, label, table = [part for part in found.groups() if part] or (None,) * 3
                if kind:
                    db.execute(f"DROP {kind} {label} ON {table}")
            db.execute(undo)
            db.execute(migration.read_text(encoding="utf-8"))
            for found in later:
                db.execute(found[0])
            self.assertEqual(db.execute("SELECT current_user::text").fetchone()[0], pg.ADMIN)

    def upgrade_diagnostics(self):
        self.reapply("049_m05_import_diagnostics.sql", """
            DROP TRIGGER batch_header_order ON "import".import_batch;
            DROP TRIGGER diagnostic_column ON "import".row_diagnostic;
            DROP FUNCTION "import".guard_header_order(), "import".guard_diagnostic_column();
            ALTER TABLE "import".import_batch DROP COLUMN header_order;
            ALTER TABLE "import".row_diagnostic DROP COLUMN fate, DROP COLUMN column_position,
                DROP COLUMN permitted_header;
        """)

    def test_migration_upgrades_populated_diagnostics(self):
        batch, counts = self.validated()
        shape = self.shape()
        self.upgrade_diagnostics()
        self.assert_shape(shape)
        # The order of a file staged before the upgrade is unknown, never guessed.
        self.assertEqual(self.store.read(self.scope, batch, "diagnostics"), [dict(
            row_locator=2, column_position=None, permitted_header=None,
            reason_code="EX-DUP-IDENTICAL", fate="duplicate_collapsed", severity="error")])
        self.work(self.command(batch, "commit", 4, counts, "commit"))
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["committed"])

    def test_unavailable_diagnostics_are_denied_and_audited(self):
        with self.assertRaises(PermissionError):
            self.store.read(self.scope, str(uuid4()), "diagnostics")
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM audit.audit_event "
                                     "WHERE event_type='import.denied' AND outcome='denied'"), ["1"])

    def test_batch_staged_before_upgrade_validates_without_positions(self):
        batch, _ = self.score_batch()
        self.upgrade_diagnostics()
        counts = self.validate_scores(self.command(batch, "validate", 2))
        rows = self.store.read(self.scope, batch, "diagnostics")
        self.assertEqual({row["column_position"] for row in rows}, {None})
        self.assertEqual([(row["row_locator"], row["permitted_header"]) for row in rows], [
            (2, "raw_score"), (3, "raw_score"), (4, None), (5, None), (6, None),
            (7, "trainee_pseudo_id"), (8, None), (9, "assessment_timestamp")])
        self.validate_scores(self.command(batch, "commit", 4, counts, "commit"))
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["committed"])

    def officer(self, tenant=pg.TENANT_A, cohort=pg.COHORT):
        """A second, fully authorized officer with an independent session."""
        from qisha.modules.m05.storage import Store
        user, approver, role, proof = (str(uuid4()) for _ in range(4))
        program = self.scope["program_id"]
        self.db.rows(pg.ADMIN, f"""
            INSERT INTO core.cohort (tenant_id,id,program_id,cohort_code,period) VALUES
                ('{tenant}','{cohort}','{program}','L2-Other','[2030-01-01,2030-02-01)')
                ON CONFLICT DO NOTHING;
            INSERT INTO core.user_account VALUES ('{tenant}','{user}',1,true),('{tenant}','{approver}',1,true);
            INSERT INTO gov.role_assignment
              (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
              VALUES ('{tenant}','{role}','{user}','MEOfficer','{program}','{cohort}',
                      tstzrange(now()-interval '1 day',NULL),'{user}','{approver}','{uuid4()}');
            INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
              VALUES ('{tenant}','{uuid4()}','{user}','{program}','{cohort}','me',
                      tstzrange(now()-interval '1 day',NULL));
            INSERT INTO core.session
              (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,auth_epoch,
               idle_expires_at,absolute_expires_at,step_up_expires_at)
              VALUES ('{tenant}','{uuid4()}','{user}','{role}',sha256(convert_to('{proof}','UTF8')),
                      sha256(convert_to('synthetic-csrf','UTF8')),1,now()+interval '1 hour',
                      now()+interval '2 hours',now()+interval '1 hour');
        """)

        def authority(db, scope, action):
            db.execute("SELECT app.bind_session(%s)", ("l2-session-" + tenant[-1],))
            db.execute("SELECT set_config('qisha.import_session_proof', %s, true)", (proof,))
            return tenant, user
        return Store(self.connect, authority, self.audit, lambda *args: True), user

    def test_diagnostics_are_closed_to_other_creators_cohorts_and_tenants(self):
        batch, _ = self.score_batch()
        self.validate_scores(self.command(batch, "validate", 2))
        self.assertEqual(len(self.store.read(self.scope, batch, "diagnostics")), 8)
        other = str(uuid4())
        for name, tenant, cohort in (("creator", pg.TENANT_A, pg.COHORT), ("cohort", pg.TENANT_A, other),
                                     ("tenant", pg.TENANT_B, pg.COHORT)):
            with self.subTest(name):
                store, user = self.officer(tenant, cohort)
                scope = dict(self.scope, cohort_id=cohort)
                self.assertEqual(store.read(scope), [])
                with self.assertRaises(PermissionError):
                    store.read(scope, batch, "diagnostics")
                self.assertEqual(self.db.rows(pg.ADMIN, f"""
                    SELECT tenant_id::text || outcome FROM audit.audit_event
                    WHERE event_type='import.denied' AND actor_id='{user}'
                """), [tenant + "denied"])

    def test_revocation_during_a_read_is_denied_and_audited(self):
        batch, _ = self.validated()
        for number, view in enumerate(("diagnostics", "records", "summary"), 1):
            with self.subTest(view):
                seen = []

                def current(db, scope, action, actor):
                    seen.append(action)
                    return seen.count(("read", view, batch)) < 2
                self.store.current = current
                with self.assertRaises(PermissionError):
                    self.store.read(self.scope, batch, view)
                self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM audit.audit_event "
                                             "WHERE event_type='import.denied'"), [str(number)])

    def test_failed_denial_audit_is_signalled_without_values(self):
        from unittest.mock import patch
        with patch("qisha.modules.m12.ports.append_import_denial",
                   side_effect=RuntimeError("SYN-L2-SECRET")):
            with self.assertLogs("qisha.modules.m05.storage", "ERROR") as logs:
                with self.assertRaises(PermissionError):
                    self.store.read(self.scope, str(uuid4()), "diagnostics")
        self.assertEqual([record.getMessage() for record in logs.records],
                         ["import.denial_audit_failed RuntimeError"])
        self.assertIsNone(logs.records[0].exc_info)

    def lease(self, job):
        """Claim one named job; return the proof and any server warning."""
        proof = str(uuid4())
        result = self.db.query(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}', '{job}', "
                                         f"sha256(convert_to('{proof}', 'UTF8')))")
        self.assertEqual(result.returncode, 0, result.stderr)
        return proof, result.stderr

    def crash(self, job):
        self.db.rows(pg.ADMIN, "UPDATE core.job SET lease_expires_at=clock_timestamp()-interval '1 second' "
                               f"WHERE id='{job}' AND state='leased'")

    def job(self, job):
        return self.db.rows(pg.ADMIN, f"SELECT state,attempts,max_attempts,last_error_code FROM core.job "
                                      f"WHERE id='{job}'")[0]

    def reap(self):
        """Handle one expired lease as the dispatcher login; return its outcome and warnings."""
        result = self.db.query("qisha_dispatcher", "SELECT r.outcome FROM app.expired_jobs() e, LATERAL app.reap_expired_job(e.tenant_id,e.job_id) r")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip(), result.stderr

    def exhaust(self, job):
        for attempts in range(3):
            proof, warning = self.lease(job)
            self.assertEqual((self.job(job), warning), (f"leased|{attempts}|3|", ""))
            self.crash(job)
            outcome, warning = self.reap()
            self.assertEqual(outcome, "ready" if attempts < 2 else "dead")
        self.assertEqual(self.job(job), "dead|3|3|lease_expired")
        self.assertIn("qisha.job.dead", warning)
        self.assertNotIn("SYN-L2", warning)
        self.db.rejected(pg.WORKER, f"SELECT app.bind_worker_lease('{proof}')", "42501")
        self.db.rejected(pg.ADMIN, f"SELECT f05_03_private.claim_job('{pg.TENANT_A}','{job}',"
                                   "sha256('x'::bytea))", "42501")

    def verify_chain(self):
        import psycopg
        from qisha.modules.m12.import_chain import import_chain_hash
        with psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                             user=pg.ADMIN) as db:
            previous = "0" * 64
            for *fields, prior, digest in db.execute("""
                SELECT tenant_id::text,id,event_type,actor_id,resource_id,outcome,reason_code,versions,
                       justification_ref::text,prev_hash,event_hash FROM audit.audit_event
                WHERE event_hash IS NOT NULL ORDER BY chain_seq"""):
                self.assertEqual((prior, digest), (previous, import_chain_hash(previous, *fields)))
                previous = digest

    def failures(self):
        return self.db.rows(pg.ADMIN, "SELECT event_type,reason_code,actor_id,versions FROM audit.audit_event "
                                      "WHERE outcome='failed'")

    def test_crashed_validation_stops_at_the_attempt_bound(self):
        batch, counts = self.validated()
        job = self.command(batch, "validate", 4, key="again")
        self.exhaust(job)
        self.assertEqual(self.failures(), ["import.validation_failed|validation_unavailable|"
                                           + self.actor + "|{6}"])
        summary = self.store.read(self.scope, batch)
        self.assertEqual((summary["state"], summary["version"], summary["job"]["state"]),
                         ("staged", 6, "dead"))
        # Results of the superseded validation are not shown as current.
        self.assertNotIn("fate_counts", summary)
        self.assertEqual(self.store.read(self.scope, batch, "diagnostics"), [])
        self.assertEqual(self.work(self.command(batch, "validate", 6, key="recover")), counts)
        self.verify_chain()

    def test_crashed_commit_stops_at_the_attempt_bound(self):
        batch, counts = self.validated()
        self.exhaust(self.command(batch, "commit", 4, counts, "commit"))
        self.assertEqual(self.failures(), ["import.commit_failed|lease_expired|" + self.actor + "|{6}"])
        summary = self.store.read(self.scope, batch)
        self.assertEqual((summary["state"], summary["fate_counts"]), ("commit_failed", counts))
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM measurement.observation"), ["0"])
        self.verify_chain()

    def test_lost_authority_cannot_retry_forever(self):
        batch, counts = self.validated()
        job = self.command(batch, "commit", 4, counts, "commit")
        self.allowed = False
        for _ in range(3):
            with self.assertRaises(PermissionError):
                self.work(job)
            self.crash(job)
            self.reap()
        self.assertEqual(self.job(job), "dead|3|3|lease_expired")
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["commit_failed"])
        self.assertEqual(self.effects, [])

    def test_cancellation_wins_over_the_attempt_bound(self):
        batch = self.create()
        self.upload(batch, b"pseudo_id\nSYN-L2-913\n")
        job = self.command(batch, "validate", 2)
        for _ in range(3):
            self.lease(job)
            self.crash(job)
        with self.connect() as db, db.transaction():
            self.authority(db, self.scope, "cancel")
            db.execute('SELECT 1 FROM "import".import_batch WHERE id=%s FOR UPDATE', (batch,))
            self.db.rejected("qisha_dispatcher", "SELECT r.outcome FROM app.expired_jobs() e, LATERAL app.reap_expired_job(e.tenant_id,e.job_id) r", "55P03")
        self.assertEqual(self.job(job), "leased|2|3|")
        self.command(batch, "cancel", 3, key="cancel")
        self.assertEqual(self.job(job), "cancelled|2|3|")
        self.assertEqual(self.failures(), [])

    def test_attempt_bound_upgrades_populated_jobs(self):
        batch, counts = self.validated()
        job = self.command(batch, "commit", 4, counts, "commit")
        self.lease(job)
        shape = self.shape()
        self.reapply("054_m05_job_attempt_bound.sql", """
            DROP TRIGGER job_closed ON core.job;
            DROP TRIGGER job_outcome ON "import".import_batch;
            DROP FUNCTION "import".close_failed_job(), "import".record_job_outcome(),
                f05_03_private.expire_lease(uuid,uuid), f05_03_private.execution_limit(),
                f05_03_private.lease_duration();
            DROP POLICY closed_job_batch_read ON "import".import_batch;
            DROP POLICY closed_job_batch_update ON "import".import_batch;
            DROP POLICY closed_job_audit_head ON audit.audit_event;
            DROP POLICY closed_job_audit ON audit.audit_event;
            DROP FUNCTION f05_03_private.job_closed_here(uuid,uuid);
            DROP INDEX core.job_ready_idx, core.job_lease_idx;
            ALTER TABLE core.job DROP COLUMN attempts, DROP COLUMN max_attempts, DROP COLUMN last_error_code,
                DROP COLUMN run_after, DROP COLUMN heartbeat_at, DROP COLUMN leased_at,
                DROP CONSTRAINT job_state_check, DROP CONSTRAINT job_check;
            ALTER TABLE core.job ADD CONSTRAINT job_state_check
                CHECK (state IN ('ready','leased','succeeded','cancelled')),
                ADD CONSTRAINT job_check CHECK (
                (state IN ('ready','cancelled') AND lease_owner IS NULL AND lease_digest IS NULL
                    AND lease_expires_at IS NULL AND completed_xid IS NULL)
                OR (state IN ('leased','succeeded') AND lease_epoch > 0 AND lease_owner IS NOT NULL
                    AND lease_digest IS NOT NULL AND lease_expires_at IS NOT NULL
                    AND ((state='succeeded') = (completed_xid IS NOT NULL))));
        """)
        self.assert_shape(shape)
        self.assertEqual(self.job(job), "leased|0|3|")
        self.crash(job)
        self.work(job)
        self.assertEqual(self.job(job), "succeeded|1|3|")
        self.assertEqual(self.db.rows(pg.ADMIN, 'SELECT state FROM "import".import_batch'), ["committed"])
        for change in ("attempts=4", "state='dead'"):
            self.db.rejected(pg.ADMIN, f"UPDATE core.job SET {change} WHERE id='{job}'", "23514")
