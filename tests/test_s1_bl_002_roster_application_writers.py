"""Normal INT-001 application writers against the protected PR #26 transaction."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from json import dumps, loads
from os import getenv
from queue import Queue
from subprocess import PIPE, Popen, run
from sys import executable
from threading import Event
from time import monotonic, sleep
from uuid import uuid4
import unittest

from psycopg.rows import dict_row

from test_f05_04_session import ORIGIN, POLICY
from test_qisha_int001_authority import SYNTHETIC_LOGIN_PROOF
import test_f05_03_postgres as postgres
import test_s1_bl_002_roster_canonical as roster

from qisha.modules.m01.contracts import Role
from qisha.modules.m01.session import Identity, MfaOption, SessionPolicy
from qisha.modules.m02.governance_postgres import PostgresAccountStateHandler, PostgresGovernanceHandler
from qisha.modules.m03.cohort_staff_postgres import create_postgres_cohort_staff_handler


@unittest.skipUnless(getenv("QISHA_BL002_POSTGRES") == "1", "requires reconstructed INT-001 roster profile")
class RosterApplicationWriterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        roster.CanonicalRosterOrderingTests.setUpClass()

    @contextmanager
    def scenario(self):
        case = roster.CanonicalRosterOrderingTests()
        case.setUp()
        try:
            yield case, case.fixture
        finally:
            case.doCleanups()

    @staticmethod
    def sign_in(factory, proof, *, step_up=False):
        service = factory()
        pre = service.issue_pre_session()
        result = service.sign_in(pre_session_id=pre.identifier, handle="l2-user",
                                 password=SYNTHETIC_LOGIN_PROOF, proof=proof(pre))
        if result.status.value == "mfa_pending":
            result = service.complete_mfa(result.session.identifier, "l2-factor", proof(result.session))
        if step_up:
            result = service.reauthenticate(result.session.identifier, SYNTHETIC_LOGIN_PROOF,
                                            proof(result.session), factor_proof="l2-factor")
        if result.status.value != "active":
            raise AssertionError(result)
        return service, result.session

    @staticmethod
    def headers(proof, csrf, tag=None):
        return {"Cookie": f"__Host-qisha_session={proof}", "Origin": ORIGIN, "X-CSRF-Token": csrf,
                "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json",
                "Idempotency-Key": str(uuid4()), **({"If-Match": tag} if tag else {})}

    def manager(self, case, fixture):
        create, proof, _ = fixture.m01_runtime()
        service, issued = self.sign_in(create, proof)
        fixture.session_proof, fixture.csrf_proof = issued.identifier, issued.csrf_token
        return service, issued, proof

    def expert(self, fixture):
        expert = uuid4()
        with fixture.connect() as sql:
            sql.execute("INSERT INTO core.user_account (tenant_id,id,auth_epoch,active) VALUES (%s,%s,1,true)",
                        (fixture.tenant, expert))
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id,id,user_id,role,program_id,cohort_id,validity,
                    requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'ExpertApprover',%s,%s,tstzrange(clock_timestamp() - interval '1 minute',NULL),%s,%s,%s)
            """, (fixture.tenant, uuid4(), expert, fixture.program, fixture.cohort, fixture.requester, fixture.reviewer, uuid4()))
            sql.execute("""
                INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,'reviewer',tstzrange(clock_timestamp() - interval '1 minute',NULL))
            """, (fixture.tenant, uuid4(), expert, fixture.program, fixture.cohort))
            sql.execute("""
                INSERT INTO gov.independent_delegation (tenant_id,id,expert_id,delegated_by,scope_ref,
                    auth_epoch,validity,approval_ref,may_approve,may_revoke,may_decide_account,program_id,cohort_id)
                VALUES (%s,%s,%s,%s,%s,1,tstzrange(clock_timestamp() - interval '1 minute',
                    clock_timestamp() + interval '5 minutes'),%s,true,true,true,%s,%s)
            """, (fixture.tenant, uuid4(), expert, fixture.reviewer, fixture.cohort, uuid4(), fixture.program, fixture.cohort))
        create, proof, _ = fixture.m01_runtime(Identity(str(fixture.tenant), str(expert), Role.EXPERT_APPROVER, 1))
        _, issued = self.sign_in(create, proof, step_up=True)
        return issued

    def setup_writer(self, kind, case, fixture, held_transaction):
        policy = SessionPolicy(**{**POLICY, "mfa_option": MfaOption.TOTP})

        @contextmanager
        def ordinary(proof):
            with fixture.connect(postgres.APP) as sql:
                fixture.bind(sql)
                yield sql

        service, issued, proof = self.manager(case, fixture)
        if kind == "session":
            service.open_application = held_transaction
            def writer():
                self.assertEqual(service.logout(issued.identifier, proof(issued)), "revoked")
            return writer, 401, "SELECT app.int001_logout"
        if kind == "staff":
            handler = create_postgres_cohort_staff_handler(
                application_dsn=case.dsn, resolve_db_proof=lambda _: fixture.proofs[fixture.tenant],
                session_policy=policy, record_denial=lambda _: True, clock=lambda: datetime.now(UTC),
                cursor_key=b"l2-roster-staff-cursor-key" * 2,
            )
            transactions = handler._bound
            count = 0

            @contextmanager
            def hold_actual_write(db_proof):
                nonlocal count
                count += 1
                with (transactions(db_proof) if count == 1 else held_transaction(case.admin)) as sql:
                    yield sql

            handler._bound = hold_actual_write
            def writer():
                status, _, result = handler("POST", f"/api/v1/staff-assignments/{case.duty}/revoke",
                    self.headers(case.admin, case.admin_csrf, f'"{case.duty}:1"'), {"reason": {"code": "admin_revoke"}})
                self.assertEqual(status, 200, result)
            return writer, 404, "SELECT app.int001_revoke_staff"

        expert = self.expert(fixture)
        expert_headers = self.headers(expert.identifier, expert.csrf_token)
        admin_headers = self.headers(case.admin, case.admin_csrf)
        if kind == "account":
            with fixture.connect() as sql:
                sql.execute("UPDATE core.user_account SET program_id=%s,cohort_id=%s WHERE (tenant_id,id)=(%s,%s)",
                            (fixture.program, fixture.cohort, fixture.tenant, fixture.user))
            settings = dict(session_policy=policy, reason_codes={"security_hold"}, request_lifetime=timedelta(minutes=5))
            ordinary_handler = PostgresAccountStateHandler(open_application=ordinary, **settings)
            status, _, response = ordinary_handler("PATCH", f"/api/v1/users/{fixture.user}",
                {**admin_headers, "If-Match": f'"{fixture.user}:1"'},
                {"requested_transition": "suspend", "reason": {"code": "security_hold"}})
            self.assertEqual(status, 202, response)
            path = f"/api/v1/account-state-requests/{response['receipt_id']}"
            status, reviewer, detail = ordinary_handler("GET", path, expert_headers)
            self.assertEqual(status, 200, detail)
            handler = PostgresAccountStateHandler(open_application=held_transaction, **settings)
            def writer():
                status, _, result = handler("POST", f"{path}/decision", {**expert_headers, "If-Match": reviewer["ETag"]},
                    {"outcome": "approve", "reason": {"code": "security_hold"}})
                self.assertEqual(status, 200, result)
            return writer, 401, "SELECT app.int001_decide_account_state"

        settings = dict(session_policy=policy, cursor_key=b"l2-roster-governance-cursor-key" * 2, reason_codes={"in_scope"})
        ordinary_handler = PostgresGovernanceHandler(open_application=ordinary, **settings)
        with fixture.connect() as sql:
            now, = sql.execute("SELECT clock_timestamp()").fetchone()
            sql.execute("UPDATE gov.role_assignment SET revoked_at = clock_timestamp() WHERE (tenant_id,id)=(%s,%s)",
                        (fixture.tenant, fixture.role))
        end = (now.astimezone(UTC) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        status, request_headers, response = ordinary_handler("POST", "/api/v1/role-assignments", admin_headers, {
            "role": "TrainingManager", "subject_user_id": str(fixture.user), "scope_level": "S",
            "scope": {"program_id": str(fixture.program), "cohort_id": str(fixture.cohort)},
            "valid_to": end, "reason": {"code": "in_scope"},
        })
        self.assertEqual(status, 201, response)
        path = f"/api/v1/role-assignments/{response['id']}"
        status, approved, response = ordinary_handler("POST", f"{path}/approve",
            {**expert_headers, "If-Match": request_headers["ETag"]}, {"reason": {"code": "in_scope"}})
        self.assertEqual(status, 200, response)
        self.manager(case, fixture)
        handler = PostgresGovernanceHandler(open_application=held_transaction, **settings)
        def writer():
            status, _, result = handler("POST", f"{path}/revoke", {**expert_headers, "If-Match": approved["ETag"]},
                {"reason": {"code": "in_scope"}})
            self.assertEqual(status, 200, result)
        return writer, 401, "SELECT app.int001_authority_decide"

    def await_block(self, fixture, pattern, *, blocked_by=None):
        deadline = monotonic() + 6
        with fixture.connect() as observer:
            observer.autocommit = True
            while monotonic() < deadline:
                found, = observer.execute("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE pid <> pg_backend_pid()
                        AND query LIKE %s AND (CASE WHEN %s::integer IS NULL THEN cardinality(pg_blocking_pids(pid)) > 0
                                                   ELSE %s::integer = ANY(pg_blocking_pids(pid)) END))
                """, (pattern, blocked_by, blocked_by)).fetchone()
                if found:
                    return
                sleep(0.02)
        self.fail("The normal application writer or reader did not wait on PostgreSQL")

    def verify_order(self, kind, writer_first):
        with self.scenario() as (case, fixture):
            writer_held, roster_held, release = Queue(maxsize=1), Event(), Event()

            @contextmanager
            def held_transaction(proof):
                with fixture.connect(postgres.APP) as sql:
                    fixture.bind(sql)
                    sql.row_factory = dict_row
                    yield sql
                    if writer_first:
                        writer_held.put(sql.info.backend_pid)
                        if not release.wait(8):
                            raise TimeoutError("Test did not release writer")

            writer, denied_status, writer_query = self.setup_writer(kind, case, fixture, held_transaction)

            def checkpoint(tenant, stream):
                if not writer_first and stream == "success" and not roster_held.is_set():
                    roster_held.set()
                    if not release.wait(8):
                        raise TimeoutError("Test did not release roster")

            with roster.http_server(case.handler(checkpoint)) as endpoint, ThreadPoolExecutor(max_workers=2) as pool:
                try:
                    if writer_first:
                        pending_writer = pool.submit(writer)
                        holder = writer_held.get(timeout=6)
                        pending_roster = pool.submit(case.create, endpoint)
                        self.await_block(fixture, "SELECT * FROM app.lock_int001_session%", blocked_by=holder)
                    else:
                        pending_roster = pool.submit(case.create, endpoint)
                        self.assertTrue(roster_held.wait(6))
                        pending_writer = pool.submit(writer)
                        self.await_block(fixture, writer_query + "%")
                    self.assertFalse(pending_roster.done())
                    self.assertFalse(pending_writer.done())
                finally:
                    release.set()
                status, response = pending_roster.result(timeout=8)
                self.assertEqual(status, denied_status if writer_first else 201, response)
                pending_writer.result(timeout=8)
                status, response = case.create(endpoint)
                self.assertEqual(status, denied_status, response)
            case.assert_effects(0 if writer_first else 1)

    def test_normal_session_logout_orders_with_roster_publication(self):
        for writer_first in (True, False):
            with self.subTest(writer_first=writer_first):
                self.verify_order("session", writer_first)

    def test_normal_account_suspension_orders_with_roster_publication(self):
        for writer_first in (True, False):
            with self.subTest(writer_first=writer_first):
                self.verify_order("account", writer_first)

    def test_normal_role_revocation_orders_with_roster_publication(self):
        for writer_first in (True, False):
            with self.subTest(writer_first=writer_first):
                self.verify_order("role", writer_first)

    def test_normal_staff_revocation_orders_with_roster_publication(self):
        for writer_first in (True, False):
            with self.subTest(writer_first=writer_first):
                self.verify_order("staff", writer_first)

    def test_restarted_m01_process_observes_and_revokes_the_same_session(self):
        source = '''
from contextlib import contextmanager
from json import loads, dumps
from sys import stdin
import psycopg
from test_f05_04_session import POLICY, ORIGIN
from qisha.modules.m01.contracts import RequestProof
from qisha.modules.m01.session import SessionPolicy
from qisha.modules.m01.session_postgres import PostgresSessionService
dsn, db_proof, token, csrf, operation = loads(stdin.readline())
@contextmanager
def app(_):
    with psycopg.connect(dsn, options="-c statement_timeout=12000") as sql:
        sql.execute("SELECT app.bind_session(%s)", (db_proof,))
        yield sql
def unused(*args):
    raise AssertionError("Unexpected credential callback")
service = PostgresSessionService(policy=SessionPolicy(**POLICY), open_application=app,
    open_credential=unused, authenticate=unused, reauthenticate_identity=unused, verify_factor=unused)
if operation == "current":
    actor = service.current(token, allow_scoped=True)
    print(dumps(actor.user_id if actor else None))
else:
    print(dumps(service.logout(token, RequestProof(csrf, ORIGIN, None, "same-origin"))))
'''
        with self.scenario() as (case, fixture):
            _, session, _ = self.manager(case, fixture)
            command = [executable, "-B", "-c", "import sys; sys.path.insert(0, 'tests')\n" + source]
            public = (case.dsn, fixture.proofs[fixture.tenant], session.identifier, session.csrf_token)
            checked = run(command, input=dumps((*public, "current")), capture_output=True, text=True, timeout=12)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(loads(checked.stdout), str(fixture.user))
            reached, release = Event(), Event()

            def checkpoint(tenant, stream):
                if stream == "success" and not reached.is_set():
                    reached.set()
                    if not release.wait(9):
                        raise TimeoutError("Test did not release the roster mutation")

            with roster.http_server(case.handler(checkpoint)) as endpoint, ThreadPoolExecutor(max_workers=1) as pool:
                publishing = pool.submit(case.create, endpoint)
                self.assertTrue(reached.wait(5))
                with Popen(command, stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True) as writer:
                    try:
                        writer.stdin.write(dumps((*public, "logout")) + "\n")
                        writer.stdin.flush()
                        self.await_block(fixture, "SELECT app.int001_logout%")
                        self.assertIsNone(writer.poll())
                    finally:
                        release.set()
                    stdout, errors = writer.communicate(timeout=10)
                    self.assertEqual(writer.returncode, 0, errors)
                    self.assertEqual(loads(stdout), "revoked")
                status, result = publishing.result(timeout=8)
                self.assertEqual(status, 201, result)
                self.assertEqual(case.create(endpoint)[0], 401)
            case.assert_effects(1)
            checked = run(command, input=dumps((*public, "current")), capture_output=True, text=True, timeout=12)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIsNone(loads(checked.stdout))
