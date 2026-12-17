"""Disposable PR #26 integration with INT-001's durable authority boundary."""

from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from http.client import HTTPConnection
from json import dumps, loads
from os import getenv
from secrets import token_bytes
from subprocess import PIPE, Popen
from sys import executable
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4
import unittest

from psycopg import Cursor, OperationalError
from psycopg.rows import dict_row

import test_f05_03_postgres as postgres
import test_qisha_int001_authority as authority_tests
from test_f05_04_session import ORIGIN, POLICY
from test_s1_bl_002_roster_postgres import http_server

from qisha.modules.m01.session import SessionPolicy
from qisha.composition import create_postgres_roster_profile
from qisha.modules.m03 import roster_postgres


@unittest.skipUnless(getenv("QISHA_BL002_POSTGRES") == "1", "requires reconstructed INT-001 roster profile")
class CanonicalRosterOrderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        authority_tests.AuthorityFoundationTests.setUpClass()

    def setUp(self):
        self.fixture = authority_tests.AuthorityFoundationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        fixture = self.fixture
        self.dsn = f"host=127.0.0.1 port={fixture.port} dbname={postgres.DATABASE} user={postgres.APP} connect_timeout=5"
        self.path = f"/api/v1/groups/{fixture.group}/roster-versions"
        self.admin, self.admin_csrf, starts = fixture.org_admin_session()
        with fixture.connect(postgres.APP) as sql:
            fixture.bind(sql)
            result = fixture.create_duty(sql, self.admin, self.admin_csrf, starts, uuid4(), group=fixture.group)
            self.duty = result["row"]["id"]

    @contextmanager
    def preflight(self, proof):
        with self.fixture.connect(postgres.APP) as sql:
            self.fixture.bind(sql)
            sql.row_factory = dict_row
            yield sql

    def handler(self, checkpoint=None, *, open_application=None):
        return create_postgres_roster_profile(application_dsn=self.dsn,
            open_application=open_application if open_application is not None else self.preflight,
            resolve_db_proof=lambda _: self.fixture.proofs[self.fixture.tenant],
            session_policy=SessionPolicy(**POLICY), record_event=lambda _: True,
            replay_secret=token_bytes(32), checkpoint=checkpoint,
        )

    def headers(self):
        return {
            "Cookie": f"__Host-qisha_session={self.fixture.session_proof}", "Origin": ORIGIN,
            "X-CSRF-Token": self.fixture.csrf_proof, "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/json", "Idempotency-Key": str(uuid4()),
            "Accept-Language": "en",
        }

    def request(self, endpoint, method, headers, body=None):
        connection = HTTPConnection(*endpoint, timeout=16)
        try:
            connection.request(method, self.path, body, headers)
            with connection.getresponse() as response:
                return response.status, dict(response.getheaders()), loads(response.read())
        finally:
            connection.close()

    def create(self, endpoint, key=None):
        headers = self.headers()
        if key is not None:
            headers["Idempotency-Key"] = key
        status, _, body = self.request(endpoint, "POST", headers, "{}")
        return status, body

    def test_authentication_storage_failures_return_sanitized_http_503(self):
        marker = "L2-INTERNAL-DATABASE-DIAGNOSTIC"
        execute = Cursor.execute

        def fail_to_open(_):
            raise OperationalError(marker)

        def fail_query(prefix):
            def injected(cursor, query, *args, **kwargs):
                if isinstance(query, str) and query.startswith(prefix):
                    raise OperationalError(marker)
                return execute(cursor, query, *args, **kwargs)
            return injected

        for method, body, prefix in (
            ("GET", None, "SELECT * FROM app.lock_int001_session"),
            ("POST", "{}", "SELECT app.int001_csrf_valid"),
        ):
            for phase in ("connection", "query"):
                with self.subTest(method=method, phase=phase):
                    route = self.handler(open_application=fail_to_open if phase == "connection" else None)
                    with http_server(route) as endpoint, patch.object(
                        Cursor, "execute", fail_query(prefix) if phase == "query" else execute,
                    ):
                        status, headers, problem = self.request(endpoint, method, self.headers(), body)
                    self.assertEqual(status, 503)
                    self.assertEqual(headers["Content-Type"], "application/problem+json")
                    self.assertEqual(headers["Cache-Control"], "no-store")
                    request_id = problem["request_id"]
                    self.assertEqual(str(UUID(request_id)), request_id)
                    self.assertEqual(problem, {"type": "urn:qisha:problem:unavailable", "code": "unavailable",
                        "status": 503, "title": "Service unavailable", "request_id": request_id})
                    self.assertNotIn(marker, repr((headers, problem)))
                    self.assert_effects(0)

    def test_authentication_propagates_cancellation(self):
        for error in (CancelledError, AsyncCancelledError):
            def cancel(_):
                raise error()

            route = self.handler(open_application=cancel)
            for method, body in (("GET", None), ("POST", {})):
                with self.subTest(method=method, cancellation=error), self.assertRaises(error):
                    route(method, self.path, self.headers(), body)
        self.assert_effects(0)

    def test_authentication_preserves_denials_and_authorized_http(self):
        with http_server(self.handler()) as endpoint:
            for method, body in (("GET", None), ("POST", "{}")):
                status, _, problem = self.request(endpoint, method, {**self.headers(), "Cookie": ""}, body)
                self.assertEqual((status, problem["code"]), (401, "unauthenticated"))
            status, _, problem = self.request(endpoint, "POST", {**self.headers(), "X-CSRF-Token": ""}, "{}")
            self.assertEqual((status, problem["code"]), (403, "csrf_rejected"))
            self.assert_effects(0)
            self.assertEqual(self.request(endpoint, "GET", self.headers())[0], 200)
            status, roster = self.create(endpoint)
            self.assertEqual(status, 201)
            status, _, listing = self.request(endpoint, "GET", self.headers())
            self.assertEqual((status, [item["id"] for item in listing["data"]]), (200, [roster["id"]]))
            self.assert_effects(1)

    def revoke(self, sql):
        self.fixture.bind(sql)
        return sql.execute("SELECT app.int001_revoke_staff(%s, %s, %s, 1, 'admin_revoke', %s)",
                           (self.admin, self.admin_csrf, self.duty, uuid4())).fetchone()[0]

    def assert_effects(self, expected):
        with self.fixture.connect() as sql:
            counts = tuple(sql.execute(query, (self.fixture.tenant,)).fetchone()[0] for query in (
                "SELECT count(*) FROM core.roster_version WHERE tenant_id = %s",
                "SELECT count(*) FROM core.roster_replay WHERE tenant_id = %s",
                "SELECT count(*) FROM audit.roster_event WHERE tenant_id = %s AND stream = 'success'",
            ))
            self.assertEqual(counts, (expected,) * 3)

    def wait_for_reader(self, writer):
        deadline = monotonic() + 5
        with self.fixture.connect() as observer:
            observer.autocommit = True
            while monotonic() < deadline:
                blocked = observer.execute("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid)))
                """, (writer.info.backend_pid,)).fetchone()[0]
                if blocked:
                    return
                sleep(0.02)
        self.fail("Roster request did not reach the PostgreSQL tenant fence")

    def test_revocation_first_denies_publication_without_effects(self):
        with http_server(self.handler()) as endpoint, self.fixture.connect(postgres.APP) as writer:
            self.assertIsNotNone(self.revoke(writer)["row"]["revoked_at"])
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.create, endpoint)
                try:
                    self.wait_for_reader(writer)
                    self.assertFalse(pending.done())
                finally:
                    writer.commit()
                status, body = pending.result(timeout=8)
                self.assertEqual(status, 404, body)
                self.assertEqual(body["code"], "not_found")
            self.assert_effects(0)

    def test_mutation_first_holds_cross_process_revocation_until_commit(self):
        reached, release = Event(), Event()

        def checkpoint(tenant, stream):
            if stream == "success" and not reached.is_set():
                reached.set()
                if not release.wait(8):
                    raise TimeoutError

        child_source = '''
import json, sys, uuid, psycopg
dsn, tenant_proof, session, csrf, assignment = json.loads(sys.stdin.readline())
with psycopg.connect(dsn, options="-c statement_timeout=12000") as sql:
    sql.execute("SELECT app.bind_session(%s)", (tenant_proof,))
    print(sql.info.backend_pid, flush=True)
    result = sql.execute("SELECT app.int001_revoke_staff(%s,%s,%s,1,'admin_revoke',%s)",
                         (session, csrf, assignment, uuid.uuid4())).fetchone()[0]
print(json.dumps(result), flush=True)
'''
        with http_server(self.handler(checkpoint)) as endpoint, ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.create, endpoint)
            self.assertTrue(reached.wait(5))
            with Popen([executable, "-B", "-c", child_source], stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True) as child:
                try:
                    child.stdin.write(dumps((self.dsn, self.fixture.proofs[self.fixture.tenant], self.admin,
                                           self.admin_csrf, self.duty)) + "\n")
                    child.stdin.flush()
                    pid = int(child.stdout.readline())
                    deadline = monotonic() + 4
                    with self.fixture.connect() as observer:
                        while monotonic() < deadline:
                            if observer.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", (pid,)).fetchone()[0]:
                                self.assertIsNone(child.poll())
                                break
                            sleep(0.02)
                        else:
                            self.fail("Independent revocation process never blocked on the PostgreSQL fence")
                finally:
                    release.set()
                self.assertEqual(child.wait(timeout=8), 0, child.stderr.read())
                self.assertIsNotNone(loads(child.stdout.readline())["row"]["revoked_at"])
            status, body = pending.result(timeout=8)
            self.assertEqual(status, 201, body)
            status, body = self.create(endpoint)
            self.assertEqual(status, 404, body)
            self.assertEqual(body["code"], "not_found")
            self.assert_effects(1)

    def test_duty_expiry_during_real_fence_wait_denies_publication(self):
        with self.fixture.connect() as sql:
            expiry = sql.execute("""
                UPDATE core.staff_assignment SET validity = tstzrange(lower(validity), clock_timestamp() + interval '8 seconds')
                WHERE (tenant_id, id) = (%s, %s) RETURNING upper(validity)
            """, (self.fixture.tenant, self.duty)).fetchone()[0]
        with http_server(self.handler()) as endpoint, self.fixture.connect() as writer:
            writer.execute("SELECT 1 FROM int001_private.authority_fence WHERE tenant_id = %s FOR UPDATE",
                           (self.fixture.tenant,))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.create, endpoint)
                try:
                    self.wait_for_reader(writer)
                    now = writer.execute("SELECT clock_timestamp()").fetchone()[0]
                    self.assertLess(now, expiry)
                    sleep((expiry - now + timedelta(milliseconds=50)).total_seconds())
                finally:
                    writer.commit()
                status, body = pending.result(timeout=8)
                self.assertEqual(status, 404, body)
        self.assert_effects(0)

    def test_audit_failure_rolls_back_all_canonical_roster_effects(self):
        with self.fixture.connect() as sql:
            sql.execute("""
                CREATE FUNCTION audit.reject_roster_int001_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'Synthetic M12 persistence failure'; END;
                $$;
            """)
            sql.execute("""
                CREATE TRIGGER reject_roster_int001_fixture BEFORE INSERT ON audit.roster_event
                    FOR EACH ROW EXECUTE FUNCTION audit.reject_roster_int001_fixture();
            """)
        try:
            with http_server(self.handler()) as endpoint:
                status, body = self.create(endpoint)
                self.assertEqual(status, 503, body)
            self.assert_effects(0)
        finally:
            with self.fixture.connect() as sql:
                sql.execute("DROP TRIGGER reject_roster_int001_fixture ON audit.roster_event")
                sql.execute("DROP FUNCTION audit.reject_roster_int001_fixture()")

    def test_commit_acknowledgement_is_reconciled_without_duplicate_success(self):
        transaction = roster_postgres._transaction

        @contextmanager
        def lost_acknowledgement(sql):
            with transaction(sql):
                yield
            raise self.fixture.driver.OperationalError("Synthetic lost acknowledgement after COMMIT")

        with http_server(self.handler()) as endpoint:
            with patch.object(roster_postgres, "_transaction", lost_acknowledgement):
                status, body = self.create(endpoint)
                self.assertEqual(status, 201, body)
        self.assert_effects(1)
        with self.fixture.connect() as sql:
            self.assertEqual(sql.execute("SELECT count(*) FROM audit.roster_event WHERE tenant_id = %s AND stream = 'denial'",
                                         (self.fixture.tenant,)).fetchone()[0], 0)
