"""R-01..R-07 over loopback HTTP and a disposable, verified L2 PostgreSQL database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json import dumps, loads
from os import getenv
from secrets import token_bytes
from threading import Barrier, Event, RLock, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_f05_03_postgres as postgres
import test_s1_bl_002_roster_batch1 as fixture

from qisha.modules.m02.roster_access import LocalRosterAccess


@contextmanager
def http_server(route):
    class Handler(BaseHTTPRequestHandler):
        def handle_route(self):
            length = int(self.headers.get("Content-Length", 0))
            body = loads(self.rfile.read(length)) if length else None
            status, headers, payload = route(self.command, self.path, dict(self.headers.items()), body)
            encoded = dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            if encoded:
                self.wfile.write(encoded)

        do_GET = do_POST = do_PUT = do_DELETE = handle_route

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join(timeout=5)


@unittest.skipUnless(getenv("QISHA_BL002_POSTGRES") == "1",
                     "requires the disposable S1-BL-002 PostgreSQL runner")
class RosterPostgresHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        postgres.PostgresIsolationTests.setUpClass()
        import psycopg
        from qisha.modules.m03 import roster_postgres
        cls.driver = psycopg
        cls.implementation = roster_postgres
        cls.port = postgres.PostgresIsolationTests.port

    def connect(self, role=postgres.ADMIN):
        return self.driver.connect(
            host="127.0.0.1", port=self.port, dbname=postgres.DATABASE, user=role,
            connect_timeout=5, options="-c statement_timeout=12000",
        )

    def setUp(self):
        self.replay_secret = token_bytes(32)
        self.assignment_lock = RLock()
        self.foreign_tenant = fixture.fixture_id("foreign-tenant")
        self.proofs = {fixture.TENANT: "l2-bl002-a", self.foreign_tenant: "l2-bl002-b"}
        with self.connect() as sql:
            sql.execute("SELECT f05_03_test.reset_fixture()")
            for tenant, proof in self.proofs.items():
                sql.execute("INSERT INTO core.tenant VALUES (%s, 'Synthetic roster institution', 'L2 SYNTHETIC')",
                            (tenant,))
                sql.execute("""
                    INSERT INTO core.program (tenant_id, id, program_code, program_version)
                    VALUES (%s, %s, 'L2-ROSTER', '1')
                """, (tenant, fixture.PROGRAM))
                sql.execute("""
                    INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
                    VALUES (%s, %s, %s, 'L2-ROSTER', '[2030-01-01,2030-02-01)')
                """, (tenant, fixture.COHORT, fixture.PROGRAM))
                sql.execute("INSERT INTO core.cohort_group VALUES (%s, %s, %s, %s)",
                            (tenant, fixture.PROGRAM, fixture.COHORT, fixture.GROUP))
                sql.execute("""
                    INSERT INTO f05_03_private.session_grant
                    VALUES (sha256(convert_to(%s, 'UTF8')), %s, 'qisha_app',
                            clock_timestamp() + interval '5 minutes', NULL)
                """, (proof, tenant))
                for trainee, pseudonym in fixture.TRAINEES.items():
                    sql.execute("INSERT INTO core.trainee_in_program VALUES (%s, %s, %s, %s)",
                                (tenant, fixture.PROGRAM, trainee, pseudonym))
        self.auth, self.route = self.compose()

    def compose(self, *, assignment_guard=None):
        # Each composition has an independent M01 session mutex.
        auth = fixture.RosterDraftAndFreezeContracts()
        auth.setUp()
        access = LocalRosterAccess(sessions=auth.sessions, assignments=auth,
                                   record_event=auth.events.append)
        route = self.implementation.create_postgres_roster_handler(
            access=access, clock=lambda: auth.now, replay_secret=self.replay_secret,
            application_dsn=(f"host=127.0.0.1 port={self.port} dbname={postgres.DATABASE} "
                             f"user={postgres.APP} connect_timeout=5"),
            resolve_db_proof=lambda actor: self.proofs.get(actor.tenant_id),
            assignment_guard=assignment_guard or (lambda: self.assignment_lock),
        )
        return auth, route

    def request(self, endpoint, method, path, body=None, *, actor=None, etag=None, key=None,
                content_type="application/json"):
        issued = actor or self.auth.actor
        headers = {"Cookie": f"__Host-qisha_session={issued.identifier}",
                   "Origin": fixture.ORIGIN, "Sec-Fetch-Site": "same-origin",
                   "X-CSRF-Token": issued.csrf_token, "Accept-Language": "en"}
        if body is not None:
            headers["Content-Type"] = content_type
        if etag is not None:
            headers["If-Match"] = etag
        if key is not None:
            headers["Idempotency-Key"] = key
        connection = HTTPConnection(*endpoint, timeout=16)
        try:
            connection.request(method, path, dumps(body) if body is not None else None, headers)
            with connection.getresponse() as response:
                raw = response.read()
                return response.status, {name.lower(): val for name, val in response.getheaders()}, (
                    loads(raw) if raw else None
                )
        finally:
            connection.close()

    def check(self, expected, response):
        status, headers, data = response
        self.assertEqual(status, expected, data)
        return headers, data

    def draft(self, endpoint, *, key=None):
        _, data = self.check(
            201, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key or str(uuid4())),
        )
        path = f"/api/v1/roster-versions/{data['id']}"
        headers, roster = self.check(200, self.request(endpoint, "GET", path))
        self.assertEqual(roster["status"], "draft")
        return path, headers["etag"], data["id"]

    def put(self, endpoint, path, trainee, etag, *, actor=None):
        member = fixture.fixture_id(f"database-member-{trainee}")
        response = self.request(endpoint, "PUT", f"{path}/memberships/{member}",
                                {"trainee_in_program_id": trainee, "eligible": True},
                                etag=etag, actor=actor)
        return member, response

    def committed(self):
        with self.connect() as sql:
            versions = sql.execute("SELECT id::text, version, frozen_at FROM core.roster_version").fetchall()
            members = sql.execute("""
                SELECT id::text, eligible FROM core.roster_membership ORDER BY id
            """).fetchall()
            receipts = sql.execute("SELECT count(*) FROM core.roster_replay").fetchone()[0]
            audit = sql.execute("""
                SELECT detail::jsonb FROM audit.roster_event WHERE stream = 'success' ORDER BY seq
            """).fetchall()
        return versions, members, receipts, [row[0] for row in audit]

    def denial_reasons(self):
        with self.connect() as sql:
            return [row[0] for row in sql.execute("""
                SELECT detail::jsonb->>'reason_code'
                FROM audit.roster_event WHERE stream = 'denial' ORDER BY seq
            """)]

    @contextmanager
    def reject_success_audit(self, event_type):
        with self.connect() as sql:
            sql.execute("""
                CREATE OR REPLACE FUNCTION audit.fail_roster_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.detail::jsonb->>'event_type' = TG_ARGV[0] THEN
                        RAISE EXCEPTION 'Synthetic after-insert audit failure';
                    END IF;
                    RETURN NEW;
                END;
                $$
            """)
            sql.execute(self.driver.sql.SQL("""
                CREATE TRIGGER fail_roster_fixture AFTER INSERT ON audit.roster_event
                    FOR EACH ROW EXECUTE FUNCTION audit.fail_roster_fixture({})
            """).format(self.driver.sql.Literal(event_type)))
        try:
            yield
        finally:
            with self.connect() as sql:
                sql.execute("DROP TRIGGER fail_roster_fixture ON audit.roster_event")
                sql.execute("DROP FUNCTION audit.fail_roster_fixture()")

    def test_committed_http_lifecycle_and_thin_trainer_projection(self):
        key = str(uuid4())
        with http_server(self.route) as endpoint:
            self.check(415, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS,
                                         {"contact": "SYNTHETIC-CONTACT"}, key=str(uuid4()),
                                         content_type="text/plain"))
            self.check(422, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS,
                                         {"contact": "SYNTHETIC-CONTACT"}, key=str(uuid4())))
            self.assertEqual(self.committed(), ([], [], 0, []))
            path, etag, roster_id = self.draft(endpoint, key=key)
            versions, _, receipts, events = self.committed()
            self.assertEqual((len(versions), receipts, events[0]["event_type"]), (1, 1, "roster.draft_created"))
            _, listed = self.check(200, self.request(endpoint, "GET", fixture.ROSTER_VERSIONS))
            self.assertEqual([row["id"] for row in listed["data"]], [roster_id])
            trainees = iter(fixture.TRAINEES)
            first = next(trainees)
            member, response = self.put(endpoint, path, first, etag)
            headers, _ = self.check(200, response)
            _, projected = self.check(200, self.request(endpoint, "GET", f"{path}/memberships",
                                                       actor=self.auth.trainer))
            self.assertEqual(projected["data"], [{"trainee_pseudo_id": fixture.TRAINEES[first]}])
            self.check(404, self.request(endpoint, "GET", path, actor=self.auth.foreign))
            self.check(204, self.request(endpoint, "DELETE", f"{path}/memberships/{member}",
                                         etag=headers["etag"]))
            headers, _ = self.check(200, self.request(endpoint, "GET", path))
            member, response = self.put(endpoint, path, next(trainees), headers["etag"])
            headers, _ = self.check(200, response)
            _, denied = self.check(403, self.request(endpoint, "POST", f"{path}/freeze",
                                                     fixture.FREEZE, etag=headers["etag"]))
            self.assertEqual(denied["code"], "reauth_required")
            self.auth.step_up()
            freeze_headers, roster = self.check(200, self.request(endpoint, "POST", f"{path}/freeze",
                                                                 fixture.FREEZE, etag=headers["etag"]))
            self.assertEqual((roster["status"], roster["eligible_count"]), ("frozen", 1))
            self.check(409, self.request(endpoint, "DELETE", f"{path}/memberships/{member}",
                                         etag=freeze_headers["etag"]))

        # A separate, fresh handler reads committed PostgreSQL rows and replay receipts.
        fresh_auth, fresh_route = self.compose()
        with http_server(fresh_route) as endpoint:
            _, reread = self.check(200, self.request(endpoint, "GET", path, actor=fresh_auth.actor))
            headers, replay = self.check(201, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {},
                                                          actor=fresh_auth.actor, key=key))
            self.assertEqual((reread["status"], replay["id"], headers["idempotent-replayed"]),
                             ("frozen", roster_id, "true"))
        versions, members, receipts, events = self.committed()
        self.assertEqual(versions[0][1], 5)
        self.assertIsNotNone(versions[0][2])
        self.assertEqual((members, receipts), ([(member, True)], 1))
        self.assertEqual([event["event_type"] for event in events], [
            "roster.draft_created", "roster.membership_changed", "roster.membership_changed",
            "roster.membership_changed", "roster.frozen", "roster.replayed",
        ])
        self.assertEqual(events[-2]["reference"], roster["meta"]["request_id"])
        with self.connect(postgres.APP) as sql:
            sql.execute("SELECT app.bind_session(%s)", (self.proofs[self.foreign_tenant],))
            self.assertEqual(sql.execute(
                "SELECT id FROM core.roster_version WHERE id = %s", (roster_id,),
            ).fetchall(), [])

    def test_out_of_scope_group_is_indistinguishable_from_missing_group_on_create(self):
        missing = f"/api/v1/groups/{fixture.FOREIGN_GROUP}/roster-versions"
        with self.assignment_lock:
            self.auth.assignment_rows.pop(self.auth.manager_id)
        with http_server(self.route) as endpoint:
            _, hidden = self.check(404, self.request(
                endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=str(uuid4()),
            ))
            _, absent = self.check(404, self.request(endpoint, "POST", missing, {}, key=str(uuid4())))
        self.assertEqual(hidden.pop("code"), "not_found")
        self.assertEqual(absent.pop("code"), "not_found")
        hidden.pop("request_id")
        absent.pop("request_id")
        self.assertEqual(hidden, absent)
        self.assertEqual(self.committed(), ([], [], 0, []))

    def test_lost_commit_acknowledgement_replays_one_draft_without_a_false_denial(self):
        exit_transaction = self.driver.Transaction.__exit__
        key = str(uuid4())

        def lose_acknowledgement(transaction, exc_type, value, traceback):
            result = exit_transaction(transaction, exc_type, value, traceback)
            if exc_type is None:
                raise self.driver.OperationalError("Synthetic lost acknowledgement after COMMIT")
            return result

        with http_server(self.route) as endpoint:
            with patch.object(self.driver.Transaction, "__exit__", lose_acknowledgement):
                _, unavailable = self.check(503, self.request(
                    endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key,
                ))
            self.assertEqual(unavailable["code"], "unavailable")
            versions, members, receipts, events = self.committed()
            self.assertEqual((len(versions), members, receipts), (1, [], 1))
            self.assertEqual([event["event_type"] for event in events], ["roster.draft_created"])
            headers, replay = self.check(201, self.request(
                endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key,
            ))
            self.assertEqual((headers["idempotent-replayed"], replay["id"]), ("true", versions[0][0]))
        with self.connect() as sql:
            self.assertEqual(sql.execute(
                "SELECT count(*) FROM audit.roster_event WHERE stream = 'denial'",
            ).fetchone()[0], 0)
        _, _, receipts, events = self.committed()
        self.assertEqual(receipts, 1)
        self.assertEqual([event["event_type"] for event in events], ["roster.draft_created", "roster.replayed"])

    def test_after_insert_audit_failure_rolls_back_draft_membership_and_freeze(self):
        with http_server(self.route) as endpoint:
            with self.reject_success_audit("roster.draft_created"):
                self.check(503, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=str(uuid4())))
                self.assertEqual(self.committed(), ([], [], 0, []))
            path, etag, _ = self.draft(endpoint)
            before = self.committed()
            with self.reject_success_audit("roster.membership_changed"):
                _, response = self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)
                self.check(503, response)
                self.assertEqual(self.committed(), before)
            member, response = self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)
            headers, _ = self.check(200, response)
            before = self.committed()
            with self.reject_success_audit("roster.membership_changed"):
                self.check(503, self.request(endpoint, "DELETE", f"{path}/memberships/{member}",
                                             etag=headers["etag"]))
                self.assertEqual(self.committed(), before)
            self.auth.step_up()
            with self.reject_success_audit("roster.frozen"):
                self.check(503, self.request(endpoint, "POST", f"{path}/freeze",
                                             fixture.FREEZE, etag=headers["etag"]))
                self.assertEqual(self.committed(), before)
            self.check(200, self.request(endpoint, "POST", f"{path}/freeze",
                                         fixture.FREEZE, etag=headers["etag"]))

    @contextmanager
    def pause_success_audit(self, event_type):
        lock_id = 971002
        with self.connect() as sql:
            sql.execute("""
                CREATE FUNCTION audit.pause_roster_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.detail::jsonb->>'event_type' = TG_ARGV[0] THEN
                        PERFORM pg_advisory_xact_lock(TG_ARGV[1]::bigint);
                    END IF;
                    RETURN NEW;
                END;
                $$
            """)
            sql.execute(self.driver.sql.SQL("""
                CREATE TRIGGER pause_roster_fixture AFTER INSERT ON audit.roster_event
                    FOR EACH ROW EXECUTE FUNCTION audit.pause_roster_fixture({}, {})
            """).format(self.driver.sql.Literal(event_type), self.driver.sql.Literal(str(lock_id))))
        try:
            with self.connect() as locker:
                locker.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (lock_id,))
                yield
        finally:
            with self.connect() as sql:
                sql.execute("DROP TRIGGER pause_roster_fixture ON audit.roster_event")
                sql.execute("DROP FUNCTION audit.pause_roster_fixture()")

    def await_database_lock(self, query_pattern, *, count=1):
        deadline = monotonic() + 8
        with self.connect() as monitor:
            monitor.autocommit = True
            while monotonic() < deadline:
                waiting = monitor.execute("""
                    SELECT count(*) FROM pg_stat_activity WHERE usename = 'qisha_app'
                        AND wait_event_type = 'Lock' AND query LIKE %s
                """, (query_pattern,)).fetchone()[0]
                if waiting == count:
                    return
                sleep(0.025)
        self.fail("Expected HTTP requests did not reach the PostgreSQL lock")

    def test_assignment_withdrawal_after_audit_insert_rolls_back_membership_and_success(self):
        with http_server(self.route) as endpoint, ThreadPoolExecutor(max_workers=1) as pool:
            path, etag, _ = self.draft(endpoint)
            before = self.committed()
            with self.pause_success_audit("roster.membership_changed"):
                pending = pool.submit(self.put, endpoint, path, next(iter(fixture.TRAINEES)), etag)
                self.await_database_lock("%INSERT INTO audit.roster_event%")
                self.assertEqual(self.committed(), before)
                with self.assignment_lock:
                    removed = self.auth.assignment_rows.pop(self.auth.manager_id)
            _, response = pending.result(timeout=15)
            _, denial = self.check(403, response)
            self.assertEqual(denial["code"], "forbidden")
            self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), ["forbidden"])
            second_session = self.auth.sign_in("manager")
            for actor in (self.auth.actor, second_session):
                self.check(404, self.request(endpoint, "GET", path, actor=actor))
            with self.assignment_lock:
                self.auth.assignment_rows[self.auth.manager_id] = removed
            current, _ = self.check(200, self.request(endpoint, "GET", path))
            self.assertEqual(current["etag"], etag)

    def test_step_up_expiry_after_audit_insert_rolls_back_freeze_and_success(self):
        with http_server(self.route) as endpoint, ThreadPoolExecutor(max_workers=1) as pool:
            path, etag, _ = self.draft(endpoint)
            _, response = self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)
            headers, _ = self.check(200, response)
            self.auth.step_up()
            before = self.committed()
            with self.pause_success_audit("roster.frozen"):
                pending = pool.submit(self.request, endpoint, "POST", f"{path}/freeze",
                                      fixture.FREEZE, etag=headers["etag"])
                self.await_database_lock("%INSERT INTO audit.roster_event%")
                self.assertEqual(self.committed(), before)
                self.auth.now += fixture.POLICY["reauthentication_window"]
            _, denial = self.check(403, pending.result(timeout=15))
            self.assertEqual(denial["code"], "reauth_required")
            self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), ["reauth_required"])
            current, roster = self.check(200, self.request(endpoint, "GET", path))
            self.assertEqual((current["etag"], roster["status"]), (headers["etag"], "draft"))

    def test_replay_expiry_during_publication_rolls_back_its_success_event(self):
        key = str(uuid4())
        with http_server(self.route) as endpoint, ThreadPoolExecutor(max_workers=1) as pool:
            self.draft(endpoint, key=key)
            before = self.committed()
            with self.pause_success_audit("roster.replayed"):
                pending = pool.submit(self.request, endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key)
                self.await_database_lock("%INSERT INTO audit.roster_event%")
                self.auth.now += self.route._replay_ttl
            _, expired = self.check(409, pending.result(timeout=15))
            self.assertEqual(expired["code"], "state_conflict")
            self.assertEqual(self.committed(), before)

    def test_database_grant_can_expire_while_waiting_for_assignment_fence(self):
        waiting = Event()
        resume = Event()

        @contextmanager
        def held_assignment_guard():
            waiting.set()
            if not resume.wait(timeout=14):
                raise TimeoutError("Synthetic assignment fence did not resume")
            with self.assignment_lock:
                yield

        future_auth, future_route = self.compose(assignment_guard=held_assignment_guard)
        with http_server(self.route) as initial, http_server(future_route) as delayed:
            path, etag, _ = self.draft(initial)
            before = self.committed()
            with self.connect() as sql:
                expiry = sql.execute("""
                    UPDATE f05_03_private.session_grant SET expires_at = clock_timestamp() + interval '6 seconds'
                    WHERE tenant_id = %s RETURNING expires_at
                """, (fixture.TENANT,)).fetchone()[0]
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.put, delayed, path, next(iter(fixture.TRAINEES)),
                                      etag, actor=future_auth.actor)
                try:
                    self.assertTrue(waiting.wait(timeout=5), "Request did not reach the assignment fence")
                    with self.connect() as sql:
                        self.assertTrue(sql.execute("SELECT clock_timestamp() < %s", (expiry,)).fetchone()[0])
                        delay = sql.execute("""
                            SELECT greatest(0, extract(epoch FROM %s - clock_timestamp())::double precision)
                        """, (expiry,)).fetchone()[0]
                    self.assertEqual(self.committed(), before)
                    sleep(delay + 0.05)
                finally:
                    resume.set()
                _, response = pending.result(timeout=15)
                self.check(503, response)
            self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), [])

    def test_two_http_workers_with_same_etag_contend_in_postgres(self):
        second_auth, second_route = self.compose()
        barrier = Barrier(2)
        trainees = list(fixture.TRAINEES)[:2]

        def write(endpoint, actor, trainee):
            barrier.wait(timeout=5)
            return self.put(endpoint, path, trainee, etag, actor=actor)[1]

        with http_server(self.route) as first, http_server(second_route) as second:
            path, etag, roster_id = self.draft(first)
            with ThreadPoolExecutor(max_workers=2) as pool:
                with self.connect() as locker:
                    locker.execute("SELECT 1 FROM core.roster_version WHERE id = %s FOR UPDATE", (roster_id,))
                    futures = [
                        pool.submit(write, first, self.auth.actor, trainees[0]),
                        pool.submit(write, second, second_auth.actor, trainees[1]),
                    ]
                    self.await_database_lock("%core.roster_version%FOR UPDATE%", count=2)
                results = [future.result(timeout=15) for future in futures]
            self.assertEqual(sorted(result[0] for result in results), [200, 412])
            self.assertEqual(next(result for result in results if result[0] == 412)[2]["code"],
                             "precondition_failed")
        versions, members, _, events = self.committed()
        self.assertEqual((versions[0][1], len(members)), (2, 1))
        self.assertEqual([event["event_type"] for event in events],
                         ["roster.draft_created", "roster.membership_changed"])
