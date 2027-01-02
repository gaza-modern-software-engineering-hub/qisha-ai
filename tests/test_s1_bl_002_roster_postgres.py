"""R-01..R-07 over loopback HTTP and a disposable, verified L2 PostgreSQL database."""

from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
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


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


@contextmanager
def http_server(route):
    class Handler(BaseHTTPRequestHandler):
        def handle_route(self):
            request_headers = dict(self.headers.items())
            body = None
            try:
                length = int(self.headers.get("Content-Length", 0))
                if (not 0 <= length <= 65536 or "Transfer-Encoding" in self.headers
                        or len(set(name.lower() for name in self.headers)) != len(self.headers)):
                    raise ValueError
                if length:
                    body = loads(self.rfile.read(length).decode("utf-8"), object_pairs_hook=unique_fields)
                    if body is None:
                        raise ValueError
            except (ValueError, RecursionError):
                # Route invalid wire input through the sanitized 400 response.
                request_headers = None
            status, headers, payload = route(self.command, self.path, request_headers, body)
            encoded = dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            if encoded and self.command != "HEAD":
                self.wfile.write(encoded)

        do_OPTIONS = do_HEAD = do_PATCH = do_GET = do_POST = do_PUT = do_DELETE = handle_route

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

    def compose(self, *, assignment_guard=None, shared_auth=None):
        # Workers use independent M01 mutexes unless explicitly sharing a session service.
        auth = shared_auth or fixture.RosterDraftAndFreezeContracts()
        if shared_auth is None:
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
                content_type="application/json", raw=None, overrides=None):
        issued = actor or self.auth.actor
        headers = {"Cookie": f"__Host-qisha_session={issued.identifier}",
                   "Origin": fixture.ORIGIN, "Sec-Fetch-Site": "same-origin",
                   "X-CSRF-Token": issued.csrf_token, "Accept-Language": "en"}
        if body is not None or raw is not None:
            headers["Content-Type"] = content_type
        if etag is not None:
            headers["If-Match"] = etag
        if key is not None:
            headers["Idempotency-Key"] = key
        connection = HTTPConnection(*endpoint, timeout=16)
        try:
            connection.request(method, path, dumps(body) if body is not None else raw, headers | (overrides or {}))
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

    def test_commit_ack_failures_and_cancellation_do_not_invent_denials(self):
        exit_transaction = self.driver.Transaction.__exit__
        for failure in (RuntimeError, ValueError, CancelledError, AsyncCancelledError):
            with self.subTest(failure=failure):
                # Each interruption must follow a new commit before its replay is tested.
                self.setUp()
                actor = self.auth.actor
                headers = {"Cookie": f"__Host-qisha_session={actor.identifier}", "Origin": fixture.ORIGIN,
                           "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": actor.csrf_token,
                           "Content-Type": "application/json", "Idempotency-Key": str(uuid4())}

                def create():
                    return self.route("POST", fixture.ROSTER_VERSIONS, headers, {})

                def interrupted(transaction, exc_type, value, traceback):
                    result = exit_transaction(transaction, exc_type, value, traceback)
                    if exc_type is None:
                        raise failure("Synthetic interruption")
                    return result

                before = len(self.committed()[3])
                with patch.object(self.driver.Transaction, "__exit__", interrupted):
                    if failure in (CancelledError, AsyncCancelledError):
                        with self.assertRaises(failure):
                            create()
                    else:
                        _, problem = self.check(503, create())
                        self.assertEqual(problem["code"], "unavailable")
                versions, _, receipts, events = self.committed()
                self.assertEqual((len(versions), receipts, len(events)), (1, 1, before + 1))
                self.assertEqual(sum(e["event_type"] == "roster.draft_created" for e in events), 1)
                self.assertEqual(self.denial_reasons(), [])
                self.assertEqual(self.check(201, create())[1]["id"], versions[0][0])

    def test_lazy_authority_expiry_at_read_and_write_publication(self):
        with http_server(self.route) as endpoint:
            path, etag, _ = self.draft(endpoint)
            before = self.committed()
            for method in ("GET", "PUT"):
                deadline = self.auth.now + timedelta(seconds=1)
                row = replace(self.auth.assignment_rows[self.auth.manager_id], valid_until=deadline)
                fenced = False

                @contextmanager
                def guard():
                    nonlocal fenced
                    with self.assignment_lock:
                        fenced = True
                        yield

                def delayed(**kwargs):
                    yield row
                    if fenced:
                        self.auth.now = deadline

                with patch.object(self.route._store, "assignment_guard", guard), patch.object(
                        self.auth, "assignments", delayed):
                    if method == "GET":
                        self.check(404, self.request(endpoint, "GET", fixture.ROSTER_VERSIONS))
                    else:
                        self.check(403, self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)[1])
                self.assertTrue(fenced)
                self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), ["forbidden"])

    def test_wire_validation_and_membership_identity(self):
        with http_server(self.route) as endpoint:
            self.check(422, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}))
            path, etag, _ = self.draft(endpoint)
            first, second, *_ = fixture.TRAINEES
            member, response = self.put(endpoint, path, first, etag)
            etag = self.check(200, response)[0]["etag"]
            item = f"{path}/memberships/{member}"
            before = self.committed()
            self.check(200, self.request(endpoint, "GET", fixture.ROSTER_VERSIONS + "?limit=1"))
            self.check(405, self.request(endpoint, "PATCH", path))
            self.check(405, self.request(endpoint, "OPTIONS", path))
            self.check(405, self.request(endpoint, "HEAD", path))
            english = self.check(404, self.request(endpoint, "GET", path + "/missing"))[1]
            arabic = self.check(404, self.request(endpoint, "GET", path + "/missing",
                                                  overrides={"Accept-Language": "ar"}))[1]
            self.assertNotEqual(english["title"], arabic["title"])
            self.assertEqual(english["code"], arabic["code"])
            for query in ("limit=201", "limit=0", "offset=1", "limit=2&limit=3", "cursor=bad"):
                self.check(400, self.request(endpoint, "GET", path + "/memberships?" + query))
            for method, raw in (("PUT", b"{"), ("DELETE", b"null"),
                                ("PUT", ('{"eligible":false,"eligible":true,"trainee_in_program_id":"'
                                         + first + '"}').encode())):
                self.check(400, self.request(endpoint, method, item, etag=etag, raw=raw))
            for trainee, eligible in ((first, 1), (first, "true"), (first, None), ("bad", True),
                                      (second, True), (str(uuid4()), True)):
                self.check(422, self.request(endpoint, "PUT", item,
                                             {"trainee_in_program_id": trainee, "eligible": eligible}, etag=etag))
            self.check(422, self.request(endpoint, "PUT", f"{path}/memberships/{uuid4()}",
                                         {"trainee_in_program_id": first, "eligible": True}, etag=etag))
            self.check(428, self.request(endpoint, "DELETE", item))
            for headers in ({"Origin": "https://other.example.test"}, {"X-CSRF-Token": ""},
                            {"Sec-Fetch-Site": "cross-site"}):
                self.check(403, self.request(endpoint, "DELETE", item, etag=etag, overrides=headers))
            self.assertEqual(self.committed(), before)

    def test_frozen_and_audit_sql_privileges_and_tenant_binding(self):
        with http_server(self.route) as endpoint:
            path, etag, roster_id = self.draft(endpoint)
            first, second, *_ = fixture.TRAINEES
            member, response = self.put(endpoint, path, first, etag)
            self.auth.step_up()
            frozen, _ = self.check(200, self.request(endpoint, "POST", path + "/freeze", fixture.FREEZE,
                                                      etag=self.check(200, response)[0]["etag"]))
            before = self.committed()
            etag = frozen["etag"]
            self.check(409, self.put(endpoint, path, second, etag)[1])
            self.check(409, self.request(endpoint, "DELETE", path + "/memberships/" + member, etag=etag))
            self.check(409, self.request(endpoint, "POST", path + "/freeze", fixture.FREEZE, etag=etag))
            with patch.dict(self.proofs, {fixture.TENANT: self.proofs[self.foreign_tenant]}):
                self.check(503, self.request(endpoint, "GET", path))
        tables = ("core.cohort_group", "core.trainee_in_program", "core.roster_version",
                  "core.roster_membership", "core.roster_replay", "audit.roster_event")
        with self.connect(postgres.APP) as sql:
            for table in tables:
                if table == "core.cohort_group":
                    with self.assertRaises(self.driver.errors.InsufficientPrivilege), sql.transaction():
                        sql.execute("SELECT * FROM core.cohort_group")
                else:
                    self.assertEqual(sql.execute(f"SELECT * FROM {table}").fetchall(), [])
                self.assertEqual(sql.execute("""
                    SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner),
                           has_table_privilege('qisha_worker', oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
                    FROM pg_class WHERE oid = %s::regclass
                """, (table,)).fetchone(), (True, True, "qisha_f05_03_owner", False))
            for function in ("app.guard_roster_version()", "app.guard_roster_membership()"):
                self.assertFalse(sql.execute("SELECT has_function_privilege(%s, 'EXECUTE')",
                                             (function,)).fetchone()[0])
            sql.execute("SELECT app.bind_session(%s)", (self.proofs[fixture.TENANT],))
            self.assertEqual(sql.execute("SELECT * FROM app.roster_group_scope(%s,%s)",
                                         (self.foreign_tenant, fixture.GROUP)).fetchall(), [])
            for statement, args in (
                ("INSERT INTO core.roster_membership VALUES (%s,%s,%s,%s,%s,true)",
                 (fixture.TENANT, fixture.PROGRAM, roster_id, str(uuid4()), second)),
                ("UPDATE core.roster_membership SET eligible=false", ()),
                ("UPDATE core.roster_membership SET trainee_id=%s", (second,)),
                ("DELETE FROM core.roster_membership", ()),
                ("DELETE FROM core.roster_version", ()),
                ("UPDATE core.roster_version SET version=version+1, frozen_at=NULL, frozen_by=NULL", ()),
                ("UPDATE core.roster_version SET version=version+1, frozen_by=%s", (str(uuid4()),)),
                ("UPDATE audit.roster_event SET detail='{}'", ()),
                ("DELETE FROM audit.roster_event", ()),
                ("TRUNCATE audit.roster_event", ()),
            ):
                with self.subTest(statement=statement), self.assertRaises(
                        (self.driver.errors.CheckViolation, self.driver.errors.InsufficientPrivilege)), sql.transaction():
                    sql.execute(statement, args)
            self.assertEqual(sql.execute("SELECT frozen_by::text FROM core.roster_version").fetchone()[0],
                             self.auth.manager_id)
        self.assertEqual(self.committed(), before)

    def test_competing_updates(self):
        self.race("update")

    def test_update_versus_delete(self):
        self.race("delete")

    def test_update_versus_freeze(self):
        self.race("freeze")

    def test_competing_freezes(self):
        self.race("two_freezes")

    def race(self, case):
        auth, route = self.compose()
        key = str(uuid4())
        with http_server(self.route) as first, http_server(route) as second, ThreadPoolExecutor(2) as pool:
            def compete(left, right):
                barrier = Barrier(2)

                def run(endpoint, actor, request):
                    barrier.wait(timeout=5)
                    method, path, body, etag = request
                    return self.request(endpoint, method, path, body, actor=actor, etag=etag,
                                        key=key if etag is None else None)

                a = pool.submit(run, first, self.auth.actor, left)
                b = pool.submit(run, second, auth.actor, right)
                return a.result(timeout=16), b.result(timeout=16)

            create = ("POST", fixture.ROSTER_VERSIONS, {}, None)
            a, b = compete(create, create)
            self.assertEqual((a[0], b[0]), (201, 201))
            self.assertEqual(a[2]["id"], b[2]["id"])
            self.assertEqual(sum("idempotent-replayed" in r[1] for r in (a, b)), 1)
            path = "/api/v1/roster-versions/" + a[2]["id"]
            trainee = next(iter(fixture.TRAINEES))
            member, response = self.put(first, path, trainee, a[1]["etag"])
            etag = self.check(200, response)[0]["etag"]
            self.auth.step_up()
            auth.step_up()
            item = path + "/memberships/" + member
            update = ("PUT", item, {"trainee_in_program_id": trainee, "eligible": False}, etag)
            freeze = ("POST", path + "/freeze", fixture.FREEZE, etag)
            other = {"delete": ("DELETE", item, None, etag), "update": update}.get(case, freeze)
            results = compete(freeze if case == "two_freezes" else update, other)
            self.assertEqual(sum(r[0] in (200, 204) for r in results), 1)
            self.assertEqual(sum(r[0] == 412 for r in results), 1)
            versions, members, receipts, events = self.committed()
            self.assertEqual((len(versions), versions[0][1], receipts, len(events)), (1, 3, 1, 4))
            if versions[0][2]:
                self.assertEqual(members, [(member, True)])
            else:
                self.assertIn(members, ([], [(member, False)]))

    def test_update_and_delete_rollback_at_both_audit_boundaries(self):
        with http_server(self.route) as endpoint:
            path, etag, _ = self.draft(endpoint)
            trainee = next(iter(fixture.TRAINEES))
            member, response = self.put(endpoint, path, trainee, etag)
            etag = self.check(200, response)[0]["etag"]
            before = self.committed()
            for method in ("PUT", "DELETE"):
                body = {"trainee_in_program_id": trainee, "eligible": False} if method == "PUT" else None
                for failure in (patch.object(self.implementation._RosterTransaction, "append",
                                             side_effect=RuntimeError("synthetic")),
                                self.reject_success_audit("roster.membership_changed")):
                    with failure:
                        self.check(503, self.request(endpoint, method, path + "/memberships/" + member,
                                                     body, etag=etag))
                    self.assertEqual(self.committed(), before)
                    self.assertEqual(self.denial_reasons(), [])

    def test_current_session_and_replay_expiry(self):
        key = str(uuid4())
        with http_server(self.route) as endpoint:
            path, _, _ = self.draft(endpoint, key=key)
            before = self.committed()
            old = self.auth.actor
            self.auth.step_up()
            self.check(401, self.request(endpoint, "GET", path, actor=old))
            self.check(403, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {},
                                         key=key, actor=self.auth.trainer))
            self.auth.sessions.revoke_session(self.auth.actor.identifier)
            self.check(401, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key))
            self.auth.actor = self.auth.sign_in("manager")
            self.auth.now += self.route._replay_ttl
            self.check(409, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key))
            self.auth.now += timedelta(hours=24)
            self.check(401, self.request(endpoint, "GET", path))
            self.assertEqual(self.committed(), before)

    def test_audit_chain_detects_changed_missing_reordered_and_anchored_tail(self):
        with http_server(self.route) as endpoint:
            path, etag, _ = self.draft(endpoint)
            self.check(200, self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)[1])
        with self.connect() as sql:
            with sql.cursor(row_factory=self.implementation.dict_row) as cursor:
                rows = cursor.execute("""
                    SELECT seq, id::text, content, detail, prev_hash, event_hash
                    FROM audit.roster_event WHERE stream='success' ORDER BY seq
                """).fetchall()

        def verify(evidence, checkpoint=None):
            reader = unittest.mock.Mock()
            reader.execute.return_value = evidence
            tx = self.implementation._RosterTransaction(reader, False, self.replay_secret, lambda *_: checkpoint)
            return tx._head(fixture.TENANT, "success")

        head = verify(rows)
        self.assertEqual(head.seq, 2)
        for broken in (rows[::-1], rows[1:], [dict(rows[0], content="{}"), rows[1]],
                       [dict(rows[0], detail="{}"), rows[1]]):
            with self.assertRaises((ValueError, self.implementation._StorageUnavailable)):
                verify(broken)
        self.assertEqual(verify(rows[:-1]).seq, 1)
        with self.assertRaises(ValueError):
            verify(rows[:-1], head)

    def test_scoped_receipts_and_foreign_program(self):
        key, group, program, trainee = (str(uuid4()) for _ in range(4))
        with self.connect() as sql:
            sql.execute("INSERT INTO core.cohort_group VALUES (%s,%s,%s,%s)",
                        (fixture.TENANT, fixture.PROGRAM, fixture.COHORT, group))
            sql.execute("""
                INSERT INTO core.program (tenant_id,id,program_code,program_version)
                VALUES (%s,%s,'L2-OTHER','1')
            """, (fixture.TENANT, program))
            sql.execute("INSERT INTO core.trainee_in_program VALUES (%s,%s,%s,'L2-PSEUDO-OTHER')",
                        (fixture.TENANT, program, trainee))
        manager = self.auth.manager_id
        row = self.auth.assignment_rows[manager]
        with http_server(self.route) as endpoint:
            path, etag, original = self.draft(endpoint, key=key)
            self.check(422, self.put(endpoint, path, trainee, etag)[1])
            self.auth.assignment_rows[manager] = replace(row, group_id=group)
            self.check(404, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=key))
            other = fixture.ROSTER_VERSIONS.replace(fixture.GROUP, group)
            _, draft = self.check(201, self.request(endpoint, "POST", other, {}, key=key))
            self.assertNotEqual(draft["id"], original)
            self.auth.assignment_rows[manager] = row
            foreign = self.auth.sessions.current(self.auth.foreign.identifier)
            self.auth.assignment_rows[foreign.user_id] = replace(row, tenant_id=foreign.tenant_id,
                                                                 user_id=foreign.user_id)
            _, draft = self.check(201, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {},
                                                    actor=self.auth.foreign, key=key))
            self.assertNotEqual(draft["id"], original)
            self.check(404, self.request(endpoint, "GET", path, actor=self.auth.foreign))
            identity = self.auth.accounts[fixture.TENANT, manager]
            for changed in (replace(identity, auth_epoch=2), replace(identity, user_id=str(uuid4()))):
                self.auth.accounts[fixture.TENANT, changed.user_id] = changed
                self.auth.assignment_rows[changed.user_id] = replace(row, user_id=changed.user_id)
                with patch.object(self.auth.sessions, "_authenticate", return_value=changed):
                    actor = self.auth.sign_in("manager")
                self.check(409, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, actor=actor, key=key))
            self.assertEqual(self.committed()[2], 3)

    def test_freeze_expiry_while_waiting_for_roster_lock(self):
        with http_server(self.route) as endpoint, ThreadPoolExecutor(1) as pool:
            path, etag, roster_id = self.draft(endpoint)
            headers, _ = self.check(200, self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)[1])
            self.auth.step_up()
            before = self.committed()
            with self.connect() as locker:
                locker.execute("SELECT 1 FROM core.roster_version WHERE id=%s FOR UPDATE", (roster_id,))
                pending = pool.submit(self.request, endpoint, "POST", path + "/freeze",
                                      fixture.FREEZE, etag=headers["etag"])
                self.await_database_lock("%core.roster_version%FOR UPDATE%")
                self.auth.now += fixture.POLICY["reauthentication_window"]
            self.assertEqual(self.check(403, pending.result())[1]["code"], "reauth_required")
            self.assertEqual(self.committed(), before)

    def test_session_expires_during_provisional_audit(self):
        with http_server(self.route) as endpoint, ThreadPoolExecutor(1) as pool:
            path, etag, _ = self.draft(endpoint)
            before = self.committed()
            with self.pause_success_audit("roster.membership_changed"):
                pending = pool.submit(self.put, endpoint, path, next(iter(fixture.TRAINEES)), etag)
                self.await_database_lock("%INSERT INTO audit.roster_event%")
                self.auth.now += timedelta(hours=24)
            self.check(401, pending.result()[1])
            self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), [])

    def test_cursor_survives_recomposition_only_with_current_session_and_secret(self):
        with http_server(self.route) as endpoint:
            path, etag, _ = self.draft(endpoint)
            for trainee in list(fixture.TRAINEES)[:2]:
                etag = self.check(200, self.put(endpoint, path, trainee, etag)[1])[0]["etag"]
            listing = path + "/memberships?limit=1"
            first = self.check(200, self.request(endpoint, "GET", listing))[1]
            resume = listing + "&cursor=" + first["page"]["next_cursor"]
        _, rebuilt = self.compose(shared_auth=self.auth)
        with http_server(rebuilt) as endpoint:
            last = self.check(200, self.request(endpoint, "GET", resume))[1]
            self.assertNotEqual(first["data"], last["data"])
            self.assertFalse(last["page"]["has_more"])
        self.replay_secret = token_bytes(32)
        _, rotated = self.compose(shared_auth=self.auth)
        with http_server(rotated) as endpoint:
            self.check(400, self.request(endpoint, "GET", resume))
        self.replay_secret = b"short"
        with self.assertRaises(ValueError):
            self.compose(shared_auth=self.auth)

    def test_before_audit_failure_and_withdrawal_at_assignment_fence(self):
        tx = self.implementation._RosterTransaction

        @contextmanager
        def withdraw():
            with self.assignment_lock:
                self.auth.assignment_rows.pop(self.auth.manager_id)
                yield

        with http_server(self.route) as endpoint:
            with patch.object(tx, "append", side_effect=RuntimeError):
                self.check(503, self.request(endpoint, "POST", fixture.ROSTER_VERSIONS, {}, key=str(uuid4())))
            self.assertEqual(self.committed(), ([], [], 0, []))
            path, etag, _ = self.draft(endpoint)
            trainee = next(iter(fixture.TRAINEES))
            before = self.committed()
            with patch.object(tx, "append", side_effect=RuntimeError):
                self.check(503, self.put(endpoint, path, trainee, etag)[1])
            self.assertEqual(self.committed(), before)
            headers, _ = self.check(200, self.put(endpoint, path, trainee, etag)[1])
            self.auth.step_up()
            before = self.committed()
            with patch.object(tx, "append", side_effect=RuntimeError):
                self.check(503, self.request(endpoint, "POST", path + "/freeze", fixture.FREEZE,
                                             etag=headers["etag"]))
            with patch.object(self.route._store, "assignment_guard", withdraw):
                self.check(403, self.request(endpoint, "POST", path + "/freeze", fixture.FREEZE,
                                             etag=headers["etag"]))
            self.check(404, self.request(endpoint, "GET", path))
            self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), ["forbidden"])

    def test_expired_session_at_assignment_fence_preserves_401(self):
        @contextmanager
        def delayed():
            with self.assignment_lock:
                self.auth.now += timedelta(hours=24)
                yield

        with http_server(self.route) as endpoint:
            path, etag, _ = self.draft(endpoint)
            before = self.committed()
            with patch.object(self.route._store, "assignment_guard", delayed):
                self.check(401, self.put(endpoint, path, next(iter(fixture.TRAINEES)), etag)[1])
            self.assertEqual(self.committed(), before)
            self.assertEqual(self.denial_reasons(), [])
