"""S1-BL-001 P-02/P-07 integration using F05-03 and batch-one L2 fixtures.

The scenarios use real M01 sessions and the disposable F05-03 runtime login.
The F05-03 admin connection seeds and observes committed rows only. The optional
read scenario uses synthetic grants until the S1-BL-023 authority is available.
"""

import unittest
from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib import import_module
from json import loads
from os import getenv
from secrets import token_bytes
from threading import Barrier, Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

import test_f05_03_postgres as postgres
from test_f05_04_session import NOW, ORIGIN, POLICY, SYNTHETIC_PASSWORD
from test_s1_bl_001_program_create import COHORT_BODY, PROGRAM_BODY, PROGRAMS, fixture_id

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.program_create_access import LocalProgramCreateAccess
from qisha.modules.m12.audit_chain import Checkpoint


TENANT_A = postgres.TENANT_A
TENANT_B = postgres.TENANT_B
PERIOD_ONLY_COHORT = {
    field: COHORT_BODY[field] for field in ("cohort_code", "period_start", "period_end")
}
WRITE_ADAPTER = "qisha.modules.m03.program_create_postgres"
READ_ADAPTER = "qisha.modules.m03.program_read_postgres"


@dataclass(frozen=True)
class ReadScope:
    program_ids: frozenset[str]
    cohort_ids: frozenset[str]


@unittest.skipUnless(getenv("QISHA_BL001_POSTGRES") == "1",
                     "requires the disposable S1-BL-001 PostgreSQL runner")
class PostgresProgramCreateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse F05-03 cluster identity checks before any fixture reset.
        postgres.PostgresIsolationTests.setUpClass()
        db = postgres.PostgresIsolationTests()
        if db.rows(postgres.APP, "SELECT current_user;") != [postgres.APP]:
            raise RuntimeError("BLOCKED: the disposable PostgreSQL runtime login is unavailable")
        cls.migrated_programs = db.rows(postgres.ADMIN, """
            SELECT program_version, pg_typeof(program_version), version
              FROM core.program ORDER BY tenant_id, id;
        """)

    def setUp(self):
        self.db = postgres.PostgresIsolationTests()
        self.db.seed()
        with self.connect() as sql:
            sql.execute("""
                UPDATE core.program SET title_ar = %s, title_en = %s, status = 'active'
            """, (PROGRAM_BODY["title_ar"], PROGRAM_BODY["title_en"]))
        self._session_fixture()
        self.application_dsn = (
            f"host=127.0.0.1 port={self.db.port} dbname={postgres.DATABASE} "
            f"user={postgres.APP} connect_timeout=5"
        )
        self.replay_secret = token_bytes(32)
        self.proofs = {TENANT_A: "l2-session-a", TENANT_B: "l2-session-b"}
        self.now = NOW

    def _session_fixture(self):
        identities = {
            name: session.Identity(tenant, fixture_id(name), role, 1)
            for name, tenant, role in (
                ("postgres-manager-a", TENANT_A, Role.TRAINING_MANAGER),
                ("postgres-manager-b", TENANT_B, Role.TRAINING_MANAGER),
                ("postgres-admin-a", TENANT_A, Role.ORG_ADMIN),
            )
        }
        self.identities = {(actor.tenant_id, actor.user_id): actor for actor in identities.values()}
        self.events = []
        factor = "L2-postgres-fixture-factor"
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP}),
            clock=lambda: NOW,
            current_identity=lambda tenant, user: self.identities.get((tenant, user)),
            authenticate=lambda name, password: (
                identities.get(name) if password == SYNTHETIC_PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: False,
            verify_factor=lambda identity, option, proof: proof == factor,
            record_event=self.events.append,
        )
        self.actors = {}
        for name in identities:
            pre = self.sessions.issue_pre_session()
            result = self.sessions.sign_in(
                pre_session_id=pre.identifier,
                handle=name,
                password=SYNTHETIC_PASSWORD,
                proof=session.RequestProof(pre.csrf_token, ORIGIN, None, "same-origin"),
            )
            self.assertIs(result.status, session.SessionStatus.MFA_PENDING)
            pending = result.session
            result = self.sessions.complete_mfa(
                pending.identifier, factor,
                session.RequestProof(pending.csrf_token, ORIGIN, None, "same-origin"),
            )
            self.assertIs(result.status, session.SessionStatus.ACTIVE)
            self.actors[name] = result.session
        self.manager_a = self.actors["postgres-manager-a"]
        self.manager_b = self.actors["postgres-manager-b"]
        self.admin_a = self.actors["postgres-admin-a"]

    def resolve_db_proof(self, identity):
        return self.proofs.get(identity.tenant_id)

    def adapter(self, name, missing):
        try:
            return import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:
                raise
            self.fail(missing)

    def writer(self, **kwargs):
        adapter = self.adapter(
            WRITE_ADAPTER, "Red: the M03 PostgreSQL P-02/P-07 creation adapter is missing."
        )
        arguments = dict(
            access=LocalProgramCreateAccess(self.sessions, self.events.append),
            application_dsn=self.application_dsn,
            resolve_db_proof=self.resolve_db_proof,
            clock=lambda: self.now,
            record_audit=self.events.append,
            replay_secret=self.replay_secret,
        )
        return adapter.create_postgres_program_create_handler(**(arguments | kwargs))

    def connect(self, user=postgres.ADMIN):
        import psycopg

        return psycopg.connect(
            host="127.0.0.1", port=self.db.port, dbname=postgres.DATABASE, user=user,
            connect_timeout=5, options="-c statement_timeout=8000",
        )

    def committed_counts(self):
        with self.connect() as sql:
            return sql.execute("""
                SELECT (SELECT count(*) FROM core.program),
                       (SELECT count(*) FROM core.cohort),
                       (SELECT count(*) FROM core.program_create_replay),
                       (SELECT count(*) FROM audit.program_create_event WHERE stream = 'success'),
                       (SELECT count(*) FROM audit.program_create_event WHERE stream = 'denial')
            """).fetchone()

    def wait_for_database_lock(self):
        with self.connect() as sql:
            sql.autocommit = True
            until = monotonic() + 5
            while monotonic() < until:
                if sql.execute("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                    WHERE datname = current_database() AND usename = 'qisha_app'
                      AND wait_event_type = 'Lock')
                """).fetchone()[0]:
                    return
                sleep(0.03)
        self.fail("The application connection did not wait on a PostgreSQL lock")

    def snapshot(self):
        # A separate connection sees only committed state and includes both tenants.
        (result,) = self.db.rows(postgres.ADMIN, """
            SELECT jsonb_build_object(
                'program', (SELECT jsonb_agg(to_jsonb(p) ORDER BY tenant_id, id) FROM core.program p),
                'cohort', (SELECT jsonb_agg(to_jsonb(c) ORDER BY tenant_id, id) FROM core.cohort c)
            );
        """)
        return loads(result)

    def post(self, handler, actor, path, body, *, key=None, csrf=None):
        headers = {
            "Accept-Language": "en",
            "Content-Type": "application/json",
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            "Idempotency-Key": key if key is not None else str(uuid4()),
            "Cookie": f"__Host-qisha_session={actor.identifier}",
            "X-CSRF-Token": actor.csrf_token if csrf is None else csrf,
        }
        return handler("POST", path, headers, dict(body))

    def created(self, response, expected):
        status, _, body = response
        self.assertEqual(status, 201, body)
        for field, value in expected.items():
            self.assertEqual(body[field], value, field)
        self.assertEqual(body["id"], str(UUID(body["id"])))
        return body["id"]

    def assert_problem(self, response, expected_status, code):
        status, _, body = response
        self.assertEqual(status, expected_status, body)
        self.assertEqual(body["status"], expected_status)
        self.assertEqual(body["code"], code)

    def assert_only_insert(self, before, after, table, fields):
        other = "cohort" if table == "program" else "program"
        self.assertEqual(after[other], before[other])
        added = [row for row in after[table] if row not in before[table]]
        self.assertEqual(len(added), 1)
        self.assertCountEqual(after[table], before[table] + added)
        for field, value in fields.items():
            self.assertEqual(added[0][field], value, field)

    def create_program(self, handler, *, key=None):
        return self.created(
            self.post(handler, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key), PROGRAM_BODY
        )

    def create_cohort(self, handler, program_id, *, key=None):
        path = f"{PROGRAMS}/{program_id}/cohorts"
        return self.created(
            self.post(handler, self.manager_a, path, PERIOD_ONLY_COHORT, key=key),
            {**PERIOD_ONLY_COHORT, "program_id": program_id},
        )

    def test_p02_commits_one_bilingual_program_in_the_session_tenant(self):
        before = self.snapshot()
        body = {**PROGRAM_BODY, "program_version": "L2-v1.0"}
        program_id = self.created(self.post(self.writer(), self.manager_a, PROGRAMS, body), body)
        self.assert_only_insert(before, self.snapshot(), "program", {
            "tenant_id": TENANT_A, "id": program_id,
            "program_code": PROGRAM_BODY["program_code"],
            "program_version": body["program_version"],
            "purpose": PROGRAM_BODY["purpose"], "type": PROGRAM_BODY["type"],
            "title_ar": PROGRAM_BODY["title_ar"], "title_en": PROGRAM_BODY["title_en"],
        })

    def test_p07_commits_one_cohort_under_the_new_program(self):
        handler = self.writer()
        program_id = self.create_program(handler)
        before = self.snapshot()
        values = ", ".join(f"('{TENANT_A}', '{program_id}', '{version}')"
                           for version in COHORT_BODY["declared_versions"])
        self.db.rows(postgres.ADMIN, f"""
            INSERT INTO core.program_declared_version (tenant_id, program_id, version_id)
            VALUES {values};
        """)
        cohort_id = self.created(
            self.post(handler, self.manager_a, f"{PROGRAMS}/{program_id}/cohorts", COHORT_BODY),
            {**COHORT_BODY, "program_id": program_id},
        )
        self.assert_only_insert(before, self.snapshot(), "cohort", {
            "tenant_id": TENANT_A, "id": cohort_id, "program_id": program_id,
            "cohort_code": PERIOD_ONLY_COHORT["cohort_code"],
            "declared_versions": COHORT_BODY["declared_versions"],
            "period": f"[{PERIOD_ONLY_COHORT['period_start']},{PERIOD_ONLY_COHORT['period_end']})",
        })

    def assert_one_publication(self, operation, resource_id):
        self.assertEqual(self.db.rows(postgres.ADMIN, f"""
            SELECT count(*) FROM core.program_create_replay
            WHERE tenant_id = '{TENANT_A}' AND operation = '{operation}' AND resource_id = '{resource_id}';
            SELECT count(*) FROM audit.program_create_event
            WHERE tenant_id = '{TENANT_A}' AND operation = '{operation}' AND resource_id = '{resource_id}'
              AND event_type IN ('program.created', 'cohort.created');
            SELECT count(*) FROM audit.program_create_event
            WHERE tenant_id = '{TENANT_A}' AND operation = '{operation}' AND resource_id = '{resource_id}'
              AND event_type = 'programs.create_replayed';
        """), ["1", "1", "1"])

    def test_p02_replay_through_a_new_handler_preserves_the_committed_rows(self):
        key = str(uuid4())
        program_id = self.create_program(self.writer(), key=key)
        before = self.snapshot()
        self.assertTrue(any(row["id"] == program_id for row in before["program"]))
        replay = self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key)
        self.assertEqual(self.created(replay, PROGRAM_BODY), program_id)
        self.assertEqual(replay[1]["Idempotent-Replayed"], "true")
        self.assert_problem(
            self.post(self.writer(), self.manager_a, PROGRAMS,
                      {**PROGRAM_BODY, "title_en": "Different synthetic title"}, key=key),
            409, "idempotency_key_reused",
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_one_publication("P-02", program_id)

    def test_p07_replay_through_a_new_handler_preserves_the_committed_rows(self):
        handler = self.writer()
        program_id = self.create_program(handler)
        key = str(uuid4())
        cohort_id = self.create_cohort(handler, program_id, key=key)
        before = self.snapshot()
        self.assertTrue(any(row["id"] == cohort_id for row in before["cohort"]))
        path = f"{PROGRAMS}/{program_id}/cohorts"
        replay = self.post(self.writer(), self.manager_a, path, PERIOD_ONLY_COHORT, key=key)
        self.assertEqual(self.created(replay, PERIOD_ONLY_COHORT), cohort_id)
        self.assertEqual(replay[1]["Idempotent-Replayed"], "true")
        self.assert_problem(
            self.post(self.writer(), self.manager_a, path, PERIOD_ONLY_COHORT,
                      key=key, csrf="L2-invalid-proof"),
            403, "csrf_rejected",
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_one_publication("P-07", cohort_id)

    def test_p02_rejects_invalid_or_forbidden_requests_without_writing(self):
        handler = self.writer()
        before = self.snapshot()
        invalid = {field: value for field, value in PROGRAM_BODY.items() if field != "title_en"}
        key = str(uuid4())
        self.assert_problem(
            self.post(handler, self.manager_a, PROGRAMS, invalid, key=key), 422, "validation_failed"
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_problem(
            self.post(handler, self.admin_a, PROGRAMS, PROGRAM_BODY), 403, "forbidden"
        )
        self.assertEqual(self.snapshot(), before)
        self.proofs[TENANT_A] = self.proofs[TENANT_B]
        try:
            self.assert_problem(
                self.post(handler, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key), 403, "forbidden"
            )
            self.assertEqual(self.snapshot(), before)
        finally:
            self.proofs[TENANT_A] = "l2-session-a"
        self.create_program(self.writer(), key=key)

    def test_p07_rejects_invalid_or_foreign_parent_requests_without_writing(self):
        handler = self.writer()
        program_id = self.create_program(handler)
        before = self.snapshot()
        path = f"{PROGRAMS}/{program_id}/cohorts"
        key = str(uuid4())
        invalid = {**PERIOD_ONLY_COHORT, "period_end": PERIOD_ONLY_COHORT["period_start"]}
        self.assert_problem(
            self.post(handler, self.manager_a, path, invalid, key=key), 422, "validation_failed"
        )
        self.assertEqual(self.snapshot(), before)
        foreign = f"{PROGRAMS}/{postgres.FOREIGN_PROGRAM}/cohorts"
        self.assert_problem(
            self.post(handler, self.manager_a, foreign, PERIOD_ONLY_COHORT), 404, "not_found"
        )
        self.assertEqual(self.snapshot(), before)
        self.assert_problem(
            self.post(handler, self.manager_a, path, COHORT_BODY, key=key), 422, "validation_failed"
        )
        self.assertEqual(self.snapshot(), before)
        self.db.rows(postgres.ADMIN, """
            CREATE FUNCTION f05_03_test.fail_cohort_publication() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Synthetic audit failure'; END; $$;
            CREATE CONSTRAINT TRIGGER fail_cohort_publication AFTER INSERT ON audit.program_create_event
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.operation = 'P-07' AND NEW.outcome = 'succeeded')
            EXECUTE FUNCTION f05_03_test.fail_cohort_publication();
        """)
        try:
            self.assert_problem(
                self.post(handler, self.manager_a, path, PERIOD_ONLY_COHORT, key=key), 503, "unavailable"
            )
            self.assertEqual(self.snapshot(), before)
        finally:
            self.db.rows(postgres.ADMIN, """
                DROP TRIGGER fail_cohort_publication ON audit.program_create_event;
                DROP FUNCTION f05_03_test.fail_cohort_publication();
            """)
        self.create_cohort(self.writer(), program_id, key=key)

    def test_migration_preserves_preexisting_numeric_labels(self):
        self.assertEqual(self.migrated_programs, ["1|text|1"] * 3)

    def test_proof_and_external_authority_fail_closed(self):
        for proof in (None, {}, "", "nul\0proof", "missing-proof", self.proofs[TENANT_B]):
            with self.subTest(proof_type=type(proof).__name__):
                handler = self.writer(resolve_db_proof=lambda _: proof)
                self.assert_problem(self.post(handler, self.manager_a, PROGRAMS, PROGRAM_BODY),
                                    403, "forbidden")
        for change in ("expires_at = clock_timestamp()", "revoked_at = clock_timestamp()"):
            self.db.rows(postgres.ADMIN, "SELECT f05_03_test.reset_fixture();")
            self.db.rows(postgres.ADMIN, f"""
                UPDATE f05_03_private.session_grant SET {change} WHERE tenant_id = '{TENANT_A}';
            """)
            self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY),
                                403, "forbidden")
        self.db.rows(postgres.ADMIN, "SELECT f05_03_test.reset_fixture();")

        def provider_error(_):
            raise ValueError("private synthetic proof")

        denied = self.post(self.writer(resolve_db_proof=provider_error), self.manager_a, PROGRAMS, PROGRAM_BODY)
        self.assert_problem(denied, 503, "unavailable")
        self.assertNotIn("private synthetic proof", repr(denied))

        def withdraw(_):
            self.sessions.revoke_session(self.manager_a.identifier)
            return self.proofs[TENANT_A]

        denied = self.post(self.writer(resolve_db_proof=withdraw), self.manager_a, PROGRAMS, PROGRAM_BODY)
        self.assert_problem(denied, 401, "unauthenticated")
        self.assertEqual(self.committed_counts(), (3, 2, 0, 0, 0))

    def test_replay_uses_current_projection_and_retires_expired_receipt(self):
        self.now = datetime.now(timezone.utc) - timedelta(minutes=1)
        writer = self.writer(replay_ttl=timedelta(seconds=30))
        key = str(uuid4())
        resource = self.create_program(writer, key=key)
        with self.connect() as sql:
            sql.execute("UPDATE core.program SET title_en = %s WHERE id = %s",
                        ("Updated synthetic label", resource))
        replay = self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key)
        self.assertEqual(self.created(replay, {"title_en": "Updated synthetic label"}), resource)
        self.now += timedelta(seconds=31)
        self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                            409, "state_conflict")
        with self.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT request_digest, resource_id, expires_at FROM core.program_create_replay
            """).fetchall(), [(None, None, None)])
        self.now -= timedelta(seconds=40)
        self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                            409, "state_conflict")

    def test_replay_rejects_missing_and_malformed_rows_and_can_retry_after_audit_failure(self):
        adapter = import_module(WRITE_ADAPTER)
        original = adapter._append_event
        key = str(uuid4())
        writer = self.writer()
        resource = self.create_program(writer, key=key)

        def fail_replay(sql, event, stream, checkpoint, **kwargs):
            original(sql, event, stream, checkpoint, **kwargs)
            if event.event_type == "programs.create_replayed":
                raise OSError("Synthetic replay audit failure")

        with patch.object(adapter, "_append_event", fail_replay):
            self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                                503, "unavailable")
        self.assertEqual(self.committed_counts(), (4, 2, 1, 1, 1))
        self.assertEqual(self.created(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                                      PROGRAM_BODY), resource)
        with self.connect() as sql:
            sql.execute("UPDATE core.program SET title_en = NULL WHERE id = %s", (resource,))
        self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                            404, "not_found")
        with self.connect() as sql:
            sql.execute("DELETE FROM core.program WHERE id = %s", (resource,))
        self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                            404, "not_found")
        self.assertEqual(self.committed_counts(), (3, 2, 1, 2, 3))

    def test_trusted_checkpoint_detects_removed_success_stream(self):
        self.create_program(self.writer())
        with self.connect() as sql:
            seq, digest = sql.execute("""
                SELECT seq, event_hash FROM audit.program_create_event WHERE stream = 'success'
            """).fetchone()
            sql.execute("TRUNCATE audit.program_create_event")
        checkpoint = Checkpoint(TENANT_A, "success", seq, digest)
        writer = self.writer(checkpoint=lambda tenant, stream: (
            checkpoint if (tenant, stream) == (TENANT_A, "success") else None))
        before = self.committed_counts()
        body = {**PROGRAM_BODY, "program_code": "Synthetic after checkpoint"}
        self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, body), 503, "unavailable")
        self.assertEqual(self.committed_counts(), before[:4] + (1,))

    def test_audit_failure_and_corruption_do_not_publish(self):
        adapter = import_module(WRITE_ADAPTER)
        initial = self.committed_counts()
        key = str(uuid4())
        with self.connect() as sql:
            sql.execute("""
                CREATE FUNCTION f05_03_test.reject_program_audit() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'Synthetic audit insert failure'; END;
                $$;
                CREATE TRIGGER reject_program_audit BEFORE INSERT ON audit.program_create_event
                FOR EACH ROW WHEN (NEW.stream = 'success')
                EXECUTE FUNCTION f05_03_test.reject_program_audit();
            """)
        blocked = self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key)
        self.assert_problem(blocked, 503, "unavailable")
        self.assertEqual(self.committed_counts(), initial[:4] + (1,))
        with self.connect() as sql:
            sql.execute("DROP TRIGGER reject_program_audit ON audit.program_create_event")

        original = adapter._append_event

        def append_then_fail(sql, event, stream, checkpoint, **kwargs):
            original(sql, event, stream, checkpoint, **kwargs)
            if stream == "success":
                self.assertEqual(self.committed_counts(), initial[:4] + (1,))
                raise OSError("Synthetic failure after append")

        with patch.object(adapter, "_append_event", append_then_fail):
            self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                                503, "unavailable")
        self.assertEqual(self.committed_counts(), initial[:4] + (2,))

        with self.connect() as sql:
            sql.execute("""
                CREATE TRIGGER reject_program_audit BEFORE INSERT ON audit.program_create_event
                FOR EACH ROW WHEN (NEW.stream = 'denial')
                EXECUTE FUNCTION f05_03_test.reject_program_audit();
            """)
        with self.assertLogs("qisha.modules.m03.program_create_http", "WARNING"):
            self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, {}),
                                503, "unavailable")
        self.assertEqual(self.committed_counts(), initial[:4] + (2,))
        with self.connect() as sql:
            sql.execute("DROP TRIGGER reject_program_audit ON audit.program_create_event")
            sql.execute("DROP FUNCTION f05_03_test.reject_program_audit()")
        resource = self.create_program(self.writer(), key=key)
        before = self.committed_counts()
        with self.connect() as sql:
            sql.execute("ALTER TABLE audit.program_create_event DISABLE TRIGGER program_audit_immutable")
            sql.execute("UPDATE audit.program_create_event SET detail = '{}' WHERE resource_id = %s", (resource,))
            sql.execute("ALTER TABLE audit.program_create_event ENABLE TRIGGER program_audit_immutable")
        self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                            503, "unavailable")
        self.assertEqual(self.committed_counts(), before[:4] + (before[4] + 1,))

    def test_actual_commit_failure_leaves_only_a_separate_denial_and_allows_retry(self):
        adapter = import_module(WRITE_ADAPTER)
        bound = adapter._PostgresStore.bound
        key = str(uuid4())
        before = self.committed_counts()
        armed = []
        with self.connect() as sql:
            sql.execute("""
                CREATE TABLE f05_03_test.commit_parent (id integer PRIMARY KEY);
                CREATE TABLE f05_03_test.commit_child (
                    id integer CONSTRAINT fail_at_commit REFERENCES f05_03_test.commit_parent
                        DEFERRABLE INITIALLY DEFERRED
                );
                GRANT USAGE ON SCHEMA f05_03_test TO qisha_app;
                GRANT INSERT ON f05_03_test.commit_child TO qisha_app;
            """)

        @contextmanager
        def fail_commit(store, actor, proof):
            with bound(store, actor, proof) as sql:
                yield sql
                success = sql.execute("""
                    SELECT id FROM audit.program_create_event
                    WHERE stream = 'success' AND xmin = (pg_current_xact_id()::text::xid)
                """).fetchone()
                if success:
                    self.assertEqual(self.committed_counts(), before)
                    sql.execute("SET CONSTRAINTS f05_03_test.fail_at_commit DEFERRED")
                    sql.execute("INSERT INTO f05_03_test.commit_child VALUES (1)")
                    armed.append(success["id"])

        try:
            with patch.object(adapter._PostgresStore, "bound", fail_commit):
                self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                                    503, "unavailable")
            self.assertEqual(self.committed_counts(), before[:4] + (1,))
            self.assertEqual(len(armed), 1)
            with self.connect() as sql:
                self.assertEqual(sql.execute("""
                    SELECT stream, outcome FROM audit.program_create_event WHERE id = %s
                """, (armed[0],)).fetchall(), [("denial", "denied")])
        finally:
            with self.connect() as sql:
                self.assertEqual(sql.execute("SELECT count(*) FROM f05_03_test.commit_child").fetchone(), (0,))
                sql.execute("DROP TABLE f05_03_test.commit_child, f05_03_test.commit_parent")
                sql.execute("REVOKE USAGE ON SCHEMA f05_03_test FROM qisha_app")
        self.create_program(self.writer(), key=key)

    def test_app_login_rls_and_membership_checks(self):
        from psycopg.errors import ForeignKeyViolation, InsufficientPrivilege

        writer = self.writer()
        own = self.create_program(writer)
        foreign_body = {**PROGRAM_BODY, "program_code": "Synthetic-B"}
        foreign = self.created(self.post(writer, self.manager_b, PROGRAMS, foreign_body), foreign_body)
        with self.connect(postgres.APP) as sql:
            self.assertEqual(sql.execute("SELECT count(*) FROM core.program").fetchone(), (0,))
            sql.execute("SELECT app.bind_session(%s)", (self.proofs[TENANT_A],))
            for table in ("core.program", "core.program_create_replay", "audit.program_create_event"):
                self.assertEqual(sql.execute(
                    f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (TENANT_B,)
                ).fetchone(), (0,))
            self.assertEqual(sql.execute("""
                SELECT rolsuper, rolbypassrls, rolinherit, rolcreaterole
                FROM pg_roles WHERE rolname = current_user
            """).fetchone(), (False, False, False, False))
            self.assertEqual(sql.execute("""
                SELECT app.lock_program_create_row(false, %s)
            """, (foreign,)).fetchone(), (False,))
            for statement, parameters in (
                ("INSERT INTO core.program (tenant_id,id,program_code,program_version) "
                 "VALUES (%s,%s,'L2-direct','1')", (TENANT_B, uuid4())),
                ("INSERT INTO core.program_create_replay "
                 "(tenant_id,actor_id,operation,parent_id,key_digest,request_digest,resource_id,expires_at) "
                 "SELECT %s,actor_id,operation,parent_id,%s,request_digest,resource_id,expires_at "
                 "FROM core.program_create_replay WHERE resource_id = %s", (TENANT_B, token_bytes(32), own)),
                ("INSERT INTO audit.program_create_event "
                 "(tenant_id,id,actor_id,actor_role,operation,event_type,resource_id,occurred_at,policy_version,"
                 "outcome,reason_code,stream,seq,prev_hash,event_hash,content,detail) "
                 "SELECT %s,%s,actor_id,actor_role,operation,event_type,resource_id,occurred_at,policy_version,"
                 "outcome,reason_code,stream,99,prev_hash,event_hash,content,detail "
                 "FROM audit.program_create_event WHERE resource_id = %s", (TENANT_B, uuid4(), own)),
                ("UPDATE core.program SET program_code = 'L2-changed' WHERE id = %s", (own,)),
                ("DELETE FROM core.program_create_replay WHERE resource_id = %s", (own,)),
                ("UPDATE audit.program_create_event SET reason_code = 'changed' WHERE resource_id = %s", (own,)),
                ("DELETE FROM audit.program_create_event WHERE resource_id = %s", (own,)),
            ):
                with self.assertRaises(InsufficientPrivilege), sql.transaction():
                    sql.execute(statement, parameters)
            with self.assertRaises(ForeignKeyViolation), sql.transaction():
                sql.execute("""
                    INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period)
                    VALUES (%s, %s, %s, 'L2-foreign-parent', '[2030-01-01,2030-02-01)')
                """, (TENANT_A, uuid4(), foreign))
        for replacement in ("user=postgres", "dbname=postgres", "host=example.test", "port=5432"):
            name = replacement.partition("=")[0]
            dsn = " ".join(replacement if pair.startswith(name + "=") else pair
                           for pair in self.application_dsn.split())
            with self.assertRaises(ValueError):
                self.writer(application_dsn=dsn)
        adapter = import_module(WRITE_ADAPTER)
        with patch.object(adapter, "_CLUSTER", "unrelated-disposable-cluster"):
            self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY), 503, "unavailable")
        with self.connect() as sql:
            sql.execute("GRANT qisha_worker TO qisha_app")
        try:
            self.assert_problem(self.post(writer, self.manager_a, PROGRAMS, PROGRAM_BODY), 503, "unavailable")
        finally:
            with self.connect() as sql:
                sql.execute("REVOKE qisha_worker FROM qisha_app")

    def test_lost_commit_acknowledgement_preserves_idempotent_retry(self):
        from psycopg import OperationalError

        adapter = import_module(WRITE_ADAPTER)
        bound = adapter._PostgresStore.bound
        key = str(uuid4())

        @contextmanager
        def lose_ack(store, actor, proof):
            with bound(store, actor, proof) as sql:
                yield sql
            raise OperationalError("Synthetic lost acknowledgement after actual commit")

        with patch.object(adapter._PostgresStore, "bound", lose_ack):
            with self.assertLogs("qisha.modules.m03.program_create_http", "WARNING"):
                self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key),
                                    503, "unavailable")
        self.assertEqual(self.committed_counts(), (4, 2, 1, 1, 0))
        self.assertFalse(any(event.event_type == "programs.create_denied" for event in self.events))
        replay = self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY, key=key)
        self.created(replay, PROGRAM_BODY)
        self.assertEqual(replay[1]["Idempotent-Replayed"], "true")
        self.assertEqual(self.committed_counts(), (4, 2, 1, 2, 0))

    def test_creation_definer_acl_lock_and_receipt_boundaries(self):
        from psycopg.errors import InsufficientPrivilege

        outsider = "qisha_pr24_acl_probe"
        owner = "qisha_f05_03_owner"
        actor = "L2-receipt-actor"
        key, request = token_bytes(32), token_bytes(32)
        version = uuid4()
        foreign_parent = postgres.FOREIGN_PROGRAM
        with self.connect() as admin:
            admin.execute("CREATE ROLE qisha_pr24_acl_probe NOLOGIN")
            admin.execute("GRANT USAGE ON SCHEMA app TO qisha_pr24_acl_probe")
            expiry = admin.execute("SELECT clock_timestamp() - interval '1 minute'").fetchone()[0]
            admin.execute("INSERT INTO core.program_declared_version VALUES (%s, %s, %s)",
                          (TENANT_B, foreign_parent, version))
            for tenant in (TENANT_A, TENANT_B):
                admin.execute("""
                    INSERT INTO core.program_create_replay
                    VALUES (%s, %s, 'P-02', NULL, %s, %s, %s, %s)
                """, (tenant, actor, key, request, uuid4(), expiry))

        calls = (
            ("lock_program_create_row", (False, foreign_parent)),
            ("lock_program_create_versions", (foreign_parent, [version])),
            ("lock_program_create_grant", ()),
            ("lock_program_create_receipt", (actor, "P-02", None, key)),
            ("expire_program_create_receipt", (actor, "P-02", None, key, expiry)),
        )

        def call(sql, name, args):
            placeholders = ", ".join(["%s"] * len(args))
            return sql.execute(f"SELECT app.{name}({placeholders})", args).fetchone()[0]

        def assert_evidence_unlocked(tenants):
            with self.connect() as admin:
                for table in ("program", "cohort", "program_declared_version", "program_create_replay"):
                    self.assertTrue(admin.execute(
                        f"SELECT 1 FROM core.{table} WHERE tenant_id = ANY(%s::uuid[]) FOR UPDATE NOWAIT",
                        (tenants,),
                    ).fetchall(), table)
                self.assertTrue(admin.execute("""
                    SELECT 1 FROM f05_03_private.session_grant
                    WHERE tenant_id = ANY(%s::uuid[]) FOR UPDATE NOWAIT
                """, (tenants,)).fetchall())

        def receipts():
            with self.connect() as admin:
                return admin.execute("""
                    SELECT tenant_id::text, request_digest IS NULL
                    FROM core.program_create_replay WHERE key_digest = %s ORDER BY tenant_id
                """, (key,)).fetchall()

        try:
            with self.connect() as admin:
                defaults = admin.execute("""
                    SELECT d.defaclnamespace, d.defaclacl::text
                    FROM pg_default_acl d
                    WHERE d.defaclrole = %s::regrole AND d.defaclobjtype = 'f'
                      AND d.defaclnamespace IN (0, 'app'::regnamespace)
                    ORDER BY d.defaclnamespace
                """, (owner,)).fetchall()
                self.assertEqual(defaults, [(0, "{qisha_f05_03_owner=X/qisha_f05_03_owner}")])
                acl = admin.execute("""
                    SELECT p.proname::text, p.proowner::regrole::text, p.proconfig,
                           has_function_privilege('qisha_app', p.oid, 'EXECUTE'),
                           has_function_privilege('qisha_worker', p.oid, 'EXECUTE'),
                           has_function_privilege(%s, p.oid, 'EXECUTE'),
                           ARRAY(SELECT CASE WHEN grantee = 0 THEN 'PUBLIC'
                                             ELSE grantee::regrole::text END
                                 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner)))
                                 WHERE privilege_type = 'EXECUTE' ORDER BY grantee)
                    FROM pg_proc p
                    WHERE p.pronamespace = 'app'::regnamespace AND p.prosecdef
                      AND p.proname::text = ANY(%s)
                    ORDER BY p.proname
                """, (outsider, [name for name, _ in calls])).fetchall()
                self.assertCountEqual([row[0] for row in acl], [name for name, _ in calls])
                for name, actual_owner, config, app, worker, other, grantees in acl:
                    with self.subTest(function=name):
                        self.assertEqual((actual_owner, config), (owner, ["search_path=pg_catalog"]))
                        self.assertEqual((app, worker, other), (True, False, False))
                        self.assertCountEqual(grantees, [owner, postgres.APP])
                admin.execute("SELECT f05_03_test.claim_worker_lease()")

            for role in (postgres.WORKER, outsider):
                with self.connect() as sql:
                    sql.execute(f"SET SESSION AUTHORIZATION {role}")
                    self.assertEqual(sql.execute("SELECT session_user, current_user").fetchone(), (role, role))
                    if role == postgres.WORKER:
                        sql.execute("SELECT app.bind_worker_lease('l2-worker-lease')")
                        self.assertEqual(sql.execute("SELECT app.current_tenant()::text").fetchone(), (TENANT_A,))
                    for name, args in calls:
                        with self.subTest(role=role, function=name):
                            with self.assertRaises(InsufficientPrivilege), sql.transaction():
                                call(sql, name, args)
                    assert_evidence_unlocked([TENANT_A, TENANT_B])

            with self.connect(postgres.APP) as sql:
                for tenant in (None, TENANT_A):
                    with sql.transaction():
                        if tenant:
                            sql.execute("SELECT app.bind_session(%s)", (self.proofs[tenant],))
                        self.assertIs(call(sql, *calls[0]), False)
                        self.assertIs(call(sql, *calls[1]), False)
                        if tenant is None:
                            with self.assertRaises(InsufficientPrivilege), sql.transaction():
                                call(sql, *calls[2])
                        else:
                            call(sql, *calls[2])
                        # A separate administrator can still lock B's rows, even
                        # while the calling transaction stays open.
                        call(sql, *calls[3])
                        expiry_args = list(calls[4][1])
                        if tenant:
                            expiry_args[-1] -= timedelta(seconds=1)
                        call(sql, calls[4][0], expiry_args)
                        assert_evidence_unlocked([TENANT_B] if tenant else [TENANT_A, TENANT_B])
                        self.assertEqual(receipts(), [(TENANT_A, False), (TENANT_B, False)])

            # The bound role may supply a different application actor label.
            # SQL proves its tenant only and may compact only that tenant's match.
            with self.connect(postgres.APP) as sql:
                sql.execute("SELECT app.bind_session(%s)", (self.proofs[TENANT_A],))
                call(sql, *calls[4])
                assert_evidence_unlocked([TENANT_B])
            self.assertEqual(receipts(), [(TENANT_A, True), (TENANT_B, False)])
        finally:
            with self.connect() as admin:
                admin.execute("REVOKE USAGE ON SCHEMA app FROM qisha_pr24_acl_probe")
                admin.execute("DROP ROLE qisha_pr24_acl_probe")

    def test_non_driver_commit_failure_and_cancellation_do_not_emit_unbound_denial(self):
        adapter = import_module(WRITE_ADAPTER)
        bound = adapter._PostgresStore.bound
        for index, failure in enumerate((RuntimeError, ValueError, CancelledError, AsyncCancelledError)):
            with self.subTest(failure=failure.__name__, module=failure.__module__):
                before = self.committed_counts()
                first_event = len(self.events)
                key = str(uuid4())
                body = {**PROGRAM_BODY, "program_code": f"L2-unknown-result-{index}"}
                writer = self.writer()

                @contextmanager
                def fail_after_commit(store, actor, proof):
                    with bound(store, actor, proof) as sql:
                        yield sql
                    with self.connect() as other:
                        other.execute("""
                            UPDATE f05_03_private.session_grant SET revoked_at = clock_timestamp()
                            WHERE tenant_id = %s
                        """, (TENANT_A,))
                    raise failure("Synthetic interruption after successful commit")

                try:
                    with patch.object(adapter._PostgresStore, "bound", fail_after_commit):
                        if failure in (CancelledError, AsyncCancelledError):
                            with self.assertRaises(failure):
                                self.post(writer, self.manager_a, PROGRAMS, body, key=key)
                        else:
                            denied = self.post(writer, self.manager_a, PROGRAMS, body, key=key)
                            self.assert_problem(denied, 503, "unavailable")
                    self.assertFalse(any(event.event_type == "programs.create_denied"
                                         for event in self.events[first_event:]))
                    self.assertEqual(self.committed_counts(),
                                     (before[0] + 1, before[1], before[2] + 1, before[3] + 1, before[4]))
                finally:
                    with self.connect() as sql:
                        sql.execute("""
                            UPDATE f05_03_private.session_grant SET revoked_at = NULL WHERE tenant_id = %s
                        """, (TENANT_A,))
                replay = self.post(writer, self.manager_a, PROGRAMS, body, key=key)
                self.created(replay, body)
                self.assertEqual(replay[1]["Idempotent-Replayed"], "true")
                self.assertEqual(self.committed_counts(),
                                 (before[0] + 1, before[1], before[2] + 1, before[3] + 2, before[4]))

    def test_replay_fences_receipt_and_rejects_bce_periods(self):
        from psycopg.errors import LockNotAvailable

        adapter = import_module(WRITE_ADAPTER)
        original = adapter._append_event
        self.now = datetime.now(timezone.utc) - timedelta(minutes=1)
        writer = self.writer(replay_ttl=timedelta(seconds=30))
        parent = self.create_program(writer)
        key = str(uuid4())
        cohort = self.create_cohort(writer, parent, key=key)
        path = f"{PROGRAMS}/{parent}/cohorts"
        with self.connect() as sql:
            args = sql.execute("""
                SELECT actor_id, operation, parent_id, key_digest, expires_at
                FROM core.program_create_replay WHERE resource_id = %s
            """, (cohort,)).fetchone()
        observed = []

        def expire_during_replay(sql, event, stream, checkpoint, **kwargs):
            original(sql, event, stream, checkpoint, **kwargs)
            if event.event_type == "programs.create_replayed":
                with self.assertRaises(LockNotAvailable), self.connect(postgres.APP) as other:
                    other.execute("SELECT app.bind_session(%s)", (self.proofs[TENANT_A],))
                    other.execute("SET LOCAL lock_timeout = '250ms'")
                    other.execute("SELECT app.expire_program_create_receipt(%s,%s,%s,%s,%s)", args)
                observed.append(event.event_id)

        with patch.object(adapter, "_append_event", expire_during_replay):
            replay = self.post(writer, self.manager_a, path, PERIOD_ONLY_COHORT, key=key)
        self.assertEqual(self.created(replay, PERIOD_ONLY_COHORT), cohort)
        self.assertEqual(len(observed), 1)
        with self.connect() as sql:
            sql.execute("""
                UPDATE core.cohort SET period = daterange(DATE '0001-01-01 BC', DATE '0002-01-01', '[)')
                WHERE id = %s
            """, (cohort,))
        self.assert_problem(self.post(writer, self.manager_a, path, PERIOD_ONLY_COHORT, key=key),
                            404, "not_found")
        self.assertEqual(self.committed_counts(), (4, 3, 2, 3, 1))

    def test_concurrent_requests_use_independent_session_services_and_transactions(self):
        peer = PostgresProgramCreateTests()
        peer._session_fixture()
        peer.application_dsn = self.application_dsn
        peer.replay_secret = self.replay_secret
        peer.proofs = self.proofs
        peer.now = self.now
        fixtures = (self, peer)

        def race(cases):
            barrier = Barrier(2, timeout=5)

            def send(pair):
                fixture, (actor, path, body, key) = pair
                handler = fixture.writer()
                barrier.wait()
                return fixture.post(handler, getattr(fixture, actor), path, body, key=key)

            with ThreadPoolExecutor(max_workers=2) as executor:
                return tuple(executor.map(send, zip(fixtures, cases), timeout=15))

        key = str(uuid4())
        case = ("manager_a", PROGRAMS, PROGRAM_BODY, key)
        first, second = race((case, case))
        resource = self.created(first, PROGRAM_BODY)
        self.assertEqual(self.created(second, PROGRAM_BODY), resource)
        self.assertCountEqual([first[1].get("Idempotent-Replayed"),
                               second[1].get("Idempotent-Replayed")], [None, "true"])
        self.assertEqual(self.committed_counts(), (4, 2, 1, 2, 0))

        body = {**PROGRAM_BODY, "program_code": "L2-conflict"}
        key = str(uuid4())
        result = race((("manager_a", PROGRAMS, body, key),
                       ("manager_a", PROGRAMS, {**body, "title_en": "Different synthetic title"}, key)))
        self.assertCountEqual([entry[0] for entry in result], [201, 409])
        self.assertEqual(next(entry[2]["code"] for entry in result if entry[0] == 409),
                         "idempotency_key_reused")
        self.assertEqual(self.committed_counts(), (5, 2, 2, 3, 1))

        path = f"{PROGRAMS}/{resource}/cohorts"
        result = race((("manager_a", path, PERIOD_ONLY_COHORT, str(uuid4())),
                       ("manager_a", path, PERIOD_ONLY_COHORT, str(uuid4()))))
        self.assertCountEqual([entry[0] for entry in result], [201, 409])
        self.assertEqual(next(entry[2]["code"] for entry in result if entry[0] == 409), "state_conflict")
        self.assertEqual(self.committed_counts(), (5, 3, 3, 4, 2))

        body = {**PROGRAM_BODY, "program_code": "L2-cross-tenant"}
        key = str(uuid4())
        result = race(tuple((actor, PROGRAMS, body, key) for actor in ("manager_a", "manager_b")))
        self.assertNotEqual(self.created(result[0], body), self.created(result[1], body))
        self.assertEqual(self.committed_counts(), (7, 3, 5, 6, 2))

    def test_database_parent_and_version_withdrawal_while_waiting(self):
        for change, expected in (("archive", (409, "state_conflict")),
                                 ("delete", (404, "not_found")),
                                 ("withdraw_version", (422, "validation_failed"))):
            with self.subTest(change=change):
                writer = self.writer()
                body = {**PROGRAM_BODY, "program_code": f"L2-{change}"}
                parent = self.created(self.post(writer, self.manager_a, PROGRAMS, body), body)
                version = uuid4()
                with self.connect() as seed:
                    seed.execute("INSERT INTO core.program_declared_version VALUES (%s, %s, %s)",
                                 (TENANT_A, parent, version))
                before = self.committed_counts()
                with ThreadPoolExecutor(max_workers=1) as executor:
                    with self.connect() as blocker:
                        if change == "archive":
                            blocker.execute("UPDATE core.program SET status = 'archived' WHERE id = %s", (parent,))
                        elif change == "delete":
                            blocker.execute("DELETE FROM core.program WHERE id = %s", (parent,))
                        else:
                            blocker.execute("DELETE FROM core.program_declared_version WHERE version_id = %s",
                                            (version,))
                        pending = executor.submit(self.post, writer, self.manager_a,
                                                  f"{PROGRAMS}/{parent}/cohorts",
                                                  {**PERIOD_ONLY_COHORT, "declared_versions": [str(version)]})
                        self.wait_for_database_lock()
                    result = pending.result(timeout=10)
                self.assert_problem(result, *expected)
                self.assertEqual(self.committed_counts()[1:4], before[1:4])

    def test_authority_withdrawal_during_audit_and_database_wait(self):
        adapter = import_module(WRITE_ADAPTER)
        original = adapter._append_event
        bound = adapter._PostgresStore.bound

        @contextmanager
        def withdraw_during_connect(store, actor, proof):
            with bound(store, actor, proof) as sql:
                self.sessions.revoke_session(self.manager_a.identifier)
                yield sql

        with patch.object(adapter._PostgresStore, "bound", withdraw_during_connect):
            self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY),
                                401, "unauthenticated")
        self.assertEqual(self.committed_counts(), (3, 2, 0, 0, 1))
        self._session_fixture()

        def withdraw_after_append(sql, event, stream, checkpoint, **kwargs):
            original(sql, event, stream, checkpoint, **kwargs)
            if stream == "success":
                self.sessions.revoke_session(self.manager_a.identifier)

        with patch.object(adapter, "_append_event", withdraw_after_append):
            self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY),
                                401, "unauthenticated")
        self.assertEqual(self.committed_counts(), (3, 2, 0, 0, 2))
        self._session_fixture()
        parent = self.create_program(self.writer())
        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.connect() as blocker:
                blocker.execute("SELECT 1 FROM core.program WHERE id = %s FOR UPDATE", (parent,))
                pending = executor.submit(self.post, self.writer(), self.manager_a,
                                          f"{PROGRAMS}/{parent}/cohorts", PERIOD_ONLY_COHORT)
                self.wait_for_database_lock()
                # This fixture authority provider is intentionally outside the M01 service lock.
                self.identities.clear()
            self.assert_problem(pending.result(timeout=10), 401, "unauthenticated")
        self.assertEqual(self.committed_counts(), (4, 2, 1, 1, 3))

    def test_database_proof_revoked_after_audit_append_rolls_back(self):
        adapter = import_module(WRITE_ADAPTER)
        original = adapter._append_event

        def withdraw_proof(sql, event, stream, checkpoint, **kwargs):
            original(sql, event, stream, checkpoint, **kwargs)
            if stream == "success":
                with self.connect() as other:
                    other.execute("""
                        UPDATE f05_03_private.session_grant SET revoked_at = clock_timestamp()
                        WHERE tenant_id = %s
                    """, (TENANT_A,))

        with patch.object(adapter, "_append_event", withdraw_proof):
            self.assert_problem(self.post(self.writer(), self.manager_a, PROGRAMS, PROGRAM_BODY),
                                403, "forbidden")
        self.assertEqual(self.committed_counts(), (3, 2, 0, 0, 0))
        self.assertEqual(self.events[-1].event_type, "programs.create_denied")
        self.assertEqual(self.events[-1].reason_code, "forbidden")

    def test_parent_and_version_writers_wait_until_protected_transaction_commits(self):
        adapter = import_module(WRITE_ADAPTER)
        original = adapter._append_event
        writer = self.writer()
        parent = self.create_program(writer)
        version = uuid4()
        with self.connect() as sql:
            sql.execute("INSERT INTO core.program_declared_version VALUES (%s, %s, %s)",
                        (TENANT_A, parent, version))
        at_audit, finish = Event(), Event()

        def pause_after_append(sql, event, stream, checkpoint, **kwargs):
            original(sql, event, stream, checkpoint, **kwargs)
            if event.event_type == "cohort.created":
                at_audit.set()
                if not finish.wait(6):
                    raise OSError("Synthetic checkpoint timeout")

        from psycopg.errors import LockNotAvailable

        with patch.object(adapter, "_append_event", pause_after_append):
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(self.post, writer, self.manager_a, f"{PROGRAMS}/{parent}/cohorts",
                                          {**PERIOD_ONLY_COHORT, "declared_versions": [str(version)]})
                try:
                    self.assertTrue(at_audit.wait(5))
                    for statement, value in (
                        ("UPDATE core.program SET status = 'archived' WHERE id = %s", parent),
                        ("DELETE FROM core.program_declared_version WHERE version_id = %s", version),
                    ):
                        with self.assertRaises(LockNotAvailable), self.connect() as sql:
                            sql.execute("SET LOCAL lock_timeout = '250ms'")
                            sql.execute(statement, (value,))
                    self.assertEqual(self.committed_counts(), (4, 2, 1, 1, 0))
                finally:
                    finish.set()
                self.created(pending.result(timeout=10), PERIOD_ONLY_COHORT)
        self.assertEqual(self.committed_counts(), (4, 3, 2, 2, 0))

    @unittest.skipUnless(getenv("QISHA_BL001_LINK_READS") == "1",
                         "requires the S1-BL-024 PostgreSQL reader and projection migration")
    def test_own_list_and_detail_show_the_committed_program_and_cohort(self):
        read_adapter = self.adapter(READ_ADAPTER, "Red: link the S1-BL-024 PostgreSQL read adapter.")
        writer = self.writer()
        program_id = self.create_program(writer)
        cohort_id = self.create_cohort(writer, program_id)
        scopes = {
            TENANT_A: ReadScope(frozenset({program_id}), frozenset({cohort_id})),
            TENANT_B: ReadScope(frozenset({postgres.FOREIGN_PROGRAM}), frozenset()),
        }
        reader = read_adapter.create_postgres_program_read_handler(
            sessions=self.sessions, application_dsn=self.application_dsn,
            resolve_scope=lambda identity: scopes.get(identity.tenant_id),
            resolve_db_proof=self.resolve_db_proof,
        )

        def get(actor, path, expected_status):
            status, _, body = reader("GET", path, {
                "Accept-Language": "en",
                "Cookie": f"__Host-qisha_session={actor.identifier}",
            })
            self.assertEqual(status, expected_status, body)
            if expected_status == 404:
                self.assertEqual(body["code"], "not_found")
            return body

        programs_a = get(self.manager_a, PROGRAMS, 200)
        programs_b = get(self.manager_b, PROGRAMS, 200)
        self.assertEqual([row["id"] for row in programs_a["data"]], [program_id])
        self.assertEqual([row["id"] for row in programs_b["data"]], [postgres.FOREIGN_PROGRAM])
        detail = get(self.manager_a, f"{PROGRAMS}/{program_id}", 200)
        self.assertEqual(detail["id"], program_id)
        self.assertEqual(detail["title_ar"], PROGRAM_BODY["title_ar"])
        self.assertEqual(detail["title_en"], PROGRAM_BODY["title_en"])
        cohort_list = f"{PROGRAMS}/{program_id}/cohorts"
        cohorts_a = get(self.manager_a, cohort_list, 200)
        self.assertEqual([row["id"] for row in cohorts_a["data"]], [cohort_id])
        cohort_detail = f"/api/v1/cohorts/{cohort_id}"
        detail = get(self.manager_a, cohort_detail, 200)
        self.assertEqual(detail["id"], cohort_id)
        self.assertEqual(detail["program_id"], program_id)
        self.assertEqual(detail["period_start"], PERIOD_ONLY_COHORT["period_start"])
        self.assertEqual(detail["period_end"], PERIOD_ONLY_COHORT["period_end"])
        for path in (f"{PROGRAMS}/{program_id}", cohort_list, cohort_detail):
            with self.subTest(path=path):
                get(self.manager_b, path, 404)
