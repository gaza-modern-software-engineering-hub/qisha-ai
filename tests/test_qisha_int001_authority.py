"""Durable L2 authority and lock ordering on a verified PostgreSQL cluster."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from os import getenv
from queue import Queue
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4
from wsgiref.simple_server import make_server
import http.client
import json
import unittest

import test_f05_03_postgres as postgres

SYNTHETIC_LOGIN_PROOF = "l2-password"


@unittest.skipUnless(getenv("QISHA_INT001_POSTGRES") == "1", "requires the disposable INT-001 profile")
class AuthorityFoundationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        postgres.PostgresIsolationTests.setUpClass()
        cls.driver = psycopg
        cls.port = postgres.PostgresIsolationTests.port

    def connect(self, role=postgres.ADMIN):
        return self.driver.connect(host="127.0.0.1", port=self.port, dbname=postgres.DATABASE,
                                   user=role, connect_timeout=5, options="-c statement_timeout=12000")

    def setUp(self):
        self.addCleanup(self.reset_fixture)
        self.tenant, self.foreign, self.user, self.reviewer, self.requester = (uuid4() for _ in range(5))
        self.program, self.cohort, self.group, self.other_group = (uuid4() for _ in range(4))
        self.session, self.role = uuid4(), uuid4()
        self.proofs = {tenant: str(uuid4()) for tenant in (self.tenant, self.foreign)}
        self.session_proof = str(uuid4())
        self.csrf_proof = str(uuid4())
        with self.connect() as sql:
            for tenant in (self.tenant, self.foreign):
                sql.execute("INSERT INTO core.tenant VALUES (%s, 'Authority fixture', 'L2 SYNTHETIC')", (tenant,))
                sql.execute("""
                    INSERT INTO core.program (tenant_id, id, title_ar, title_en, status, program_code, program_version)
                    VALUES (%s, %s, 'برنامج', 'Program', 'active', 'L2-AUTHORITY', '1')
                """, (tenant, self.program))
                sql.execute("""
                    INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
                    VALUES (%s, %s, %s, 'L2-AUTHORITY', '[2030-01-01,2030-02-01)')
                """, (tenant, self.cohort, self.program))
                for group in (self.group, self.other_group):
                    sql.execute("INSERT INTO core.cohort_group VALUES (%s, %s, %s, %s)",
                                (tenant, self.program, self.cohort, group))
                for subject in (self.user, self.reviewer, self.requester):
                    sql.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (tenant, subject))
                sql.execute("""
                    INSERT INTO f05_03_private.session_grant
                    VALUES (%s, %s, 'qisha_app', clock_timestamp() + interval '2 minutes', NULL)
                """, (sha256(self.proofs[tenant].encode()).digest(), tenant))
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id,
                    cohort_id, group_id, validity, requested_by, approved_by, audit_ref)
                VALUES (%s, %s, %s, 'TrainingManager', %s, %s, %s,
                    tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)
            """, (self.tenant, self.role, self.user, self.program, self.cohort, self.group,
                  self.requester, self.reviewer, uuid4()))
            sql.execute("""
                INSERT INTO core.session (tenant_id, id, user_id, role_assignment_id, token_sha256, csrf_sha256,
                    auth_epoch, idle_expires_at, absolute_expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, 1, clock_timestamp() + interval '1 minute',
                    clock_timestamp() + interval '2 minutes')
            """, (self.tenant, self.session, self.user, self.role, sha256(self.session_proof.encode()).digest(),
                  sha256(self.csrf_proof.encode()).digest()))

    def reset_fixture(self):
        with self.connect() as sql:
            sql.execute("SELECT f05_03_test.reset_fixture()")

    def m01_runtime(self, verified_identity=None, tenant=None):
        from test_f05_04_session import ORIGIN, POLICY

        from qisha.modules.m01.contracts import RequestProof, Role
        from qisha.modules.m01.session import Identity, MfaOption, SessionPolicy
        from qisha.modules.m01.session_postgres import PostgresSessionService

        tenant = tenant or self.tenant
        broker_proof = str(uuid4())
        with self.connect() as sql:
            sql.execute("""
                INSERT INTO f05_03_private.session_grant
                VALUES (%s, %s, 'qisha_int001_m01', clock_timestamp() + interval '2 minutes', NULL)
            """, (sha256(broker_proof.encode()).digest(), tenant))

        @contextmanager
        def open_credential():
            with self.connect("qisha_int001_m01") as sql:
                sql.execute("SELECT app.bind_session(%s)", (broker_proof,))
                yield sql

        @contextmanager
        def open_application(identifier):
            with self.connect(postgres.APP) as sql:
                self.bind(sql, tenant)
                yield sql

        policy = SessionPolicy(**{**POLICY, "mfa_option": MfaOption.TOTP})
        identity = verified_identity or Identity(str(self.tenant), str(self.user), Role.TRAINING_MANAGER, 1)

        def create_service():
            return PostgresSessionService(
                policy=policy, open_application=open_application, open_credential=open_credential,
                authenticate=lambda handle, password: identity if (handle, password) == ("l2-user", SYNTHETIC_LOGIN_PROOF) else None,
                reauthenticate_identity=lambda actor, password: actor.user_id == identity.user_id and password == SYNTHETIC_LOGIN_PROOF,
                verify_factor=lambda actor, option, proof: proof == "l2-factor",
            )

        def proof(issued):
            return RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

        return create_service, proof, identity

    def test_m01_sign_in_mfa_role_switch_and_logout_use_durable_records(self):
        from qisha.modules.m01.contracts import Role
        from qisha.modules.m01.session import SessionStatus

        factory, proof, identity = self.m01_runtime()
        with self.connect() as sql:
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id,
                    cohort_id, group_id, validity, requested_by, approved_by, audit_ref)
                VALUES (%s, %s, %s, 'Trainer', %s, %s, %s,
                    tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)
            """, (self.tenant, uuid4(), self.user, self.program, self.cohort, self.group, self.requester, self.reviewer, uuid4()))
        marker = "synthetic-invalid-auth-material"
        bad_pre = factory().issue_pre_session()
        bad_login = factory().sign_in(pre_session_id=bad_pre.identifier, handle="l2-user",
                                      password=marker, proof=proof(bad_pre))
        self.assertEqual(bad_login.reason_code.value, "invalid_credentials")
        pre = factory().issue_pre_session()
        login = factory().sign_in(pre_session_id=pre.identifier, handle="l2-user", password=SYNTHETIC_LOGIN_PROOF, proof=proof(pre))
        self.assertIs(login.status, SessionStatus.MFA_PENDING)
        self.assertIsNone(factory().current(login.session.identifier, allow_scoped=True))
        self.assertIs(factory().sign_in(pre_session_id=pre.identifier, handle="l2-user", password=SYNTHETIC_LOGIN_PROOF,
                                      proof=proof(pre)).status, SessionStatus.UNAUTHENTICATED)
        self.assertEqual(factory().complete_mfa(login.session.identifier, marker,
                                               proof(login.session)).reason_code.value, "mfa_rejected")
        active = factory().complete_mfa(login.session.identifier, "l2-factor", proof(login.session))
        self.assertIs(active.status, SessionStatus.ACTIVE)
        current = factory().current(active.session.identifier, allow_scoped=True)
        self.assertEqual(current, identity)
        self.assertIsNone(factory().current(login.session.identifier, allow_scoped=True))
        trainer = factory().switch_role(active.session.identifier, Role.TRAINER, proof(active.session))
        self.assertIs(trainer.status, SessionStatus.ACTIVE)
        self.assertIsNone(factory().current(active.session.identifier, allow_scoped=True))
        self.assertIs(factory().switch_role(trainer.session.identifier, Role.TRAINING_MANAGER, proof(trainer.session)).status,
                      SessionStatus.REAUTH_REQUIRED)
        self.assertEqual(factory().reauthenticate(trainer.session.identifier, marker,
                                                 proof(trainer.session)).reason_code.value, "reauth_rejected")
        with self.subTest(finding="REV28-04"), self.connect() as sql:
            failures = sql.execute(
                "SELECT event_type, reason_code, subject_id, to_jsonb(e)::text FROM audit.authentication_failure_event AS e "
                "WHERE tenant_id=%s ORDER BY occurred_at", (self.tenant,)).fetchall()
            self.assertEqual([(kind, reason) for kind, reason, _, _ in failures], [
                ("auth.login.failed", "invalid_credentials"), ("auth.login.failed", "pre_session_invalid"),
                ("auth.mfa.failed", "mfa_rejected"), ("auth.reauth.failed", "reauth_rejected"),
            ])
            self.assertEqual([subject for _, _, subject, _ in failures], [None, None, self.user, self.user])
            for _, _, _, payload in failures:
                for private in (marker, SYNTHETIC_LOGIN_PROOF, login.session.identifier, login.session.csrf_token):
                    self.assertNotIn(private, payload)
        stepped = factory().reauthenticate(trainer.session.identifier, SYNTHETIC_LOGIN_PROOF, proof(trainer.session), factor_proof="l2-factor")
        self.assertIs(stepped.status, SessionStatus.ACTIVE)
        manager = factory().switch_role(stepped.session.identifier, Role.TRAINING_MANAGER, proof(stepped.session))
        self.assertIs(manager.status, SessionStatus.ACTIVE)
        self.assertEqual(factory().current(manager.session.identifier, allow_scoped=True), identity)
        self.assertEqual(factory().logout(manager.session.identifier, proof(manager.session)), "revoked")
        self.assertIsNone(factory().current(manager.session.identifier, allow_scoped=True))
        with self.connect() as sql:
            actions = sql.execute("SELECT action FROM audit.session_authority_event WHERE tenant_id = %s ORDER BY occurred_at",
                                  (self.tenant,)).fetchall()
        self.assertEqual(actions, [("sign_in",), ("complete_mfa",), ("role_switch",), ("reauthenticate",),
                                   ("role_switch",), ("logout",)])

        # Capture both exact bindings and retire each independently.
        second_role = uuid4()
        with self.connect() as sql:
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id,id,user_id,role,program_id,cohort_id,group_id,
                    validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'TrainingManager',%s,%s,%s,
                    tstzrange(clock_timestamp() - interval '1 minute',NULL),%s,%s,%s)
            """, (self.tenant, second_role, self.user, self.program, self.cohort, self.other_group,
                  self.requester, self.reviewer, uuid4()))
        pre = factory().issue_pre_session()
        ambiguous = factory().sign_in(pre_session_id=pre.identifier, handle="l2-user", password=SYNTHETIC_LOGIN_PROOF,
                                     proof=proof(pre))
        self.assertIs(ambiguous.status, SessionStatus.MFA_PENDING)
        multiple = factory().complete_mfa(ambiguous.session.identifier, "l2-factor", proof(ambiguous.session))
        self.assertIs(multiple.status, SessionStatus.ACTIVE)
        from qisha.modules.m01.authority_postgres import lock_current_session

        def bindings():
            with self.connect(postgres.APP) as sql:
                self.bind(sql)
                return lock_current_session(sql, multiple.session.identifier)

        current = bindings()
        self.assertEqual({ref for ref, _ in current.bindings}, {str(self.role), str(second_role)})
        self.assertTrue(current.covers((str(self.program), str(self.cohort), str(self.group))))
        self.assertTrue(current.covers((str(self.program), str(self.cohort), str(self.other_group))))
        self.assertFalse(current.covers((str(self.program), str(self.cohort), str(uuid4()))))
        self.assertFalse(current.covers((str(self.program), str(self.cohort), None)))
        with self.connect() as sql:
            sql.execute("UPDATE gov.role_assignment SET revoked_at=clock_timestamp() WHERE (tenant_id,id)=(%s,%s)",
                        (self.tenant, self.role))
        current = bindings()
        self.assertEqual(len(current.bindings), 1)
        self.assertFalse(current.covers((str(self.program), str(self.cohort), str(self.group))))
        self.assertTrue(current.covers((str(self.program), str(self.cohort), str(self.other_group))))
        with self.connect() as sql:
            sql.execute("""
                UPDATE gov.role_assignment SET validity = tstzrange(lower(validity),clock_timestamp() - interval '1 second')
                    WHERE (tenant_id,id)=(%s,%s)
            """, (self.tenant, second_role))
        self.assertIsNone(bindings())

    def test_m01_account_writer_blocks_then_invalidates_and_cannot_cross_tenants(self):
        factory, proof, identity = self.m01_runtime()
        service = factory()
        epoch = {"tenant_id": identity.tenant_id, "user_id": identity.user_id, "expected_epoch": identity.auth_epoch,
                 "remains_active": False, "decision_reference": str(uuid4())}
        self.assertFalse(service.invalidate_account(**{**epoch, "tenant_id": str(self.foreign)}))
        with self.connect(postgres.APP) as sql:
            self.bind(sql)
            with self.assertRaises(self.driver.errors.InsufficientPrivilege), sql.transaction():
                sql.execute("SELECT app.int001_m01_invalidate_account(%s,%s,1,false,%s)", (self.tenant, self.user, uuid4()))
            self.assertIsNotNone(self.authority(sql))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(service.invalidate_account, **epoch)
                try:
                    self.assert_m01_writer_waits(sql.info.backend_pid)
                    self.assertFalse(pending.done())
                finally:
                    sql.commit()
                self.assertTrue(pending.result(timeout=5))
        self.assertIsNone(factory().current(self.session_proof, allow_scoped=True))
        pre = service.issue_pre_session()
        result = service.sign_in(pre_session_id=pre.identifier, handle="l2-user", password=SYNTHETIC_LOGIN_PROOF, proof=proof(pre))
        self.assertEqual(result.reason_code.value, "invalid_credentials")
        with self.connect() as sql:
            self.assertEqual(sql.execute("SELECT active, auth_epoch FROM core.user_account WHERE (tenant_id,id) = (%s,%s)",
                                         (self.tenant, self.user)).fetchone(), (False, 2))

    def assert_m01_writer_waits(self, holder_pid):
        deadline = monotonic() + 4
        with self.connect() as observer:
            observer.autocommit = True
            while monotonic() < deadline:
                if observer.execute("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE usename = 'qisha_int001_m01'
                        AND %s = ANY(pg_blocking_pids(pid)))
                """, (holder_pid,)).fetchone()[0]:
                    return
                sleep(0.02)
        self.fail("The M01 credential writer did not join the PostgreSQL fence")

    def test_normal_m02_role_and_grant_routes_approve_and_revoke_canonical_records(self):
        from datetime import UTC, datetime

        from test_f05_04_session import ORIGIN, POLICY

        from qisha.composition import create_postgres_authority_profile
        from qisha.modules.m01.contracts import Role
        from qisha.modules.m01.session import Identity, MfaOption, SessionPolicy
        from qisha.modules.m02.governance_postgres import PostgresAccountStateHandler, PostgresGovernanceHandler, current_grant

        admin, admin_csrf, starts = self.org_admin_session()
        expert, delegation = uuid4(), uuid4()
        with self.connect() as sql:
            sql.execute("INSERT INTO core.user_account VALUES (%s,%s,1,true)", (self.tenant, expert))
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'ExpertApprover',%s,%s,tstzrange(%s,NULL),%s,%s,%s)
            """, (self.tenant, uuid4(), expert, self.program, self.cohort, starts, self.requester, self.reviewer, uuid4()))
            sql.execute("""
                INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,'reviewer',tstzrange(%s,NULL))
            """, (self.tenant, uuid4(), expert, self.program, self.cohort, starts))
            sql.execute("""
                INSERT INTO gov.independent_delegation (tenant_id,id,expert_id,delegated_by,scope_ref,
                    auth_epoch,validity,approval_ref,may_approve,may_revoke,may_decide_account,program_id,cohort_id)
                VALUES (%s,%s,%s,%s,%s,1,tstzrange(%s,clock_timestamp() + interval '10 minutes'),%s,true,true,true,%s,%s)
            """, (self.tenant, delegation, expert, self.reviewer, self.cohort, starts, uuid4(), self.program, self.cohort))
            sql.execute("UPDATE core.user_account SET program_id = %s, cohort_id = %s WHERE (tenant_id,id) = (%s,%s)",
                        (self.program, self.cohort, self.tenant, self.user))

        @contextmanager
        def app_connection(proof):
            with self.connect(postgres.APP) as sql:
                self.bind(sql)
                yield sql

        def sign_in(identity):
            create, make_proof, _ = self.m01_runtime(identity)
            service = create()
            pre = service.issue_pre_session()
            result = service.sign_in(pre_session_id=pre.identifier, handle="l2-user", password=SYNTHETIC_LOGIN_PROOF, proof=make_proof(pre))
            if result.status.value == "mfa_pending":
                result = service.complete_mfa(result.session.identifier, "l2-factor", make_proof(result.session))
                result = service.reauthenticate(result.session.identifier, SYNTHETIC_LOGIN_PROOF, make_proof(result.session), factor_proof="l2-factor")
            self.assertEqual(result.status.value, "active", result)
            return service, result.session

        _, expert_session = sign_in(Identity(str(self.tenant), str(expert), Role.EXPERT_APPROVER, 1))
        handler = PostgresGovernanceHandler(
            open_application=app_connection, session_policy=SessionPolicy(**{**POLICY, "mfa_option": MfaOption.TOTP}),
            cursor_key=b"l2-authority-cursor-key" * 2, reason_codes={"in_scope"},
        )

        def headers(proof, csrf, **extra):
            return {"Cookie": f"__Host-qisha_session={proof}", "X-CSRF-Token": csrf, "Origin": ORIGIN,
                    "Sec-Fetch-Site": "same-origin", "Idempotency-Key": str(uuid4()), **extra}

        def decide(path, action, etag, expected=200):
            status, result_headers, body = handler("POST", f"{path}/{action}", headers(
                expert_session.identifier, expert_session.csrf_token, **{"If-Match": etag}), {"reason": {"code": "in_scope"}})
            self.assertEqual(status, expected, body)
            return result_headers, body

        scope = {"program_id": str(self.program), "cohort_id": str(self.cohort)}
        validity = {"valid_from": starts.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    "valid_to": (starts + timedelta(minutes=20)).astimezone(UTC).isoformat().replace("+00:00", "Z")}
        request = {"scope": scope, "reason": {"code": "in_scope"}, **validity}
        role_input = {**request, "role": "Trainer", "subject_user_id": str(self.user), "scope_level": "S"}
        admin_headers = headers(admin, admin_csrf)
        status, role_headers, role = handler("POST", "/api/v1/role-assignments", admin_headers, role_input)
        self.assertEqual(status, 201, role)
        role_path = f"/api/v1/role-assignments/{role['id']}"
        self.assertEqual(role["state"], "awaiting_decision")
        status, replay_headers, replay_role = handler("POST", "/api/v1/role-assignments", admin_headers, role_input)
        self.assertEqual((status, replay_headers["Idempotent-Replayed"], replay_role["id"]), (201, "true", role["id"]))
        decide(role_path, "approve", '"stale"', expected=412)
        role_headers, approved_role = decide(role_path, "approve", role_headers["ETag"])
        self.assertEqual(approved_role["state"], "active")
        trainer_service, trainer = sign_in(Identity(str(self.tenant), str(self.user), Role.TRAINER, 1))

        execute_read, read_started = Event(), Queue(maxsize=1)
        run_id, member = str(uuid4()), str(uuid4())

        def read_run(sql, tenant, run):
            if (tenant, run) != (str(self.tenant), run_id):
                return None
            if not execute_read.is_set():
                read_started.put(sql.info.backend_pid)
                if not execute_read.wait(7):
                    raise OSError("Synthetic result reader failed to resume")
            return {"scope": {**scope, "group_id": str(self.group)}, "data_level": "L2",
                    "results": [{"membership_id": member, "in_E": True, "unapproved_field": "ignored"}]}

        profile = create_postgres_authority_profile(
            application_dsn=f"host=127.0.0.1 port={self.port} dbname={postgres.DATABASE} user={postgres.APP}",
            resolve_db_proof=lambda _: self.proofs[self.tenant], open_application=app_connection,
            open_credential=trainer_service.open_credential, session_policy=trainer_service.policy,
            authenticate=trainer_service.authenticate, reauthenticate_identity=trainer_service.reauthenticate_identity,
            verify_factor=trainer_service.verify_factor, record_staff_denial=lambda _: True, read_run=read_run,
            clock=lambda: datetime.now(UTC), cursor_key=b"l2-integrated-profile-cursor-key" * 2,
            reason_codes={"in_scope", "admin_revoke", "security_hold"}, account_request_lifetime=timedelta(minutes=5),
        )
        status, _, staff = profile.staff("POST", f"/api/v1/cohorts/{self.cohort}/staff-assignments",
            {**headers(admin, admin_csrf), "Content-Type": "application/json"}, {
                "user_id": str(self.user), "duty": "trainer", "group_id": str(self.group), "valid_from": validity["valid_from"],
            })
        self.assertEqual(status, 201, staff)

        grant_input = {**request, "grant_type": "TEACH", "grantee_user_id": str(self.user)}
        status, _, grant = handler("POST", "/api/v1/grants", headers(admin, admin_csrf), grant_input)
        self.assertEqual(status, 201, grant)
        grant_path = f"/api/v1/grants/{grant['id']}"
        grant_headers, approved_grant = decide(grant_path, "approve", f'"{grant["id"]}:1:awaiting_decision"')
        self.assertEqual(approved_grant["state"], "ACTIVE")
        run_route = f"/api/v1/calculation-runs/{run_id}/individual-results"
        trainer_headers = headers(trainer.identifier, trainer.csrf_token)
        with ThreadPoolExecutor(max_workers=2) as pool:
            protected = pool.submit(profile.teach_results, "GET", run_route, trainer_headers)
            try:
                blocking_pid = read_started.get(timeout=5)
                pending = pool.submit(decide, grant_path, "revoke", grant_headers["ETag"])
                self.await_any_fence_writer(blocking_pid, postgres.APP)
                self.assertFalse(pending.done())
            finally:
                execute_read.set()
            status, _, rows = protected.result(timeout=6)
            self.assertEqual(status, 200, rows)
            self.assertEqual(rows["data"], [{"membership_id": member, "in_E": True, "projection": "P-TEACH-MIN"}])
            self.assertEqual(pending.result(timeout=6)[1]["state"], "REVOKED")
        with app_connection(trainer.identifier) as protected:
            self.assertIsNone(current_grant(protected, trainer.identifier, grant["id"]))
        status, _, denied = profile.teach_results("GET", run_route, trainer_headers)
        self.assertEqual(status, 404, denied)
        with self.connect() as sql:
            self.assertEqual(sql.execute("SELECT count(*) FROM audit.teach_result_view WHERE (tenant_id,run_id)=(%s,%s)",
                                         (self.tenant, run_id)).fetchone()[0], 1)
            denials = sql.execute("""
                SELECT reason_code FROM audit.int001_authority_denial
                    WHERE (tenant_id,operation)=(%s,'teach_results') ORDER BY occurred_at
            """, (self.tenant,)).fetchall()
            self.assertTrue(denials)
            self.assertEqual(set(denials), {("not_found",)})

        status, _, second_grant = handler("POST", "/api/v1/grants", headers(admin, admin_csrf), grant_input)
        self.assertEqual(status, 201, second_grant)
        second_path = f"/api/v1/grants/{second_grant['id']}"
        second_headers, _ = decide(second_path, "approve", f'"{second_grant["id"]}:1:awaiting_decision"')
        revocation_ready, finish_revocation = Queue(maxsize=1), Event()

        @contextmanager
        def hold_writer_commit(proof):
            with app_connection(proof) as sql:
                yield sql
                revocation_ready.put(sql.info.backend_pid)
                if not finish_revocation.wait(7):
                    raise OSError("Test did not release grant revocation")

        revoker = PostgresGovernanceHandler(open_application=hold_writer_commit,
            session_policy=trainer_service.policy, cursor_key=b"l2-authority-cursor-key" * 2, reason_codes={"in_scope"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer = pool.submit(revoker, "POST", f"{second_path}/revoke", headers(expert_session.identifier,
                expert_session.csrf_token, **{"If-Match": second_headers["ETag"]}), {"reason": {"code": "in_scope"}})
            try:
                writer_pid = revocation_ready.get(timeout=6)
                protected = pool.submit(profile.teach_results, "GET", run_route, trainer_headers)
                self.await_any_fence_writer(writer_pid, postgres.APP)
                self.assertFalse(protected.done())
            finally:
                finish_revocation.set()
            self.assertEqual(writer.result(timeout=6)[0], 200)
            self.assertEqual(protected.result(timeout=6)[0], 404)
        with self.connect() as sql:
            self.assertEqual(sql.execute("SELECT count(*) FROM audit.teach_result_view WHERE (tenant_id,run_id)=(%s,%s)",
                                         (self.tenant, run_id)).fetchone()[0], 1)
        with self.subTest(finding="REV28-02"):
            reviewer_headers = headers(expert_session.identifier, expert_session.csrf_token)
            self.assertEqual(handler("GET", grant_path, reviewer_headers)[0], 200)
            with self.connect() as sql:
                sql.execute("UPDATE gov.independent_delegation SET revoked_at=clock_timestamp() WHERE (tenant_id,id)=(%s,%s)",
                            (self.tenant, delegation))
            try:
                self.assertEqual(handler("GET", "/api/v1/grants", reviewer_headers)[2]["data"], [])
                self.assertEqual(handler("GET", grant_path, reviewer_headers)[0], 404)
            finally:
                with self.connect() as sql:
                    sql.execute("UPDATE gov.independent_delegation SET revoked_at=NULL WHERE (tenant_id,id)=(%s,%s)",
                                (self.tenant, delegation))
            # The requester has current scoped read authority after switching roles.
            status, _, pending_grant = handler(
                "POST", "/api/v1/grants", headers(admin, admin_csrf), grant_input)
            self.assertEqual(status, 201, pending_grant)
            pending_path = f"/api/v1/grants/{pending_grant['id']}"
            status, _, group_only = handler("POST", "/api/v1/grants", headers(admin, admin_csrf),
                {**grant_input, "scope": {**scope, "group_id": str(self.other_group)}})
            self.assertEqual(status, 202, group_only)
            requester_delegation = uuid4()
            with self.connect() as sql:
                requester = sql.execute("SELECT user_id FROM core.session WHERE token_sha256=%s",
                                        (sha256(admin.encode()).digest(),)).fetchone()[0]
                sql.execute("""
                    INSERT INTO gov.role_assignment (tenant_id,id,user_id,role,program_id,cohort_id,
                        validity,requested_by,approved_by,audit_ref)
                    VALUES (%s,%s,%s,'ExpertApprover',%s,%s,tstzrange(%s,NULL),%s,%s,%s)
                """, (self.tenant, uuid4(), requester, self.program, self.cohort, starts, self.user, self.reviewer, uuid4()))
                sql.execute("""
                    INSERT INTO core.staff_assignment (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                    VALUES (%s,%s,%s,%s,%s,'reviewer',tstzrange(%s,NULL))
                """, (self.tenant, uuid4(), requester, self.program, self.cohort, starts))
                sql.execute("""
                    INSERT INTO gov.independent_delegation (tenant_id,id,expert_id,delegated_by,scope_ref,
                        auth_epoch,validity,approval_ref,may_approve,may_revoke,program_id,cohort_id)
                    VALUES (%s,%s,%s,%s,%s,1,
                        tstzrange(%s,clock_timestamp() + interval '10 minutes'),%s,true,true,%s,%s)
                """, (self.tenant, requester_delegation, requester, self.reviewer, self.cohort,
                      starts, uuid4(), self.program, self.cohort))
            admin_service, admin_session = sign_in(Identity(str(self.tenant), str(requester), Role.ORG_ADMIN, 1))
            from qisha.modules.m01.contracts import RequestProof
            switched = admin_service.switch_role(admin_session.identifier, Role.EXPERT_APPROVER,
                RequestProof(admin_session.csrf_token, ORIGIN, None, "same-origin"))
            self.assertEqual(switched.status.value, "active")
            switched_headers = headers(switched.session.identifier, switched.session.csrf_token)
            status, _, listing = handler("GET", "/api/v1/grants", switched_headers)
            self.assertEqual(status, 200)
            self.assertIn(pending_grant["id"], {row["id"] for row in listing["data"]})
            self.assertNotIn(group_only["id"], {row["id"] for row in listing["data"]})
            status, detail_headers, detail = handler("GET", pending_path, switched_headers)
            self.assertEqual((status, detail["id"]), (200, pending_grant["id"]))
            self.assertEqual(handler("GET", f"/api/v1/grants/{group_only['id']}", switched_headers)[0], 404)
            status, _, problem = handler("POST", f"{pending_path}/approve",
                {**switched_headers, "If-Match": detail_headers["ETag"]}, {"reason": {"code": "in_scope"}})
            self.assertEqual((status, problem["code"]), (403, "separation_of_duties"))

            @contextmanager
            def foreign_connection(_):
                with self.connect(postgres.APP) as sql:
                    self.bind(sql, self.foreign)
                    yield sql

            foreign_handler = PostgresGovernanceHandler(open_application=foreign_connection,
                session_policy=handler.session_policy, cursor_key=handler.cursor_key, reason_codes={"in_scope"})
            self.assertEqual(foreign_handler("GET", "/api/v1/grants", switched_headers)[0], 401)
            self.assertEqual(foreign_handler("GET", pending_path, switched_headers)[0], 401)

            with self.connect() as sql:
                sql.execute("UPDATE gov.independent_delegation SET revoked_at=clock_timestamp() "
                            "WHERE (tenant_id,id)=(%s,%s)", (self.tenant, requester_delegation))
            status, _, listing = handler("GET", "/api/v1/grants", switched_headers)
            self.assertEqual((status, listing["data"]), (200, []))
            self.assertEqual(handler("GET", pending_path, switched_headers)[0], 404)
            self.assertEqual(handler("GET", grant_path, switched_headers)[0], 404)
            self.assertEqual(handler("GET", grant_path, admin_headers)[0], 200)
            self.assertEqual(handler("GET", grant_path, trainer_headers)[0], 200)

        with self.subTest(finding="REV28-01"):
            with self.connect() as sql:
                # A cohort UUID may also be a valid group UUID.
                sql.execute("INSERT INTO core.cohort_group (tenant_id,program_id,cohort_id,id) "
                            "VALUES (%s,%s,%s,%s)",
                            (self.tenant, self.program, self.cohort, self.cohort))
            _, _, collision = handler("POST", "/api/v1/grants", headers(admin, admin_csrf),
                {**grant_input, "scope": {**scope, "group_id": str(self.cohort)}})
            self.assertEqual(collision["state"], "PENDING_APPROVER")
        # The approved exact delegation requires a current cohort reviewer duty.
        group_delegation = uuid4()
        with self.connect() as sql:
            sql.execute("""
                INSERT INTO gov.independent_delegation (tenant_id,id,expert_id,delegated_by,scope_ref,
                    auth_epoch,validity,approval_ref,may_approve,may_revoke,program_id,cohort_id,group_id)
                VALUES (%s,%s,%s,%s,%s,1,tstzrange(%s,clock_timestamp() + interval '10 minutes'),%s,true,true,%s,%s,%s)
            """, (self.tenant, group_delegation, expert, self.reviewer, self.group, starts, uuid4(),
                  self.program, self.cohort, self.group))
        status, _, group_grant = handler("POST", "/api/v1/grants", headers(admin, admin_csrf),
            {**grant_input, "scope": {**scope, "group_id": str(self.group)}})
        self.assertEqual(status, 201, group_grant)
        self.assertEqual(group_grant["state"], "AWAITING_DECISION")
        group_path = f"/api/v1/grants/{group_grant['id']}"
        group_tag = f'"{group_grant["id"]}:1:awaiting_decision"'
        # Every negative probe rolls back its synthetic authority change.
        changes = (
            ("UPDATE gov.authority_request SET requester_id=%s WHERE id=%s", (expert, group_grant["id"])),
            ("UPDATE gov.independent_delegation SET group_id=%s WHERE id=%s", (self.other_group, group_delegation)),
            ("UPDATE gov.independent_delegation SET revoked_at=clock_timestamp() WHERE id=%s", (group_delegation,)),
            ("UPDATE gov.independent_delegation SET validity=tstzrange(lower(validity),clock_timestamp()-interval '1 second') WHERE id=%s", (group_delegation,)),
            ("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),revocation_reason='admin_revoke' WHERE tenant_id=%s AND user_id=%s", (self.tenant, expert)),
            ("UPDATE gov.role_assignment SET revoked_at=clock_timestamp() WHERE tenant_id=%s AND user_id=%s", (self.tenant, expert)),
            ("UPDATE core.user_account SET active=false WHERE tenant_id=%s AND id=%s", (self.tenant, expert)),
        )
        for statement, parameters in changes:
            with self.subTest(statement=statement):
                with self.connect() as sql:
                    sql.execute(statement, parameters)
                    # Observe the predicate on this same real transaction.
                    allowed = sql.execute("""
                        SELECT count(*) FROM gov.authority_request AS r,
                            LATERAL int001_private.reviewers(r,clock_timestamp(),false) AS e
                        WHERE r.id=%s
                    """, (group_grant["id"],)).fetchone()[0]
                    self.assertEqual(allowed, 0)
                    sql.rollback()
        with app_connection(admin) as sql:
            with self.assertRaises(self.driver.errors.InsufficientPrivilege), sql.transaction():
                sql.execute("UPDATE gov.independent_delegation SET may_approve=true")
        group_headers, approved = decide(group_path, "approve", group_tag)
        self.assertEqual(approved["state"], "ACTIVE")
        _, revoked = decide(group_path, "revoke", group_headers["ETag"])
        self.assertEqual(revoked["state"], "REVOKED")

        from secrets import token_urlsafe
        from qisha.modules.m02.institutional_delegation import InstitutionalDelegationService

        capability = token_urlsafe(32)
        evidence = b"L2 synthetic two-person signed institutional record"
        with self.connect() as sql:
            sql.execute("""
                INSERT INTO int001_private.institutional_capability VALUES
                    (%s,%s,%s,%s,%s,NULL,%s,%s,%s,
                     tstzrange(clock_timestamp()-interval '2 minutes',clock_timestamp()+interval '20 minutes'),NULL)
            """, (self.tenant,sha256(capability.encode()).digest(),self.reviewer,self.program,self.cohort,
                  uuid4(),uuid4(),sha256(evidence).digest()))
        institution = InstitutionalDelegationService(trainer_service.open_credential, capability)
        facts = dict(expert=str(expert),program=str(self.program),cohort=str(self.cohort),
                     valid_from=starts,valid_until=starts+timedelta(minutes=5))
        self.assertIsNone(InstitutionalDelegationService(trainer_service.open_credential,"invalid-capability"*3).issue(issuance_key=uuid4(), **facts))
        self.assertIsNone(institution.issue(issuance_key=uuid4(), **{**facts,"expert":str(self.reviewer)}))
        self.assertIsNone(institution.issue(issuance_key=uuid4(), **{**facts,"cohort":str(uuid4())}))
        self.assertIsNone(institution.issue(issuance_key=uuid4(), **{**facts,"valid_until":starts}))
        with self.connect() as sql:
            sql.execute("""
                UPDATE int001_private.institutional_capability
                    SET validity=tstzrange(lower(validity),clock_timestamp()-interval '1 second')
                WHERE token_sha256=%s
            """,(sha256(capability.encode()).digest(),))
        self.assertIsNone(institution.issue(issuance_key=uuid4(), **facts))
        with self.connect() as sql:
            sql.execute("""
                UPDATE int001_private.institutional_capability
                    SET validity=tstzrange(lower(validity),clock_timestamp()+interval '20 minutes')
                WHERE token_sha256=%s
            """,(sha256(capability.encode()).digest(),))
        with self.subTest(finding="REV28-03"):
            from psycopg import OperationalError

            @contextmanager
            def lost_ack():
                with trainer_service.open_credential() as sql:
                    yield sql
                raise OperationalError("Synthetic lost acknowledgement after commit")

            issue_key = uuid4()
            uncertain = InstitutionalDelegationService(lost_ack, capability)
            with self.assertRaises(OperationalError):
                uncertain.issue(issuance_key=issue_key, **facts)
            reconciled = institution.issue(issuance_key=issue_key, **facts)
            self.assertIsNotNone(reconciled)
            self.assertIsNone(institution.issue(issuance_key=issue_key, **{**facts, "may_revoke": False}))
            self.assertTrue(institution.withdraw(reconciled))
            self.assertIsNone(institution.issue(issuance_key=issue_key, **facts))

            concurrent_key = uuid4()
            with ThreadPoolExecutor(max_workers=2) as pool:
                attempts = [pool.submit(institution.issue, issuance_key=concurrent_key, **facts) for _ in range(2)]
                first, second = (attempt.result(timeout=6) for attempt in attempts)
            self.assertIsNotNone(first)
            self.assertEqual(first, second)
            self.assertTrue(institution.withdraw(first))
            self.assertIsNone(institution.issue(issuance_key=concurrent_key, **facts))
            with self.connect() as sql:
                ids = (reconciled, first)
                self.assertEqual(sql.execute("""
                    SELECT count(*) FROM int001_private.institutional_issuance_receipt
                    WHERE tenant_id=%s AND delegation_id IN (%s,%s)
                """, (self.tenant, *ids)).fetchone()[0], 2)
                self.assertEqual(sql.execute("""
                    SELECT action,count(*) FROM audit.institutional_delegation_event
                    WHERE tenant_id=%s AND delegation_id IN (%s,%s) GROUP BY action ORDER BY action
                """, (self.tenant, *ids)).fetchall(), [("issued", 2), ("withdrawn", 2)])
                self.assertEqual(sql.execute("""
                    SELECT count(*) FROM gov.independent_delegation
                    WHERE tenant_id=%s AND institutional_evidence IS NOT NULL AND revoked_at IS NULL
                """, (self.tenant,)).fetchone()[0], 0)
        issued = institution.issue(issuance_key=uuid4(), **facts)
        self.assertIsNotNone(issued)
        exact = institution.issue(issuance_key=uuid4(), **facts,group=str(self.group))
        self.assertIsNotNone(exact)
        self.assertTrue(institution.withdraw(exact))
        self.assertFalse(institution.withdraw(exact))
        with app_connection(admin) as sql:
            with self.assertRaises(self.driver.errors.InsufficientPrivilege), sql.transaction():
                sql.execute("SELECT app.int001_institutional_delegation(%s,%s,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,true,'withdraw')",
                            (capability,issued))
        # Only the explicitly issued cohort capability covers a descendant.
        status, _, descendant = handler("POST","/api/v1/grants",headers(admin,admin_csrf),
            {**grant_input,"scope":{**scope,"group_id":str(self.other_group)}})
        self.assertEqual(status,201,descendant)
        descendant_path=f"/api/v1/grants/{descendant['id']}"
        with app_connection(expert_session.identifier) as protected:
            self.assertIsNotNone(self.authority(protected))
            with ThreadPoolExecutor(max_workers=1) as pool:
                withdrawing=pool.submit(institution.withdraw,issued)
                try:
                    self.await_any_fence_writer(protected.info.backend_pid,"qisha_int001_m01")
                    self.assertFalse(withdrawing.done())
                finally:
                    protected.commit()
                self.assertTrue(withdrawing.result(timeout=6))
        decide(descendant_path,"approve",f'"{descendant["id"]}:1:awaiting_decision"',expected=404)
        # Writer-first withdrawal holds the same fence before publication.
        issued=institution.issue(issuance_key=uuid4(), **facts)
        ready, release=Queue(maxsize=1),Event()

        @contextmanager
        def held_institution():
            with trainer_service.open_credential() as sql:
                yield sql
                ready.put(sql.info.backend_pid)
                if not release.wait(7):
                    raise OSError("Test did not release institutional withdrawal")

        held_service=InstitutionalDelegationService(held_institution,capability)
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer=pool.submit(held_service.withdraw,issued)
            try:
                holder=ready.get(timeout=5)
                decision=pool.submit(handler,"POST",f"{descendant_path}/approve",
                    headers(expert_session.identifier,expert_session.csrf_token,
                            **{"If-Match":f'"{descendant["id"]}:1:awaiting_decision"'}),
                    {"reason":{"code":"in_scope"}})
                self.await_any_fence_writer(holder,postgres.APP)
            finally:
                release.set()
            self.assertTrue(writer.result(timeout=6))
            self.assertEqual(decision.result(timeout=6)[0],404)
        with self.connect() as sql:
            rows=sql.execute("SELECT evidence_sha256,action FROM audit.institutional_delegation_event WHERE tenant_id=%s",
                             (self.tenant,)).fetchall()
            self.assertEqual(len(rows),10)
            self.assertTrue(all(bytes(row[0])==sha256(evidence).digest() for row in rows))

        _, revoked_role = decide(role_path, "revoke", role_headers["ETag"])
        self.assertEqual(revoked_role["state"], "revoked")
        self.assertIsNone(trainer_service.current(trainer.identifier, allow_scoped=True))

        account_handler = PostgresAccountStateHandler(open_application=app_connection,
            session_policy=SessionPolicy(**{**POLICY, "mfa_option": MfaOption.TOTP}),
            reason_codes={"security_hold"}, request_lifetime=timedelta(minutes=5))
        request_body = {"requested_transition": "suspend", "reason": {"code": "security_hold"}}
        status, _, account = account_handler("PATCH", f"/api/v1/users/{self.user}",
            headers(admin, admin_csrf, **{"If-Match": f'"{self.user}:1"'}), request_body)
        self.assertEqual(status, 202, account)
        self.assertEqual(account["state"], "pending")
        path = f"/api/v1/account-state-requests/{account['receipt_id']}"
        self.assertEqual(account_handler("GET", path, headers(admin, admin_csrf))[2], account)
        expert_headers = headers(expert_session.identifier, expert_session.csrf_token)
        status, account_headers, detail = account_handler("GET", path, expert_headers)
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["subject_ref"], str(self.user))
        with app_connection(self.session_proof) as protected:
            self.assertIsNotNone(self.authority(protected))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(account_handler, "POST", f"{path}/decision",
                    {**expert_headers, "If-Match": account_headers["ETag"]},
                    {"outcome": "approve", "reason": {"code": "security_hold"}})
                try:
                    self.await_any_fence_writer(protected.info.backend_pid, postgres.APP)
                    self.assertFalse(pending.done())
                finally:
                    protected.commit()
                status, _, decided = pending.result(timeout=6)
                self.assertEqual(status, 200, decided)
                self.assertEqual(decided["state"], "approved")
        with app_connection(self.session_proof) as protected:
            self.assertIsNone(self.authority(protected))
        with self.connect() as sql:
            self.assertEqual(sql.execute("SELECT active,auth_epoch,account_version FROM core.user_account WHERE (tenant_id,id)=(%s,%s)",
                                         (self.tenant,self.user)).fetchone(), (False,2,2))

    def await_any_fence_writer(self, holder_pid, role):
        deadline = monotonic() + 4
        with self.connect() as observer:
            observer.autocommit = True
            while monotonic() < deadline:
                if observer.execute("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE usename = %s AND %s = ANY(pg_blocking_pids(pid)))
                """, (role, holder_pid)).fetchone()[0]:
                    return
                sleep(0.02)
        self.fail("The application writer did not join the PostgreSQL fence")

    def bind(self, sql, tenant=None):
        sql.execute("SELECT app.bind_session(%s)", (self.proofs[tenant or self.tenant],))

    def authority(self, sql):
        return sql.execute("SELECT * FROM app.lock_int001_session(%s)", (self.session_proof,)).fetchone()

    def test_durable_tenant_bound_identity_and_current_epoch(self):
        for _ in range(2):
            with self.connect(postgres.APP) as sql:
                self.assertIsNone(self.authority(sql))
                self.bind(sql)
                self.assertEqual(self.authority(sql), (self.tenant, self.user, self.session, 1,
                    "TrainingManager", self.program, self.cohort, self.group, False))
        with self.connect(postgres.APP) as sql:
            self.bind(sql, self.foreign)
            self.assertIsNone(self.authority(sql))
        with self.connect() as sql:
            sql.execute("UPDATE core.user_account SET auth_epoch = 2 WHERE (tenant_id, id) = (%s, %s)",
                        (self.tenant, self.user))
        with self.connect(postgres.APP) as sql:
            self.bind(sql)
            self.assertIsNone(self.authority(sql))

    def test_force_rls_and_runtime_cannot_bypass_authority_writers(self):
        tables = ("core.user_account", "core.session", "core.cohort_group", "core.staff_assignment",
                  "gov.role_assignment", "gov.scoped_grant", "int001_private.authority_fence",
                  "gov.independent_delegation", "gov.authority_request", "gov.account_state_request",
                  "audit.int001_authority_denial", "audit.session_authority_event",
                  "audit.account_authority_event", "audit.governance_authority_event", "audit.teach_result_view")
        tables += ("int001_private.institutional_capability", "audit.institutional_delegation_event",
                   "int001_private.institutional_issuance_receipt", "audit.authentication_failure_event")
        with self.connect() as sql:
            for table in tables:
                self.assertEqual(sql.execute("""
                    SELECT relrowsecurity, relforcerowsecurity,
                        has_table_privilege('qisha_app', oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE'),
                        has_table_privilege('qisha_worker', oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
                    FROM pg_class WHERE oid = %s::regclass
                """, (table,)).fetchone(), (True, True, False, False), table)
        with self.connect(postgres.APP) as sql:
            self.bind(sql)
            with self.assertRaises(self.driver.errors.InsufficientPrivilege), sql.transaction():
                sql.execute("UPDATE core.session SET revoked_at = clock_timestamp()")
            self.assertIsNotNone(self.authority(sql))

    def insert_duty(self, sql, group, duty="manager", cohort=None):
        sql.execute("""
            INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, group_id, duty, validity)
            VALUES (%s, %s, %s, %s, %s, %s, %s, tstzrange(clock_timestamp() - interval '1 minute', NULL))
        """, (self.tenant, uuid4(), self.user, self.program, cohort or self.cohort, group, duty))

    def test_staff_overlap_is_exact_and_group_binding_is_constrained(self):
        with self.connect() as sql:
            for group in (None, self.group, self.other_group):
                self.insert_duty(sql, group)
                with self.assertRaises(self.driver.errors.ExclusionViolation), sql.transaction():
                    self.insert_duty(sql, group)
            with self.assertRaises(self.driver.errors.ForeignKeyViolation), sql.transaction():
                self.insert_duty(sql, uuid4())
            with self.assertRaises(self.driver.errors.CheckViolation), sql.transaction():
                self.insert_duty(sql, self.group, "reviewer")

    def test_m01_m02_m03_read_the_same_transaction_bound_authority(self):
        from psycopg.rows import dict_row

        from qisha.modules.m01.authority_postgres import lock_current_session
        from qisha.modules.m02.policy import Principal, Resource, _within_scope
        from qisha.modules.m03.cohort_staff_postgres import PostgresStaffAssignmentReader

        with self.connect() as sql:
            self.insert_duty(sql, self.group)
        with self.connect(postgres.APP) as sql:
            self.bind(sql)
            now = sql.execute("SELECT clock_timestamp()").fetchone()[0]
            sql.row_factory = dict_row
            identity = lock_current_session(sql, self.session_proof)
            reader = PostgresStaffAssignmentReader(sql, self.session_proof)
            actor = Principal(identity.tenant_id, identity.user_id, identity.role,
                              identity.session_id, identity.auth_epoch)
            for group, permitted in ((self.group, True), (self.other_group, False), (None, False)):
                resource = Resource(str(self.tenant), "R05", str(uuid4()), str(self.program), str(self.cohort),
                                    None, "draft", "L2", group_id=str(group) if group else None)
                self.assertIs(_within_scope(reader=reader, principal=actor, resource=resource,
                                            duty="manager", as_of=now), permitted)
            self.assertEqual(reader.assignments(tenant_id=str(self.foreign), user_id=str(self.user), as_of=now), ())

    def org_admin_session(self):
        admin, role, session = uuid4(), uuid4(), uuid4()
        proof, csrf = str(uuid4()), str(uuid4())
        with self.connect() as sql:
            sql.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.tenant, admin))
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, validity, requested_by, approved_by, audit_ref)
                VALUES (%s, %s, %s, 'OrgAdmin', tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)
            """, (self.tenant, role, admin, self.user, self.reviewer, uuid4()))
            sql.execute("""
                INSERT INTO core.session (tenant_id, id, user_id, role_assignment_id, token_sha256, csrf_sha256,
                    auth_epoch, idle_expires_at, absolute_expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, 1, clock_timestamp() + interval '1 minute',
                    clock_timestamp() + interval '2 minutes')
            """, (self.tenant, session, admin, role, sha256(proof.encode()).digest(), sha256(csrf.encode()).digest()))
            starts = sql.execute("SELECT clock_timestamp() - interval '1 minute'").fetchone()[0]
        return proof, csrf, starts

    def create_duty(self, sql, proof, csrf, starts, key, *, group=None, attempt=None):
        return sql.execute("SELECT app.int001_create_staff(%s, %s, %s, %s, %s, 'manager', %s, NULL, %s, %s, interval '5 minutes')",
                           (proof, csrf, self.cohort, group, self.user, starts, key, attempt or uuid4())).fetchone()[0]

    def test_group_management_requires_org_admin_and_exact_eligible_role(self):
        proof, csrf, starts = self.org_admin_session()
        with self.connect(postgres.APP) as sql:
            self.bind(sql)
            self.assertEqual(self.create_duty(sql, self.session_proof, self.csrf_proof, starts, uuid4(),
                                              group=self.group), {"code": "forbidden"})
            self.assertEqual(self.create_duty(sql, proof, "bad-csrf", starts, uuid4(), group=self.group), {"code": "csrf_rejected"})
            self.assertEqual(self.create_duty(sql, proof, csrf, starts, uuid4(), group=self.other_group), {"code": "not_found"})
            key = uuid4()
            created = self.create_duty(sql, proof, csrf, starts, key, group=self.group)
            self.assertEqual(created["row"]["group_id"], str(self.group))
            replayed = self.create_duty(sql, proof, csrf, starts, key, group=self.group)
            self.assertEqual(replayed, {"row": created["row"], "replayed": True})
            self.assertEqual(self.create_duty(sql, proof, csrf, starts, uuid4(), group=self.group), {"code": "state_conflict"})
        roster_args = proof, csrf, created["row"]["id"]
        for version, expected in ((None, "precondition_required"), (2, "precondition_failed"), (1, None),
                                  (1, "precondition_failed"), (2, "state_conflict")):
            with self.connect(postgres.APP) as sql:
                self.bind(sql)
                result = sql.execute("SELECT app.int001_revoke_staff(%s, %s, %s, %s, 'admin_revoke', %s)",
                                     (*roster_args, version, uuid4())).fetchone()[0]
                self.assertEqual(result.get("code"), expected)
                if expected is None:
                    self.assertEqual(result["row"]["version"], 2)
                    self.assertIsNotNone(result["row"]["revoked_at"])
        with self.connect() as sql:
            events = sql.execute("SELECT event_type FROM audit.staff_assignment_event WHERE tenant_id = %s ORDER BY occurred_at",
                                 (self.tenant,)).fetchall()
            self.assertEqual(events, [("assignment.granted",), ("assignment.grant_replayed",), ("assignment.revoked",)])

    def test_audit_failure_rolls_back_duty_and_receipt(self):
        proof, csrf, starts = self.org_admin_session()
        attempt, key = uuid4(), uuid4()
        with self.connect() as sql:
            sql.execute(self.driver.sql.SQL("""
                CREATE FUNCTION audit.reject_staff_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.id = {}::uuid THEN RAISE EXCEPTION 'Synthetic M12 failure'; END IF;
                    RETURN NEW;
                END;
                $$;
            """).format(self.driver.sql.Literal(str(attempt))))
            sql.execute("""
                CREATE TRIGGER reject_staff_fixture BEFORE INSERT ON audit.staff_assignment_event
                    FOR EACH ROW EXECUTE FUNCTION audit.reject_staff_fixture();
            """)
        try:
            with self.assertRaisesRegex(self.driver.errors.RaiseException, "Synthetic M12 failure"):
                with self.connect(postgres.APP) as sql:
                    self.bind(sql)
                    self.create_duty(sql, proof, csrf, starts, key, group=self.group, attempt=attempt)
            with self.connect() as sql:
                for table in ("core.staff_assignment", "int001_private.staff_create_receipt", "audit.staff_assignment_event"):
                    schema, name = table.split(".")
                    query = self.driver.sql.SQL("SELECT count(*) FROM {} WHERE tenant_id = %s").format(
                        self.driver.sql.Identifier(schema, name))
                    self.assertEqual(sql.execute(query, (self.tenant,)).fetchone()[0], 0)
            with self.connect(postgres.APP) as sql:
                self.bind(sql)
                self.assertFalse(self.create_duty(sql, proof, csrf, starts, key, group=self.group)["replayed"])
        finally:
            with self.connect() as sql:
                sql.execute("DROP TRIGGER reject_staff_fixture ON audit.staff_assignment_event")
                sql.execute("DROP FUNCTION audit.reject_staff_fixture()")

    def test_existing_staff_routes_use_canonical_commands_and_preserve_cohort_wire_fields(self):
        from datetime import UTC, datetime

        from test_f05_04_session import ORIGIN, POLICY

        from qisha.modules.m01.session import SessionPolicy
        from qisha.modules.m03.cohort_staff_postgres import create_postgres_cohort_staff_handler
        from qisha.modules.m03.cohort_staff_sqlite import STAFF_FIELDS

        proof, csrf, starts = self.org_admin_session()
        with self.connect() as sql:
            sql.execute("""
                INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id, cohort_id, validity,
                    requested_by, approved_by, audit_ref)
                VALUES (%s, %s, %s, 'TrainingManager', %s, %s, tstzrange(%s, NULL), %s, %s, %s)
            """, (self.tenant, uuid4(), self.user, self.program, self.cohort, starts,
                  self.requester, self.reviewer, uuid4()))
        events = []
        handler = create_postgres_cohort_staff_handler(
            application_dsn=f"host=127.0.0.1 port={self.port} dbname={postgres.DATABASE} user={postgres.APP}",
            resolve_db_proof=lambda session: self.proofs[self.tenant] if session == proof else None,
            session_policy=SessionPolicy(**POLICY), record_denial=events.append,
            clock=lambda: datetime.now(UTC), cursor_key=b"l2-authority-cursor-key" * 2,
        )
        headers = {"Cookie": f"__Host-qisha_session={proof}", "Origin": ORIGIN,
                   "X-CSRF-Token": csrf, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json",
                   "Idempotency-Key": str(uuid4())}
        path = f"/api/v1/cohorts/{self.cohort}/staff-assignments"
        cohort_input = {"user_id": str(self.user), "valid_from": starts.astimezone(UTC).isoformat(), "duty": "manager"}
        status, _, cohort = handler("POST", path, headers, cohort_input)
        self.assertEqual(status, 201, cohort)
        self.assertEqual(set(cohort), set(STAFF_FIELDS))
        group_input = {**cohort_input, "group_id": str(self.group)}
        headers["Idempotency-Key"] = str(uuid4())
        status, group_headers, group = handler("POST", path, headers, group_input)
        self.assertEqual(status, 201, group)
        self.assertEqual(set(group), set(STAFF_FIELDS) | {"group_id"})
        status, _, page = handler("GET", f"{path}?limit=1", headers)
        self.assertEqual(status, 200, page)
        self.assertTrue(page["page"]["has_more"])
        status, _, next_page = handler("GET", f"{path}?limit=1&cursor={page['page']['next_cursor']}", headers)
        self.assertEqual(status, 200, next_page)
        self.assertCountEqual(page["data"] + next_page["data"], [cohort, group])
        revoke = f"/api/v1/staff-assignments/{group['id']}/revoke"
        revoke_headers = {**headers, "If-Match": group_headers["ETag"]}
        reason = {"reason": {"code": "admin_revoke", "note": "Synthetic fixture note"}}
        status, _, payload = handler("POST", revoke, {**revoke_headers, "Origin": "https://other.invalid"}, reason)
        self.assertEqual(status, 403, payload)
        self.assertEqual(events[-1].reason_code, "csrf_rejected")
        status, _, revoked = handler("POST", revoke, revoke_headers, reason)
        self.assertEqual(status, 200, revoked)
        self.assertEqual(revoked["version"], 2)
        self.assertNotIn("revocation_note", revoked)
        with self.connect() as sql:
            self.assertEqual(sql.execute("SELECT revocation_note FROM core.staff_assignment WHERE id = %s",
                                         (group["id"],)).fetchone()[0], "Synthetic fixture note")
            self.assertNotIn("Synthetic fixture note", str(sql.execute("""
                SELECT * FROM audit.staff_assignment_event WHERE assignment_id = %s
            """, (group["id"],)).fetchall()))

    def revoke_role(self, sql):
        sql.execute("UPDATE gov.role_assignment SET revoked_at = clock_timestamp() WHERE (tenant_id, id) = (%s, %s)",
                    (self.tenant, self.role))

    def await_block(self, sql, waiter, holder):
        deadline = monotonic() + 4
        while monotonic() < deadline:
            if sql.execute("SELECT %s = ANY(pg_blocking_pids(%s))", (holder, waiter)).fetchone()[0]:
                return
            sleep(0.02)
        self.fail("Independent PostgreSQL transaction never waited on the authority fence")

    def test_reader_first_serializes_role_revocation(self):
        with self.connect(postgres.APP) as reader, closing(self.connect()) as writer, self.connect() as observer:
            self.bind(reader)
            self.assertIsNotNone(self.authority(reader))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.revoke_role, writer)
                try:
                    self.await_block(observer, writer.info.backend_pid, reader.info.backend_pid)
                    self.assertFalse(pending.done())
                finally:
                    reader.commit()
                pending.result(timeout=5)
            writer.commit()
            self.bind(reader)
            self.assertIsNone(self.authority(reader))

    def test_revocation_first_rechecks_role_after_waiting(self):
        with closing(self.connect(postgres.APP)) as reader, self.connect() as writer, self.connect() as observer:
            self.bind(reader)
            self.revoke_role(writer)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.authority, reader)
                try:
                    self.await_block(observer, reader.info.backend_pid, writer.info.backend_pid)
                finally:
                    writer.commit()
                self.assertIsNone(pending.result(timeout=5))

    def test_session_validity_is_sampled_after_lock_wait(self):
        with self.connect() as sql:
            expiry = sql.execute("SELECT clock_timestamp() + interval '3 seconds'").fetchone()[0]
            sql.execute("UPDATE core.session SET idle_expires_at = %s WHERE (tenant_id, id) = (%s, %s)",
                        (expiry, self.tenant, self.session))
        with closing(self.connect(postgres.APP)) as reader, self.connect() as writer, self.connect() as observer:
            self.bind(reader)
            writer.execute("SELECT tenant_id FROM int001_private.authority_fence WHERE tenant_id = %s FOR UPDATE",
                           (self.tenant,))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.authority, reader)
                try:
                    self.await_block(observer, reader.info.backend_pid, writer.info.backend_pid)
                    now = observer.execute("SELECT clock_timestamp()").fetchone()[0]
                    self.assertLess(now, expiry)
                    sleep((expiry - now + timedelta(milliseconds=50)).total_seconds())
                finally:
                    writer.commit()
                self.assertIsNone(pending.result(timeout=5))

    def m01_http(self, verified_identity=None, tenant=None, **policy):
        from qisha.composition import create_app
        from test_f05_04_session import ORIGIN

        factory, _, _ = self.m01_runtime(verified_identity, tenant)
        service = factory()
        service.policy = replace(service.policy, **policy)
        server = make_server("127.0.0.1", 0, create_app(sessions=service))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def call(method, path="", body=None, cookie=None, csrf=None):
            headers = {"Origin": ORIGIN, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"}
            if cookie is not None:
                headers["Cookie"] = cookie
            if csrf is not None:
                headers["X-CSRF-Token"] = csrf
            with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as conn:
                conn.request(method, "/api/v1/session" + path,
                             json.dumps(body) if body is not None else None, headers)
                response = conn.getresponse()
                payload = json.loads(response.read() or b"{}")
                response_headers = dict(response.getheaders())
                response_headers["Cookie"] = "; ".join(
                    value.split(";", 1)[0] for name, value in response.getheaders()
                    if name.lower() == "set-cookie"
                )
                return response.status, response_headers, payload

        return call

    def m01_http_login(self, call):
        status, headers, payload = call("GET", "/csrf")
        self.assertEqual(status, 200)
        status, headers, payload = call(
            "POST", body={"login_handle": "l2-user", "password": SYNTHETIC_LOGIN_PROOF},
            cookie=headers["Cookie"], csrf=payload["csrf_token"],
        )
        self.assertEqual((status, payload["state"]), (200, "mfa_pending"), payload)
        status, headers, payload = call(
            "POST", "/mfa", {"factor_type": "totp", "assertion": "l2-factor"},
            headers["Cookie"], payload["csrf_token"],
        )
        self.assertEqual((status, payload["state"]), (200, "active"), payload)
        return headers["Cookie"], payload["csrf_token"]

    def m01_http_step_up(self, call, cookie, csrf):
        status, headers, payload = call(
            "POST", "/reauth",
            {"password": SYNTHETIC_LOGIN_PROOF, "factor_type": "totp", "assertion": "l2-factor"},
            cookie, csrf,
        )
        self.assertEqual(status, 200, payload)
        return headers["Cookie"], payload["csrf_token"]

    def test_http_pg_refusals_do_not_confirm_a_password(self):
        from qisha.modules.m01.session import MfaOption

        def refusal(reply):
            status, headers, payload = reply
            self.assertEqual(headers["Cookie"], "")
            payload.pop("request_id")
            return status, payload

        call = self.m01_http()
        cookie, csrf = self.m01_http_login(call)
        wrong = {"password": "synthetic-wrong-password"}
        right = {"password": SYNTHETIC_LOGIN_PROOF}
        bad_factor = {"factor_type": "totp", "assertion": "synthetic-wrong-factor"}
        refused = [refusal(call("POST", "/reauth", body, cookie, csrf))
                   for body in (wrong, right, {**wrong, **bad_factor}, {**right, **bad_factor})]
        self.assertEqual((refused[0][0], refused[0][1]["code"]), (401, "unauthenticated"))
        for other in refused[1:]:
            self.assertEqual(other, refused[0])

        call = self.m01_http(mfa_option=MfaOption.DISABLED)
        refused = []
        for body in (wrong, right):
            _, headers, issued = call("GET", "/csrf")
            refused.append(refusal(call("POST", body={"login_handle": "l2-user", **body},
                                        cookie=headers["Cookie"], csrf=issued["csrf_token"])))
        self.assertEqual((refused[0][0], refused[0][1]["code"]), (401, "invalid_credentials"))
        self.assertEqual(refused[1], refused[0])
        with self.connect() as sql:
            reasons = sql.execute(
                "SELECT event_type, reason_code FROM audit.authentication_failure_event "
                "WHERE tenant_id=%s ORDER BY occurred_at", (self.tenant,)).fetchall()
        self.assertEqual(reasons, [
            ("auth.reauth.failed", "reauth_rejected"), ("auth.reauth.failed", "mfa_rejected"),
            ("auth.reauth.failed", "reauth_rejected"), ("auth.reauth.failed", "mfa_rejected"),
            ("auth.login.failed", "invalid_credentials"), ("auth.login.failed", "mfa_policy_denied"),
        ])

    def test_http_pg_session_journey_s03_s05_s08(self):
        # Sessions outside the requesting account and tenant must stay active.
        from qisha.modules.m01.contracts import Role
        from qisha.modules.m01.session import Identity

        peer = uuid4()
        with self.connect() as sql:
            sql.execute("UPDATE core.tenant SET label = %s WHERE id = %s", ("Foreign fixture", self.foreign))
            sql.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.tenant, peer))
            for tenant, user, role in (
                (self.tenant, self.user, "Trainer"),
                (self.tenant, peer, "TrainingManager"),
                (self.foreign, self.user, "TrainingManager"),
            ):
                sql.execute("""
                    INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id,
                        cohort_id, group_id, validity, requested_by, approved_by, audit_ref)
                    VALUES (%s, %s, %s, %s, %s, %s, %s,
                        tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)
                """, (tenant, uuid4(), user, role, self.program, self.cohort,
                      self.group, self.requester, self.reviewer, uuid4()))

        call = self.m01_http()
        peer_call = self.m01_http(Identity(str(self.tenant), str(peer), Role.TRAINING_MANAGER, 1))
        foreign_call = self.m01_http(
            Identity(str(self.foreign), str(self.user), Role.TRAINING_MANAGER, 1), self.foreign
        )
        cookie, csrf = self.m01_http_login(call)
        peer_cookie, _ = self.m01_http_login(peer_call)
        foreign_cookie, _ = self.m01_http_login(foreign_call)
        other_cookie, _ = self.m01_http_login(call)

        status, headers, projection = call("GET", cookie=cookie)
        self.assertEqual(status, 200, projection)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(projection["available_roles"], ["Trainer", "TrainingManager"])
        self.assertEqual(projection["user_id"], str(self.user))
        self.assertEqual(projection["tenant"], {
            "display_name": "Authority fixture", "privacy_level": "L2", "synthetic": True,
        })
        self.assertEqual(projection["csrf_token"], csrf)
        foreign_projection = foreign_call("GET", cookie=foreign_cookie)[2]
        self.assertEqual(foreign_projection["tenant"]["display_name"], "Foreign fixture")
        self.assertEqual(foreign_projection["available_roles"], ["TrainingManager"])
        self.assertEqual(call("GET", cookie=foreign_cookie)[0], 401)
        wrong_companion = cookie.split(";", 1)[0] + "; " + other_cookie.split(";", 1)[1].strip()
        self.assertNotIn("csrf_token", call("GET", cookie=wrong_companion)[2])

        status, _, _ = call("POST", "/role-switch", {"role": "OrgAdmin"}, cookie, csrf)
        self.assertEqual(status, 403)
        status, headers, payload = call("POST", "/role-switch", {"role": "Trainer"}, cookie, csrf)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["active_role"], "Trainer")
        cookie, csrf = headers["Cookie"], payload["csrf_token"]
        status, _, _ = call("POST", "/revoke-others", cookie=cookie, csrf=csrf)
        self.assertEqual(status, 403)
        self.assertEqual(call("GET", cookie=other_cookie)[0], 200)

        cookie, csrf = self.m01_http_step_up(call, cookie, csrf)
        self.assertEqual(call("POST", "/revoke-others", cookie=cookie, csrf="invalid-csrf")[0], 403)
        self.assertEqual(call("GET", cookie=other_cookie)[0], 200)
        self.assertEqual(call("POST", "/revoke-others", cookie=cookie, csrf=csrf)[0], 204)
        self.assertEqual(call("GET", cookie=cookie)[0], 200)
        self.assertEqual(call("GET", cookie=other_cookie)[0], 401)
        self.assertEqual(peer_call("GET", cookie=peer_cookie)[0], 200)
        self.assertEqual(foreign_call("GET", cookie=foreign_cookie)[0], 200)
        with self.connect() as sql:
            sql.execute("UPDATE gov.role_assignment SET revoked_at = clock_timestamp() WHERE tenant_id=%s AND id=%s",
                        (self.tenant, self.role))
        status, _, projection = call("GET", cookie=cookie)
        self.assertEqual(status, 200, projection)
        self.assertEqual(projection["available_roles"], ["Trainer"])

    def test_http_pg_revoke_others_rolls_back_when_audit_is_unavailable(self):
        call = self.m01_http()
        cookie, csrf = self.m01_http_login(call)
        other_cookie, _ = self.m01_http_login(call)
        cookie, csrf = self.m01_http_step_up(call, cookie, csrf)
        with self.connect() as sql:
            sql.execute("""
                ALTER TABLE audit.session_authority_event
                ADD CONSTRAINT reject_revoke_others_fixture CHECK (action <> 'revoke_others') NOT VALID
            """)
        try:
            status, headers, payload = call("POST", "/revoke-others", cookie=cookie, csrf=csrf)
            self.assertEqual(status, 503, payload)
            self.assertEqual(headers["Content-Type"].split(";")[0], "application/problem+json")
            self.assertEqual(call("GET", cookie=cookie)[0], 200)
            self.assertEqual(call("GET", cookie=other_cookie)[0], 200)
            with self.connect() as sql:
                self.assertEqual(sql.execute("""
                    SELECT count(*) FROM audit.session_authority_event
                    WHERE tenant_id=%s AND action='revoke_others'
                """, (self.tenant,)).fetchone()[0], 0)
        finally:
            with self.connect() as sql:
                sql.execute("""
                    ALTER TABLE audit.session_authority_event DROP CONSTRAINT reject_revoke_others_fixture
                """)
        self.assertEqual(call("POST", "/revoke-others", cookie=cookie, csrf=csrf)[0], 204)
        self.assertEqual(call("GET", cookie=cookie)[0], 200)
        self.assertEqual(call("GET", cookie=other_cookie)[0], 401)
        with self.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT count(*) FROM audit.session_authority_event
                WHERE tenant_id=%s AND action='revoke_others'
            """, (self.tenant,)).fetchone()[0], 1)
