"""W04-05 section 10: import jobs run through the dispatcher and worker logins."""
import os
import signal
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from json import loads
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread, Timer
from time import monotonic, sleep
from unittest import mock
from uuid import uuid4

import test_s1_bl_025_postgres as imports

pg = imports.pg
DISPATCHER = "qisha_dispatcher"
FILE = b"pseudo_id\nSYN-L2-913\nSYN-L2-913\n"


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1", "requires -Imports")
class DispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        imports.StorageTests.setUpClass()

    def setUp(self):
        self.f = imports.StorageTests()
        self.f.setUp()
        self.db = self.f.db
        self.current = True
        self.runs = []

    def open(self, user):
        import psycopg
        return psycopg.connect(host="127.0.0.1", port=self.db.port, dbname=pg.DATABASE,
                               user=user, autocommit=True)

    def call(self, sql, *values, user=DISPATCHER):
        with self.open(user) as db:
            return db.execute(sql, values).fetchall()

    def denied(self, user, sql, *values, state="42501"):
        import psycopg
        with self.assertRaises(psycopg.Error) as error:
            self.call(sql, *values, user=user)
        self.assertEqual(error.exception.sqlstate, state, sql)

    def claim(self):
        """Return (job, proof) for the next due job, or None."""
        proof = str(uuid4())
        rows = self.call("SELECT job_id::text FROM app.claim_next_job(%s)", sha256(proof.encode()).digest())
        return (rows[0][0], proof) if rows else None

    def reap(self):
        return self.call("SELECT e.job_id::text,r.outcome FROM app.expired_jobs() e, "
                         "LATERAL app.reap_expired_job(e.tenant_id,e.job_id) r")

    def due(self, job):
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET run_after=clock_timestamp() WHERE id='{job}'")

    def requested(self, key="one", body=FILE):
        batch = self.f.create(key)
        self.f.upload(batch, body)
        return batch, self.f.command(batch, "validate", 2, key="validate-" + key)

    def state(self, batch):
        return self.db.rows(pg.ADMIN, f"SELECT state FROM \"import\".import_batch WHERE id='{batch}'")[0]

    def short_lease(self, interval="1500 milliseconds", limit=None):
        def define(name, value):
            self.db.rows(pg.ADMIN, f"CREATE OR REPLACE FUNCTION f05_03_private.{name}() RETURNS interval "
                                   f"LANGUAGE sql STABLE SET search_path = pg_catalog AS $$ SELECT {value} $$;")
        self.addCleanup(define, "lease_duration", "interval '12 seconds'")
        define("lease_duration", f"interval '{interval}'")
        if limit:
            self.addCleanup(define, "execution_limit", "f05_03_private.lease_duration() * 50")
            define("execution_limit", f"interval '{limit}'")

    def validate(self, db, batch, rows):
        from qisha.modules.m05.lifecycle import Finding
        return [Finding(row["pseudo_id"], "1") for row in rows], {"synthetic": "snapshot"}

    def perform(self, db, proof, job):
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        self.runs.append(job)
        return perform(db, proof, job, lambda *args: self.current, self.validate, ingest_committed, self.f.audit)

    def process(self, until, perform=None, timeout=30):
        """Run the worker process function until the condition holds, then stop it."""
        from qisha.modules.m00.ports import run_job_worker
        stop, failures = Event(), []

        def run():
            try:
                run_job_worker(open_dispatcher=lambda: self.open(DISPATCHER), open_worker=lambda: self.open(pg.WORKER),
                               perform=perform or self.perform, stop=stop, idle_seconds=0.1)
            except BaseException as error:
                failures.append(error)
        thread = Thread(target=run, daemon=True)
        thread.start()
        deadline = monotonic() + timeout
        try:
            while not until():
                self.assertEqual(failures, [])
                self.assertLess(monotonic(), deadline, "worker process did not reach the expected state")
                sleep(0.1)
        finally:
            stop.set()
            thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])

    def test_worker_process_validates_and_commits_accepted_uploads(self):
        batch, _ = self.requested()
        self.process(lambda: self.state(batch) == "validated")
        counts = self.f.store.read(self.f.scope, batch)["fate_counts"]
        self.assertEqual(counts["duplicate_collapsed"], 1)
        job = self.f.command(batch, "commit", 4, counts, "commit")
        self.process(lambda: self.state(batch) == "committed")
        self.assertEqual(self.f.job(job), "succeeded|0|3|")
        self.assertEqual(len(self.runs), 2)
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM measurement.observation"), ["1"])
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM pg_stat_activity WHERE usename IN "
                                      f"('{DISPATCHER}','{pg.WORKER}')"), ["0"])
        self.f.verify_chain()

    def test_signal_finishes_the_leased_job_and_claims_no_more(self):
        from qisha.modules.m00.ports import run_job_worker
        first, _ = self.requested()
        second, _ = self.requested("two", b"pseudo_id\nSYN-L2-914\n")
        before = signal.getsignal(signal.SIGTERM)

        def perform(db, proof, job):
            Timer(0.2, signal.raise_signal, (signal.SIGTERM,)).start()
            sleep(0.6)
            return self.perform(db, proof, job)
        run_job_worker(open_dispatcher=lambda: self.open(DISPATCHER), open_worker=lambda: self.open(pg.WORKER),
                       perform=perform)
        self.assertEqual((self.state(first), self.state(second)), ("validated", "validating"))
        self.assertIs(signal.getsignal(signal.SIGTERM), before)

    def test_process_refuses_shared_and_superuser_logins(self):
        from qisha.modules.m00.ports import run_job_worker
        batch, job = self.requested()
        for dispatcher, worker in ((pg.ADMIN, pg.WORKER), (pg.WORKER, pg.WORKER), (pg.APP, pg.WORKER),
                                   (DISPATCHER, pg.ADMIN), (DISPATCHER, pg.APP), (DISPATCHER, DISPATCHER)):
            with self.subTest(dispatcher=dispatcher, worker=worker), self.assertRaises(RuntimeError):
                run_job_worker(open_dispatcher=lambda: self.open(dispatcher), open_worker=lambda: self.open(worker),
                               perform=self.perform, stop=Event())
        self.assertEqual((self.runs, self.f.job(job)), ([], "ready|0|3|"))

    def test_dispatcher_login_can_only_claim_and_reap(self):
        self.requested()
        self.assertEqual(self.db.rows(pg.ADMIN, f"""
            SELECT rolsuper OR rolbypassrls OR rolinherit OR rolcreaterole OR rolcreatedb OR rolreplication,
                   (SELECT count(*) FROM pg_auth_members m WHERE r.oid IN (m.member,m.roleid)),
                   (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE c.relkind IN ('r','v','p') AND n.nspname NOT IN ('pg_catalog','information_schema')
                      AND has_table_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')),
                   (SELECT string_agg(p.proname,',' ORDER BY p.proname) FROM pg_proc p
                    JOIN pg_namespace n ON n.oid=p.pronamespace
                    WHERE n.nspname NOT IN ('pg_catalog','information_schema','public')
                      AND has_schema_privilege(r.oid,n.oid,'USAGE') AND has_function_privilege(r.oid,p.oid,'EXECUTE'))
            FROM pg_roles r WHERE rolname='{DISPATCHER}'
        """), ["f|0|0|claim_next_job,expired_jobs,reap_expired_job"])
        for user in (pg.APP, pg.WORKER):
            self.denied(user, "SELECT * FROM app.claim_next_job(%s)", b"0" * 32)
            self.denied(user, "SELECT * FROM app.expired_jobs()")
            self.denied(user, "SELECT * FROM app.reap_expired_job(%s,%s)", pg.TENANT_A, str(uuid4()))
        for function in ("app.heartbeat_job('x')", "app.report_job_failure('x','non_retryable')"):
            for user in (pg.APP, DISPATCHER):
                self.denied(user, "SELECT " + function)

    def test_one_worker_wins_each_ready_job(self):
        _, job = self.requested()
        with ThreadPoolExecutor(4) as pool:
            claims = [claim for claim in pool.map(lambda _: self.claim(), range(4)) if claim]
        self.assertEqual([claim[0] for claim in claims], [job])
        # An expired lease is not claimed again until the reaper has counted it.
        self.f.crash(job)
        self.assertIsNone(self.claim())
        self.assertEqual(self.f.job(job), "leased|0|3|")

    def test_reaper_backs_off_exponentially_and_reports_the_dead_job(self):
        batch, job = self.requested()
        delays, proofs = [], []
        for attempt in range(1, 4):
            proofs.append(self.claim()[1])
            self.assertEqual(self.reap(), [])
            self.f.crash(job)
            if attempt < 3:
                self.assertEqual(self.reap(), [(job, "ready")])
                self.assertEqual(self.f.job(job), f"ready|{attempt}|3|lease_expired")
                self.assertIsNone(self.claim())
                delays.append(float(self.db.rows(pg.ADMIN, "SELECT extract(epoch FROM run_after-clock_timestamp()) "
                                                 f"FROM core.job WHERE id='{job}'")[0]))
                self.due(job)
        self.assertEqual([round(delay / 12) for delay in delays], [1, 2])
        self.assertEqual(self.reap(), [(job, "dead")])
        self.assertEqual(self.f.job(job), "dead|3|3|lease_expired")
        self.assertEqual((self.reap(), self.claim(), self.state(batch)), ([], None, "staged"))
        for proof in proofs:
            self.denied(pg.WORKER, "SELECT app.bind_worker_lease(%s)", proof)
        self.assertEqual(self.f.failures(), ["import.validation_failed|validation_unavailable|"
                                             + self.f.actor + "|{4}"])
        self.f.verify_chain()

    def test_named_claim_reports_its_outcome(self):
        _, job = self.requested()
        claim = f"SELECT f05_03_private.claim_job('{pg.TENANT_A}','{job}',sha256('x'::bytea))"
        for _ in range(3):
            self.assertEqual(self.db.rows(pg.ADMIN, claim), ["leased"])
            self.f.crash(job)
        # Only the dispatcher login may close the batch of an exhausted job.
        self.db.rejected(pg.ADMIN, claim, "42501")
        self.assertEqual(self.f.job(job), "leased|2|3|")

    def test_heartbeat_extends_the_current_lease_only(self):
        _, job = self.requested()
        beat = "SELECT app.heartbeat_job(%s)"

        def remaining():
            return float(self.db.rows(pg.ADMIN, "SELECT extract(epoch FROM lease_expires_at-clock_timestamp()) "
                                                f"FROM core.job WHERE id='{job}'")[0])
        _, stale = self.claim()
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET lease_expires_at=clock_timestamp()+interval '3 seconds' "
                               f"WHERE id='{job}'")
        self.assertEqual(self.call(beat, stale, user=pg.WORKER), [(True,)])
        self.assertGreater(remaining(), 9)
        self.assertEqual(self.db.rows(pg.ADMIN, f"SELECT heartbeat_at IS NOT NULL FROM core.job WHERE id='{job}'"), ["t"])
        self.f.crash(job)
        self.assertEqual(self.call(beat, stale, user=pg.WORKER), [(False,)])
        self.assertLess(remaining(), 0)
        self.reap()
        self.due(job)
        _, proof = self.claim()
        lease = remaining()
        self.assertEqual(self.call(beat, stale, user=pg.WORKER), [(False,)])
        self.assertLessEqual(remaining(), lease)
        self.assertEqual(self.call("SELECT app.report_job_failure(%s,'non_retryable')", stale, user=pg.WORKER),
                         [(False,)])
        with self.open(pg.WORKER) as db:
            self.perform(db, proof, job)
        self.assertEqual(self.call(beat, proof, user=pg.WORKER), [(False,)])

    def test_heartbeat_keeps_a_long_validation_leased(self):
        self.short_lease()
        batch, job = self.requested()

        def perform(db, proof, target):
            sleep(4)
            return self.perform(db, proof, target)
        self.process(lambda: self.state(batch) == "validated", perform)
        self.assertEqual((self.runs, self.f.job(job)), ([job], "succeeded|0|3|"))

    def test_transient_failure_is_retried_after_backoff(self):
        import psycopg
        self.short_lease()
        batch, job = self.requested()

        def perform(db, proof, target):
            if not self.runs:
                self.runs.append(target)
                raise psycopg.OperationalError("SYN-L2-913 connection lost")
            return self.perform(db, proof, target)
        with self.assertLogs("qisha.modules.m00.dispatch", "WARNING") as logs:
            self.process(lambda: self.state(batch) == "validated", perform)
        self.assertEqual((len(self.runs), self.f.job(job)), (2, "succeeded|1|3|"))
        self.assertNotIn("SYN-L2", str(logs.output))

    def test_a_hung_job_is_stopped_and_the_next_job_runs(self):
        released = Event()
        self.addCleanup(released.set)

        def query(db):
            db.execute("SELECT pg_sleep(600)")

        def locked(db):
            with db.transaction():
                db.execute("SELECT 1")
                while True:
                    sleep(0.01)

        def deaf(db):
            released.wait()
        for number, (hang, outcome) in enumerate(((query, "stopped"), (locked, "stopped"), (deaf, "abandoned"))):
            with self.subTest(hang.__name__):
                self.short_lease("900 milliseconds", "2 seconds")
                _, stuck = self.requested(f"stuck-{number}", b"pseudo_id\nSYN-L2-96%d\n" % number)
                batch, job = self.requested(f"next-{number}", b"pseudo_id\nSYN-L2-97%d\n" % number)

                def perform(db, proof, target):
                    return hang(db) if target == stuck else self.perform(db, proof, target)
                with self.assertLogs("qisha.modules.m00.dispatch", "WARNING") as logs:
                    self.process(lambda: self.state(batch) == "validated", perform)
                self.assertEqual(self.f.job(job), "succeeded|0|3|")
                self.assertIn(f"qisha.job.{outcome} job={stuck}", str(logs.output))
                # Nothing of a hung job is left in the database: no session, no lock, no transaction.
                self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM pg_stat_activity WHERE usename="
                                                        f"'{pg.WORKER}'"), ["0"])
                self.db.rows(pg.ADMIN, f"UPDATE core.job SET run_after='infinity' WHERE id='{stuck}' AND state='ready'")
                self.assertRegex(self.f.job(stuck), r"^(ready|leased)\|[12]\|3\|")
                self.f.crash(stuck)

    def test_a_job_that_cannot_be_closed_is_escalated(self):
        _, job = self.requested()
        self.claim()
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET attempts=2 WHERE id='{job}'")
        self.f.crash(job)
        self.db.rows(pg.ADMIN, f"""
            CREATE FUNCTION f05_03_test.refuse() RETURNS trigger LANGUAGE plpgsql AS
                $$ BEGIN RAISE EXCEPTION 'SYN-L2-913 refused'; END $$;
            CREATE TRIGGER aa_refuse AFTER UPDATE ON core.job FOR EACH ROW
                WHEN (NEW.id='{job}') EXECUTE FUNCTION f05_03_test.refuse()""")
        self.addCleanup(self.db.rows, pg.ADMIN, "DROP FUNCTION f05_03_test.refuse() CASCADE")
        with mock.patch("qisha.modules.m00.dispatch._ESCALATE_SECONDS", 1), \
                self.assertLogs("qisha.modules.m00.dispatch", "WARNING") as logs:
            self.process(lambda: any(record.levelname == "ERROR" for record in logs.records))
        self.assertEqual(logs.records[0].levelname, "WARNING")
        errors = [record.getMessage() for record in logs.records if record.levelname == "ERROR"]
        self.assertEqual(errors, [f"qisha.job.close_failing job={job} error=RaiseException"])
        self.assertNotIn("SYN-L2", str(logs.output))

    def test_a_process_claims_only_the_types_it_performs(self):
        _, job = self.requested()
        claim = "SELECT job_id::text FROM app.claim_next_job(%s,%s::text[])"
        for types in ([], ["import.commit"], ["calc.run", "calc.recompute_stale"]):
            self.assertEqual(self.call(claim, b"0" * 32, types), [])
        self.assertEqual(self.f.job(job), "ready|0|3|")
        self.assertEqual(self.call(claim, b"0" * 32, ["import.commit", "import.validate"]), [(job,)])

    def test_an_expired_job_is_reaped_in_its_own_tenant_only(self):
        _, job = self.requested()
        self.claim()
        self.f.crash(job)
        self.assertEqual(self.call("SELECT tenant_id::text,job_id::text FROM app.expired_jobs()"), [(pg.TENANT_A, job)])
        reap = "SELECT outcome FROM app.reap_expired_job(%s,%s)"
        self.assertEqual(self.call(reap, pg.TENANT_B, job), [])
        self.assertEqual(self.f.job(job), "leased|0|3|")
        self.assertEqual(self.call(reap, pg.TENANT_A, job), [("ready",)])

    def test_a_defect_of_the_batch_fails_the_job_at_once(self):
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed

        def refuse(*_):
            raise PermissionError
        cases = {
            "a lost row": dict(validate=lambda db, batch, rows: (self.validate(db, batch, rows)[0][1:], {"s": 1})),
            "no snapshot": dict(validate=lambda db, batch, rows: (self.validate(db, batch, rows)[0], {})),
            "an unverifiable destination": dict(verify_destination=refuse),
        }
        for number, (name, options) in enumerate(cases.items()):
            with self.subTest(name):
                scope = {**self.f.scope, "tenant_id": pg.TENANT_A}
                batch = self.f.store.create(self.f.scope, self.f.template["id"], f"defect-{number}",
                                            destination={"scope": scope, "validation": dict.fromkeys(
                                                ("eligible", "instrument", "occurrences", "items", "assessors",
                                                 "bounds"))})
                self.f.upload(batch, b"pseudo_id\nSYN-L2-98%d\n" % number)
                job = self.f.command(batch, "validate", 2, key=f"defect-{number}")

                def run(db, proof, target):
                    return perform(db, proof, target, lambda *args: True, options.get("validate", self.validate),
                                   ingest_committed, self.f.audit,
                                   verify_destination=options.get("verify_destination"))
                with self.assertLogs("qisha.modules.m00.dispatch", "ERROR"):
                    self.process(lambda: self.state(batch) == "staged", run)
                self.assertEqual(self.f.job(job), "failed|1|3|non_retryable")
        self.assertEqual({row.split("|")[1] for row in self.f.failures()}, {"validation_unavailable"})
        self.f.verify_chain()

    def command(self, arguments, until, settings, timeout=30):
        """Start a worker command, wait for the condition, ask it to stop; return its status and log."""
        windows = os.name == "nt"
        environment = {**os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path), **settings}
        process = subprocess.Popen([sys.executable, "-B", *arguments], env=environment, stderr=subprocess.PIPE,
                                   text=True, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0)
        try:
            deadline = monotonic() + timeout
            while process.poll() is None and not until() and monotonic() < deadline:
                sleep(0.1)
            if process.poll() is None:
                process.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGTERM)
            _, log = process.communicate(timeout=timeout)
        finally:
            process.kill()
        return process.returncode, log

    def test_the_worker_command_runs_until_it_is_asked_to_stop(self):
        command = ["-m", "qisha.composition"]
        dsn = f"host=127.0.0.1 port={self.db.port} dbname={pg.DATABASE} user="
        settings = {"QISHA_DISPATCHER_DSN": dsn + DISPATCHER, "QISHA_WORKER_DSN": dsn + pg.WORKER}
        for missing in settings:
            status, log = self.command(command, lambda: False, {**settings, missing: ""})
            self.assertEqual((status, log.strip()), (2, "missing settings: " + missing))
            broken = "host=127.0.0.1 user=x password=SYN-SECRET-7 dbname"
            status, log = self.command(command, lambda: False, {**settings, missing: broken})
            self.assertEqual((status, log.strip()), (2, "unreadable settings: " + missing))
        batch, job = self.requested()

        def connected():
            return self.db.rows(pg.ADMIN, "SELECT count(*) FROM pg_stat_activity WHERE query LIKE '%claim_next_job%' "
                                          f"AND usename='{DISPATCHER}'") == ["1"]
        # Without an import binding the command leaves the import to a process that has one.
        status, log = self.command(command, connected, settings)
        self.assertEqual((status, self.f.job(job)), (0, "ready|0|3|"), log)
        self.assertIn("qisha.worker.started imports=left", log)
        with TemporaryDirectory() as directory:
            deployment = Path(directory) / "deployment.py"
            deployment.write_text("""
import os
import sys

from qisha.composition import worker_main
from qisha.modules.m05.lifecycle import Finding
from qisha.modules.m05.worker import perform
from qisha.modules.m06.ports import ingest_committed
from qisha.modules.m12.ports import append_import_event


def bind_imports():
    def validate(db, batch, rows):
        return [Finding(row["pseudo_id"], "1") for row in rows], {"synthetic": "snapshot"}

    def run_worker(db, proof, job, current):
        return perform(db, proof, job, current, validate, ingest_committed, append_import_event)
    return run_worker, lambda *args: True


sys.exit(worker_main(os.environ, bind_imports=bind_imports))
""", encoding="utf-8")
            status, log = self.command([str(deployment)], lambda: self.state(batch) == "validated", settings)
        self.assertEqual((status, self.f.job(job)), (0, "succeeded|0|3|"), log)
        self.assertNotIn("SYN-L2", log)

    def test_deterministic_error_fails_without_retry(self):
        batch, job = self.requested()

        def perform(db, proof, target):
            self.runs.append(target)
            raise TypeError("SYN-L2-913 has an unexpected type")
        with self.assertLogs("qisha.modules.m00.dispatch", "ERROR") as logs:
            self.process(lambda: self.state(batch) == "staged", perform)
        self.assertEqual((self.runs, self.f.job(job)), ([job], "failed|1|3|non_retryable"))
        self.assertNotIn("SYN-L2", str(logs.output))
        self.assertEqual(self.f.failures(), ["import.validation_failed|validation_unavailable|"
                                             + self.f.actor + "|{4}"])
        self.assertTrue(self.f.command(batch, "validate", 4, key="again"))
        self.f.verify_chain()

    def test_lost_authority_cancels_before_execution(self):
        batch, _ = self.requested()
        self.process(lambda: self.state(batch) == "validated")
        counts = self.f.store.read(self.f.scope, batch)["fate_counts"]
        job = self.f.command(batch, "commit", 4, counts, "commit")
        self.current = False
        self.process(lambda: self.state(batch) == "commit_failed")
        self.assertEqual(self.f.job(job), "cancelled|1|3|authorization_lost")
        self.assertEqual(self.f.failures(), ["import.commit_failed|authorization_lost|" + self.f.actor + "|{6}"])
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM measurement.observation"), ["0"])

    def test_closing_a_job_reaches_only_its_own_batch_and_chain(self):
        # The owner policies hold even for another trigger of the same dispatcher session.
        first, job = self.requested()
        other, _ = self.requested("two", b"pseudo_id\nSYN-L2-914\n")
        event = ("INSERT INTO audit.audit_event (tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,"
                 "resource_id,action,outcome,reason_code) VALUES ('{}','probe',clock_timestamp(),'import.commit_failed',"
                 "'x','MEOfficer','R10','{}','import.commit_failed','failed','lease_expired');")
        probes = {
            "another batch": (event.format(pg.TENANT_A, other), "42501"),
            "another tenant": (event.format(pg.TENANT_B, first), "42501"),
            "own batch": (event.format(pg.TENANT_A, first), None),
            "other rows": (f"""IF EXISTS (SELECT FROM audit.audit_event WHERE tenant_id<>'{pg.TENANT_A}')
                OR EXISTS (SELECT FROM "import".import_batch WHERE id<>'{first}') THEN
                RAISE EXCEPTION 'visible' USING ERRCODE='P0001'; END IF;""", None),
        }
        self.db.rows(pg.ADMIN, event.format(pg.TENANT_B, other).replace("probe", "foreign"))
        self.claim()
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET attempts=2 WHERE id='{job}'")
        self.f.crash(job)
        for name, (body, state) in probes.items():
            with self.subTest(name), self.open(pg.ADMIN) as db, db.transaction(force_rollback=True):
                db.execute(f"""
                    CREATE FUNCTION f05_03_private.probe() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
                        SET search_path=pg_catalog AS $$ BEGIN {body} RETURN NULL; END $$;
                    ALTER FUNCTION f05_03_private.probe() OWNER TO qisha_f05_03_owner;
                    CREATE TRIGGER zz_probe AFTER UPDATE ON core.job FOR EACH ROW EXECUTE FUNCTION f05_03_private.probe();
                    SET LOCAL SESSION AUTHORIZATION {DISPATCHER};
                """)
                if state is None:
                    self.assertEqual(db.execute("SELECT r.outcome FROM app.expired_jobs() e, LATERAL app.reap_expired_job(e.tenant_id,e.job_id) r").fetchone(), ("dead",))
                else:
                    import psycopg
                    with self.assertRaises(psycopg.Error) as error:
                        db.execute("SELECT r.outcome FROM app.expired_jobs() e, LATERAL app.reap_expired_job(e.tenant_id,e.job_id) r")
                    self.assertEqual(error.exception.sqlstate, state)

    def test_reaper_yields_to_a_cancellation_in_progress(self):
        batch, job = self.requested()
        self.claim()
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET attempts=2 WHERE id='{job}'")
        self.f.crash(job)
        with self.f.connect() as db, db.transaction():
            self.f.authority(db, self.f.scope, "cancel")
            db.execute('SELECT 1 FROM "import".import_batch WHERE id=%s FOR UPDATE', (batch,))
            self.denied(DISPATCHER, "SELECT * FROM app.reap_expired_job(%s,%s)", pg.TENANT_A, job, state="55P03")
        self.f.command(batch, "cancel", 3, key="cancel")
        self.assertEqual((self.reap(), self.f.job(job)), ([], "cancelled|2|3|"))

    def request(self, path, store=None):
        from qisha.modules.m05.http import application
        seen = []
        app = application(lambda env, action, target: store or self.f.store, lambda *args: self.f.scope, None)
        body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": path}, lambda status, headers: seen.append(status)))
        return int(seen[0][:3]), loads(body)

    def test_job_status_is_scoped_to_its_actor_and_never_stale(self):
        batch, job = self.requested()
        path = "/api/v1/jobs/" + job
        expected = {"job_id": job, "type": "import.validate", "state": "ready", "attempts": 0, "max_attempts": 3,
                    "outcome_code": None, "resource_id": batch}
        self.assertEqual(self.request(path), (200, expected))
        self.claim()
        self.assertEqual(self.request(path), (200, dict(expected, state="leased")))
        self.f.crash(job)
        # The worker is gone, so the lease is not presented as work in progress.
        self.assertEqual(self.request(path), (200, dict(expected, state="leased", outcome_code="lease_expired")))
        self.reap()
        self.assertEqual(self.request(path)[1], dict(expected, attempts=1, outcome_code="lease_expired"))
        self.due(job)
        self.process(lambda: self.state(batch) == "validated")
        self.assertEqual(self.request(path)[1], dict(expected, state="succeeded", attempts=1))
        for tenant, cohort in ((pg.TENANT_A, pg.COHORT), (pg.TENANT_B, pg.COHORT)):
            store, user = self.f.officer(tenant, cohort)
            self.assertEqual(self.request(path, store)[0], 404)
            self.assertEqual(self.db.rows(pg.ADMIN, "SELECT count(*) FROM audit.audit_event WHERE "
                                          f"event_type='import.denied' AND actor_id='{user}'"), ["1"])
        # A job from before jobs had a type is still the actor's own job.
        denials = "SELECT count(*) FROM audit.audit_event WHERE event_type='import.denied'"
        before = self.db.rows(pg.ADMIN, denials)
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET type=NULL WHERE id='{job}'")
        self.assertEqual(self.request(path), (200, dict(expected, type=None, state="succeeded", attempts=1)))
        self.assertEqual(self.db.rows(pg.ADMIN, denials), before)
        self.assertEqual(self.request("/api/v1/jobs/" + str(uuid4()))[0], 404)
        self.assertEqual(self.request("/api/v1/jobs/" + job.upper())[0], 404)

    def test_validator_errors_follow_the_retry_rules(self):
        self.short_lease()
        for number, (error, expected) in enumerate(((ValueError, "failed|1|3|non_retryable"),
                                                    (PermissionError, "failed|1|3|non_retryable"),
                                                    (RuntimeError, "dead|3|3|lease_expired"))):
            with self.subTest(error.__name__), self.assertLogs("qisha.modules.m00.dispatch", "WARNING"):
                batch, job = self.requested(f"error-{number}", b"pseudo_id\nSYN-L2-92%d\n" % number)

                def boom(db, batch, rows):
                    raise error("SYN-L2-913")
                self.validate = boom
                self.process(lambda: self.state(batch) == "staged")
                self.assertEqual(self.f.job(job), expected)
                status = self.request("/api/v1/jobs/" + job)[1]
                self.assertEqual([status["state"], status["outcome_code"]], expected.split("|")[::3])
        self.assertEqual({row.split("|")[1] for row in self.f.failures()}, {"validation_unavailable"})
        self.f.verify_chain()

    def test_job_status_keeps_the_outcome_of_a_stale_commit(self):
        batch, _ = self.requested()
        self.process(lambda: self.state(batch) == "validated")
        counts = self.f.store.read(self.f.scope, batch)["fate_counts"]
        job = self.f.command(batch, "commit", 4, counts, "commit")
        validate = self.validate
        self.validate = lambda db, batch, rows: (validate(db, batch, rows)[0], {"synthetic": "changed"})
        self.process(lambda: self.state(batch) == "commit_failed")
        self.f.command(batch, "validate", 6, key="again")
        status = self.request("/api/v1/jobs/" + job)[1]
        self.assertEqual((status["state"], status["outcome_code"]), ("succeeded", "commit_failed"))

    def test_user_can_cancel_after_the_worker_reports_a_failure(self):
        for number, code in enumerate(("authorization_lost", "non_retryable")):
            with self.subTest(code):
                batch, job = self.requested(code, b"pseudo_id\nSYN-L2-93%d\n" % number)
                _, proof = self.claim()
                self.assertEqual(self.call("SELECT app.report_job_failure(%s,%s)", proof, code, user=pg.WORKER), [(True,)])
                self.f.command(batch, "cancel", 3, key="cancel-" + code)
                self.assertEqual((self.state(batch), self.f.job(job).split("|")[0], self.reap()),
                                 ("discarded", "cancelled", []))
        self.assertEqual(self.f.failures(), [])

    def test_reaper_passes_a_locked_or_failing_job(self):
        for number, locked in enumerate((True, False)):
            with self.subTest(locked=locked):
                stuck, first = self.requested(f"stuck-{number}", b"pseudo_id\nSYN-L2-94%d\n" % number)
                self.claim()
                _, second = self.requested(f"next-{number}", b"pseudo_id\nSYN-L2-95%d\n" % number)
                self.claim()
                self.db.rows(pg.ADMIN, f"UPDATE core.job SET attempts=2 WHERE id='{first}'")
                self.f.crash(first)
                self.f.crash(second)
                with self.open(pg.ADMIN) as db, db.transaction(force_rollback=True):
                    if locked:
                        db.execute('SELECT 1 FROM "import".import_batch WHERE id=%s FOR UPDATE', (stuck,))
                    else:
                        self.db.rows(pg.ADMIN, f"""
                            CREATE FUNCTION f05_03_test.refuse() RETURNS trigger LANGUAGE plpgsql AS
                                $$ BEGIN RAISE EXCEPTION 'refused'; END $$;
                            CREATE TRIGGER aa_refuse AFTER UPDATE ON core.job FOR EACH ROW
                                WHEN (NEW.id='{first}') EXECUTE FUNCTION f05_03_test.refuse()""")
                        self.addCleanup(self.db.rows, pg.ADMIN, "DROP FUNCTION f05_03_test.refuse() CASCADE")
                    self.process(lambda: self.f.job(second).startswith("ready|1"))
                self.assertEqual(self.f.job(first), "leased|2|3|")
                self.db.rows(pg.ADMIN, f"UPDATE core.job SET run_after='infinity' WHERE id='{second}'")

    def test_heartbeat_cannot_renew_beyond_the_execution_limit(self):
        _, job = self.requested()
        _, proof = self.claim()
        beat = "SELECT app.heartbeat_job(%s)"

        def leased_since(interval):
            self.db.rows(pg.ADMIN, "UPDATE core.job SET leased_at=clock_timestamp()-f05_03_private.execution_limit()"
                                   f"+interval '{interval}' WHERE id='{job}'")
        leased_since("5 seconds")
        self.assertEqual(self.call(beat, proof, user=pg.WORKER), [(True,)])
        self.assertEqual(self.db.rows(pg.ADMIN, "SELECT lease_expires_at=leased_at+f05_03_private.execution_limit() "
                                                f"FROM core.job WHERE id='{job}'"), ["t"])
        leased_since("0 seconds")
        self.assertEqual(self.call(beat, proof, user=pg.WORKER), [(False,)])

    def test_closing_under_a_savepoint_is_refused_not_skipped(self):
        import psycopg
        batch, job = self.requested()
        self.claim()
        self.db.rows(pg.ADMIN, f"UPDATE core.job SET attempts=2 WHERE id='{job}'")
        self.f.crash(job)
        with self.open(DISPATCHER) as db, db.transaction():
            with self.assertRaises(psycopg.errors.FeatureNotSupported), db.transaction():
                db.execute("SELECT * FROM app.reap_expired_job(%s,%s)", (pg.TENANT_A, job))
        self.assertEqual((self.f.job(job), self.state(batch)), ("leased|2|3|", "validating"))
        self.assertEqual(self.reap(), [(job, "dead")])

    def test_composed_application_and_worker_serve_the_job(self):
        from types import SimpleNamespace
        from qisha.composition import create_app, run_import_worker
        from qisha.modules.m05.http import application
        batch, job = self.requested()
        policy = SimpleNamespace(allowed_origins=frozenset())
        app = create_app(sessions=SimpleNamespace(policy=policy), import_app=application(
            lambda env, action, target: self.f.store, lambda *args: self.f.scope, None))

        def status():
            seen = []
            body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/api/v1/jobs/" + job},
                                lambda line, headers: seen.append(line)))
            self.assertEqual(seen, ["200 OK"])
            return loads(body)["state"]
        self.assertEqual(status(), "ready")
        stop, seen = Event(), []

        def run_worker(db, proof, target, current):
            seen.append((target, current(db)))
            self.perform(db, proof, target)
            stop.set()
        run_import_worker(open_dispatcher=lambda: self.open(DISPATCHER), open_worker=lambda: self.open(pg.WORKER),
                          run_worker=run_worker, worker_current=lambda db: "bound", stop=stop)
        self.assertEqual((seen, status(), self.state(batch)), ([(job, "bound")], "succeeded", "validated"))

    def test_dispatch_migration_types_derivable_jobs(self):
        committed, old = self.requested()
        self.process(lambda: self.state(committed) == "validated")
        counts = self.f.store.read(self.f.scope, committed)["fate_counts"]
        commit = self.f.command(committed, "commit", 4, counts, "commit")
        self.process(lambda: self.state(committed) == "committed")
        cancelled, stopped = self.requested("two", b"pseudo_id\nSYN-L2-914\n")
        self.f.command(cancelled, "cancel", 3, key="cancel")
        batch, first = self.requested("three", b"pseudo_id\nSYN-L2-915\n")
        self.process(lambda: self.state(batch) == "validated")
        job = self.f.command(batch, "validate", 4, key="again")
        shape = self.f.shape()
        self.f.reapply("055_m00_job_dispatch.sql", """
            ALTER POLICY enqueue_import ON core.job
                WITH CHECK (tenant_id=app.current_tenant() AND app.import_actor() IS NOT NULL AND state='ready');
            DROP FUNCTION app.claim_next_job(bytea,text[]), app.expired_jobs(), app.reap_expired_job(uuid,uuid),
                app.heartbeat_job(text),
                app.report_job_failure(text,text), app.import_job_status(uuid),
                f05_03_private.lock_current_lease(text);
            ALTER TABLE core.job DROP COLUMN type;
        """)
        self.f.reapply("072_m00_job_scope.sql", "")
        self.f.assert_shape(shape)
        types = dict(row.split("|") for row in self.db.rows(pg.ADMIN, "SELECT id,type FROM core.job"))
        # Once a batch requested a commit, the type of its earlier jobs is ambiguous.
        self.assertEqual([types[item] for item in (commit, stopped, first, job, old)],
                         ["import.commit"] + ["import.validate"] * 3 + [""])
        self.process(lambda: self.state(batch) == "validated")
