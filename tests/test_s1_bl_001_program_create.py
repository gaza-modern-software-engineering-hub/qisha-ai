"""S1-BL-001: W04-03 P-02/P-07 creation (FR-001/002, AC-001/002).

All records, identities, credentials and version references here are newly
authored L2 synthetic fixtures. The local HTTP adapter uses M01 sessions
and the canonical M02 R03 create policy. PostgreSQL and the shared router are
outside this batch's local SQLite boundary.
"""

import unittest
import sys
from collections.abc import MutableMapping
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib import import_module
from json import dumps, loads
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.composition import create_local_program_store
from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.program_create_access import LocalProgramCreateAccess
from qisha.modules.m03.program_create_sqlite import _resource
from qisha.modules.m12.audit_chain import verify_chain
from qisha.modules.m12.contracts import AuditOutcome


def fixture_id(label):
    return str(uuid5(NAMESPACE_URL, f"https://qisha.example.test/s1-bl-001/{label}"))


ORIGIN = "https://qisha.example.test"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
PROGRAMS = "/api/v1/programs"
MODULE = "qisha.modules.m03.program_create_http"
AUTO_KEY = object()
TENANT_A = fixture_id("tenant-a")
TENANT_B = fixture_id("tenant-b")
LOCAL_PROGRAM = fixture_id("program-a")
FOREIGN_PROGRAM = fixture_id("program-b")
UNKNOWN_PROGRAM = fixture_id("unknown-program")
INSTRUMENT_VERSION = fixture_id("instrument-version-a")
SKILL_VERSION = fixture_id("skill-version-a")
LOCAL_COHORTS = f"{PROGRAMS}/{LOCAL_PROGRAM}/cohorts"
PROGRAM_REQUIRED = ("program_code", "program_version", "title_ar", "title_en")
COHORT_REQUIRED = ("cohort_code", "period_start", "period_end")

PROGRAM_BODY = {
    "program_code": "L2-RED",
    "program_version": "1",
    "title_ar": "برنامج اصطناعي للاختبار",
    "title_en": "Synthetic Training Program",
    "purpose": "L2 contract verification",
    "type": "training",
}
COHORT_BODY = {
    "cohort_code": "L2-COHORT",
    "period_start": "2030-01-10",
    "period_end": "2030-02-10",
    "declared_versions": [INSTRUMENT_VERSION, SKILL_VERSION],
}


class FixtureRows(MutableMapping):
    """Edit disposable fixture rows, using the active transaction for injected faults."""

    def __init__(self, fixture, cohort):
        self.fixture = fixture
        self.cohort = cohort

    def __getitem__(self, key):
        with self.fixture.fixture_sql() as sql:
            row = _resource(sql, self.cohort, *key)
        if row is None:
            raise KeyError(key)
        return row

    def __setitem__(self, key, row):
        with self.fixture.fixture_sql() as sql:
            sql.execute("INSERT OR REPLACE INTO resource VALUES (?, ?, ?, ?)",
                        (self.cohort, *key, dumps(row)))

    def __delitem__(self, key):
        with self.fixture.fixture_sql() as sql:
            if not sql.execute("DELETE FROM resource WHERE (kind, tenant, id) = (?, ?, ?)",
                               (self.cohort, *key)).rowcount:
                raise KeyError(key)

    def __iter__(self):
        with self.fixture.fixture_sql() as sql:
            return iter(sql.execute("SELECT tenant, id FROM resource WHERE kind = ?",
                                    (self.cohort,)).fetchall())

    def __len__(self):
        return sum(1 for _ in self)

    def __deepcopy__(self, memo):
        return deepcopy(dict(self), memo)


class ProgramCreateContracts(unittest.TestCase):
    def setUp(self):
        self.access_audit = []
        self.audit_hook = None
        self.active_sql = None
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = create_local_program_store(temp.name)
        self.original_append = self.store.append_detail
        self.store.append_detail = self.append_detail
        self.fixture_password = token_urlsafe(24)
        self.now = NOW
        self.audit_blocked = None
        identities = {
            handle: session.Identity(tenant, fixture_id(handle), role, 1)
            for handle, tenant, role in (
                ("manager-a", TENANT_A, Role.TRAINING_MANAGER),
                ("manager-peer-a", TENANT_A, Role.TRAINING_MANAGER),
                ("manager-b", TENANT_B, Role.TRAINING_MANAGER),
                ("admin-a", TENANT_A, Role.ORG_ADMIN),
            )
        }
        self.identities_by_key = {
            (identity.tenant_id, identity.user_id): identity for identity in identities.values()
        }
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(
                idle_lifetime=timedelta(minutes=10),
                absolute_lifetime=timedelta(hours=1),
                pre_session_lifetime=timedelta(minutes=2),
                reauthentication_window=timedelta(minutes=1),
                mfa_option=session.MfaOption.TOTP,
                http_only=True,
                secure=True,
                same_site="Strict",
                same_site_exception=None,
                allowed_origins=frozenset({ORIGIN}),
                allow_referer_fallback=False,
                referer_fallback_reference=None,
            ),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: self.identities_by_key.get((tenant, user)),
            authenticate=lambda handle, password: (
                identities.get(handle) if password == self.fixture_password else None
            ),
            reauthenticate_identity=lambda identity, password: password == self.fixture_password,
            verify_factor=lambda identity, option, proof: proof == "L2-fixture-factor",
            record_event=self.access_audit.append,
        )
        self.manager_a = self.sign_in("manager-a")
        self.manager_b = self.sign_in("manager-b")
        self.admin_a = self.sign_in("admin-a")
        self.programs = FixtureRows(self, False)
        self.programs.update({
            (tenant, program): {
                **PROGRAM_BODY, "id": program, "program_code": code, "status": "active",
            }
            for tenant, program, code in (
                (TENANT_A, LOCAL_PROGRAM, "L2-EXISTING-A"),
                (TENANT_B, FOREIGN_PROGRAM, "L2-EXISTING-B"),
            )
        })
        self.cohorts = FixtureRows(self, True)
        for tenant, program in ((TENANT_A, LOCAL_PROGRAM), (TENANT_B, FOREIGN_PROGRAM)):
            for version in COHORT_BODY["declared_versions"]:
                self.change_version(tenant, program, version, add=True)
        try:
            adapter = import_module(MODULE)
        except ModuleNotFoundError as error:
            if error.name != MODULE:
                raise
            raise self.failureException(
                "Red: the M03 P-02/P-07 creation HTTP entry point is missing."
            ) from None
        self.handler = adapter.create_program_create_handler(
            access=LocalProgramCreateAccess(self.sessions, self.record_audit),
            clock=lambda: self.now,
            store=self.store,
            replay_ttl=timedelta(minutes=5),
        )

    def record_audit(self, event):
        if event.event_type == self.audit_blocked:
            raise OSError("Synthetic audit sink unavailable")
        self.access_audit.append(event)

    def append_detail(self, sql, event):
        if event.event_type == self.audit_blocked:
            raise OSError("Synthetic audit sink unavailable")
        self.original_append(sql, event)
        self.active_sql = sql
        try:
            if self.audit_hook is not None:
                result = self.audit_hook(event)
                if result is not None and result is not True:
                    raise OSError("Synthetic audit sink rejected the event")
        finally:
            self.active_sql = None

    @contextmanager
    def fixture_sql(self):
        if self.active_sql is not None:
            yield self.active_sql
        else:
            with self.store.connection() as sql:
                yield sql

    def change_version(self, tenant, parent, version, *, add=False):
        with self.fixture_sql() as sql:
            statement = ("INSERT INTO declared_version VALUES (?, ?, ?)" if add else
                         "DELETE FROM declared_version WHERE (tenant, parent, id) = (?, ?, ?)")
            sql.execute(statement, (tenant, parent, version))

    @property
    def audit(self):
        output = self.access_audit.copy()
        for path in (self.store.primary, self.store.denials):
            with self.store.connection(path) as sql:
                for (content,) in sql.execute("SELECT content FROM program_audit_detail ORDER BY rowid"):
                    event = loads(content)
                    event["outcome"] = AuditOutcome(event["outcome"])
                    output.append(SimpleNamespace(**event))
        return output

    @property
    def replays(self):
        with self.store.connection() as sql:
            return {tuple(row[:5]): tuple(row[5:]) for row in sql.execute("SELECT * FROM replay")}

    def sign_in(self, handle):
        pre = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre.identifier,
            handle=handle,
            password=self.fixture_password,
            proof=session.RequestProof(pre.csrf_token, ORIGIN, None, "same-origin"),
        )
        self.assertIs(result.status, session.SessionStatus.MFA_PENDING)
        pending = result.session
        result = self.sessions.complete_mfa(
            pending.identifier,
            "L2-fixture-factor",
            session.RequestProof(pending.csrf_token, ORIGIN, None, "same-origin"),
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def post(self, path, body, actor, *, language="en", key=AUTO_KEY, csrf=None, overrides=None):
        headers = {
            "Accept-Language": language,
            "Content-Type": "application/json",
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
        }
        if key is not None:
            headers["Idempotency-Key"] = str(uuid4()) if key is AUTO_KEY else key
        if actor is not None:
            headers.update({
                "Cookie": f"__Host-qisha_session={actor.identifier}",
                "X-CSRF-Token": actor.csrf_token if csrf is None else csrf,
            })
        headers.update(overrides or {})
        status, output_headers, response = self.handler("POST", path, headers, deepcopy(body))
        return status, {name.lower(): value for name, value in output_headers.items()}, response

    def assert_created(self, result, expected):
        status, headers, body = result
        self.assertEqual(status, 201)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/json")
        self.assertIn("no-store", headers["cache-control"].lower())
        self.assertEqual(str(UUID(body["id"])), body["id"])
        for key, value in expected.items():
            self.assertEqual(body[key], value, key)
        self.assertNotIn("tenant_id", body)
        if "meta" in body:
            self.assertEqual(body["meta"]["privacy_level"], "L2")
            self.assertIs(body["meta"]["synthetic"], True)
        return body["id"]

    def assert_problem(self, result, expected_status, code=None):
        status, headers, body = result
        self.assertEqual(status, expected_status)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertEqual(body["status"], expected_status)
        if code is not None:
            self.assertEqual(body["code"], code)
        self.assertTrue(body["request_id"])
        return headers, body

    def assert_rejected_without_write(self, path, body, actor, status, code=None, *, language="en"):
        before = deepcopy((self.programs, self.cohorts))
        result = self.post(path, body, actor, language=language)
        problem = self.assert_problem(result, status, code)
        self.assertEqual((self.programs, self.cohorts), before)
        return problem

    def test_training_manager_creates_bilingual_program_in_session_tenant(self):
        before = set(self.programs)
        for tenant, actor in ((TENANT_A, self.manager_a), (TENANT_B, self.manager_b)):
            with self.subTest(tenant=tenant):
                program_id = self.assert_created(self.post(PROGRAMS, PROGRAM_BODY, actor), PROGRAM_BODY)
                before.add((tenant, program_id))
                self.assertEqual(set(self.programs), before)
                row = self.programs[tenant, program_id]
                for field in ("title_ar", "title_en"):
                    self.assertEqual(row[field], PROGRAM_BODY[field])

    def test_training_manager_creates_cohort_under_the_local_program(self):
        cohort_id = self.assert_created(
            self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a),
            {**COHORT_BODY, "program_id": LOCAL_PROGRAM},
        )
        self.assertEqual(set(self.cohorts), {(TENANT_A, cohort_id)})
        self.assertEqual(self.cohorts[TENANT_A, cohort_id]["program_id"], LOCAL_PROGRAM)

    def test_new_program_can_be_used_as_the_cohort_parent(self):
        program_id = self.assert_created(
            self.post(PROGRAMS, PROGRAM_BODY, self.manager_a), PROGRAM_BODY
        )
        payload = {key: COHORT_BODY[key] for key in COHORT_REQUIRED}
        cohort_id = self.assert_created(
            self.post(f"{PROGRAMS}/{program_id}/cohorts", payload, self.manager_a),
            {**payload, "program_id": program_id},
        )
        self.assertEqual(self.cohorts[TENANT_A, cohort_id]["program_id"], program_id)

    def test_program_rejects_each_missing_required_field(self):
        for field in PROGRAM_REQUIRED:
            with self.subTest(field=field):
                payload = dict(PROGRAM_BODY)
                del payload[field]
                _, problem = self.assert_rejected_without_write(
                    PROGRAMS, payload, self.manager_a, 422, "validation_failed"
                )
                self.assertIn({"pointer": f"/{field}", "code": "required"}, problem["errors"])

    def test_cohort_rejects_each_missing_required_field(self):
        for field in COHORT_REQUIRED:
            with self.subTest(field=field):
                payload = dict(COHORT_BODY)
                del payload[field]
                _, problem = self.assert_rejected_without_write(
                    LOCAL_COHORTS, payload, self.manager_a, 422, "validation_failed"
                )
                self.assertIn({"pointer": f"/{field}", "code": "required"}, problem["errors"])

    def test_cohort_rejects_foreign_program_like_an_unknown_program(self):
        payload = {key: COHORT_BODY[key] for key in COHORT_REQUIRED}
        for language in ("ar", "en"):
            with self.subTest(language=language):
                problems = []
                for program_id in (FOREIGN_PROGRAM, UNKNOWN_PROGRAM):
                    headers, problem = self.assert_rejected_without_write(
                        f"{PROGRAMS}/{program_id}/cohorts", payload,
                        self.manager_a, 404, "not_found", language=language,
                    )
                    self.assertIn("no-store", headers["cache-control"].lower())
                    self.assertNotIn("etag", headers)
                    self.assertEqual(set(problem), {"type", "title", "status", "code", "request_id"})
                    self.assertNotIn(program_id, dumps(problem))
                    self.assertNotIn(TENANT_B, dumps(problem))
                    problems.append({**problem, "request_id": len(problem["request_id"])})
                self.assertEqual(problems[0], problems[1])

    def test_create_rejects_a_tenant_supplied_by_the_client(self):
        for path, body in ((PROGRAMS, PROGRAM_BODY), (LOCAL_COHORTS, COHORT_BODY)):
            with self.subTest(path=path):
                _, problem = self.assert_rejected_without_write(
                    path, {**body, "tenant_id": TENANT_B}, self.manager_a,
                    422, "field_not_permitted",
                )
                self.assertIn({"pointer": "/tenant_id", "code": "not_permitted"}, problem["errors"])
                self.assertNotIn(TENANT_B, dumps(problem))

    def test_create_denies_org_admin_with_read_only_r03_policy(self):
        for path, body in ((PROGRAMS, PROGRAM_BODY), (LOCAL_COHORTS, COHORT_BODY)):
            with self.subTest(path=path):
                self.assert_rejected_without_write(path, body, self.admin_a, 403)

    def test_create_requires_an_authenticated_session(self):
        for path, body in ((PROGRAMS, PROGRAM_BODY), (LOCAL_COHORTS, COHORT_BODY)):
            with self.subTest(path=path):
                self.assert_rejected_without_write(path, body, None, 401)

    def test_program_replay_returns_current_safe_projection_and_conflict_is_generic(self):
        key = str(uuid4())
        first = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        resource_id = self.assert_created(first, PROGRAM_BODY)
        self.assertNotIn("idempotent-replayed", first[1])
        row = self.programs[TENANT_A, resource_id]
        row.update({"purpose": "Updated synthetic purpose", "version": 2, "internal_note": "L2 private"})
        self.programs[TENANT_A, resource_id] = row
        before = deepcopy(self.programs)
        repeated = self.post(
            PROGRAMS, dict(reversed(list(PROGRAM_BODY.items()))), self.manager_a, key=key
        )
        self.assertEqual(
            self.assert_created(repeated, {"purpose": row["purpose"], "version": 2}), resource_id,
        )
        self.assertEqual(repeated[1]["idempotent-replayed"], "true")
        self.assertNotIn("internal_note", repeated[2])
        _, problem = self.assert_problem(self.post(
            PROGRAMS, {**PROGRAM_BODY, "title_en": "Changed synthetic title"},
            self.manager_a, key=key,
        ), 409, "idempotency_key_reused")
        self.assertNotIn("Changed synthetic title", dumps(problem))
        self.assertEqual(self.programs, before)
        self.assertEqual(sum(event.event_type == "program.created" for event in self.audit), 1)

    def test_cohort_replay_is_scoped_to_target_and_reauthorizes_parent(self):
        key = str(uuid4())
        second_parent = self.assert_created(
            self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key), PROGRAM_BODY
        )
        second_path = f"{PROGRAMS}/{second_parent}/cohorts"
        body = {field: COHORT_BODY[field] for field in COHORT_REQUIRED}
        one = self.post(LOCAL_COHORTS, body, self.manager_a, key=key)
        two = self.post(second_path, body, self.manager_a, key=key)
        self.assertNotEqual(one[2]["id"], two[2]["id"])
        replay = self.post(LOCAL_COHORTS, {**body, "declared_versions": []}, self.manager_a, key=key)
        self.assertEqual(self.assert_created(replay, body), one[2]["id"])
        self.assertEqual(replay[1]["idempotent-replayed"], "true")
        self.assertEqual(len(self.cohorts), 2)
        del self.programs[TENANT_A, LOCAL_PROGRAM]
        self.assert_problem(self.post(LOCAL_COHORTS, body, self.manager_a, key=key), 404, "not_found")
        self.assertEqual(len(self.cohorts), 2)
        self.assertEqual(sum(event.event_type == "cohort.created" for event in self.audit), 2)

    def test_keys_are_separate_by_tenant_and_actor(self):
        key = str(uuid4())
        one = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        two = self.post(PROGRAMS, PROGRAM_BODY, self.manager_b, key=key)
        peer = self.sign_in("manager-peer-a")
        other_body = {**PROGRAM_BODY, "program_code": "L2-PEER"}
        three = self.post(PROGRAMS, other_body, peer, key=key)
        self.assertEqual(len({
            self.assert_created(one, PROGRAM_BODY),
            self.assert_created(two, PROGRAM_BODY),
            self.assert_created(three, other_body),
        }), 3)

    def test_replay_rechecks_csrf_role_and_session(self):
        key = str(uuid4())
        self.assert_created(self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key), PROGRAM_BODY)
        before = deepcopy(self.programs)
        self.assert_problem(self.post(
            PROGRAMS, PROGRAM_BODY, self.manager_a, key=key, csrf="L2-invalid-proof"
        ), 403, "csrf_rejected")
        self.assert_problem(self.post(PROGRAMS, PROGRAM_BODY, self.admin_a, key=key), 403, "forbidden")
        self.sessions.revoke_session(self.manager_a.identifier)
        self.assert_problem(self.post(
            PROGRAMS, PROGRAM_BODY, self.manager_a, key=key
        ), 401, "unauthenticated")
        self.assertEqual(self.programs, before)

    def test_expired_key_cannot_recreate_even_if_resource_is_missing(self):
        key = str(uuid4())
        first = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        resource_id = self.assert_created(first, PROGRAM_BODY)
        del self.programs[TENANT_A, resource_id]
        before = deepcopy(self.programs)
        self.now += timedelta(minutes=5)
        for _ in range(2):
            self.assert_problem(
                self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key), 409, "state_conflict"
            )
        self.assertEqual(list(self.replays.values()), [(None, None, None)])
        self.assertEqual(self.programs, before)

    def test_simultaneous_retries_create_one_resource(self):
        key = str(uuid4())
        barrier = Barrier(2, timeout=5)

        def send():
            barrier.wait()
            return self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(send)
            second = executor.submit(send)
            responses = (first.result(timeout=10), second.result(timeout=10))
        self.assertEqual(len({self.assert_created(result, PROGRAM_BODY) for result in responses}), 1)
        self.assertCountEqual([result[1].get("idempotent-replayed") for result in responses], [None, "true"])
        self.assertEqual(sum(event.event_type == "program.created" for event in self.audit), 1)

    def test_failed_success_audit_leaves_no_write_or_replay(self):
        key = str(uuid4())
        before = deepcopy(self.programs)
        self.audit_blocked = "program.created"
        self.assert_problem(self.post(
            PROGRAMS, PROGRAM_BODY, self.manager_a, key=key
        ), 503, "unavailable")
        self.assertEqual(self.programs, before)
        self.audit_blocked = None
        result = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        self.assert_created(result, PROGRAM_BODY)
        self.assertNotIn("idempotent-replayed", result[1])

    def test_partial_append_and_commit_failure_roll_back_creation_and_replay(self):
        for path, body, creation in ((PROGRAMS, PROGRAM_BODY, "program.created"),
                                     (LOCAL_COHORTS, COHORT_BODY, "cohort.created")):
            for target in (creation, "programs.create_replayed"):
                with self.subTest(target=path, event=target):
                    payload = dict(body)
                    code_field = "program_code" if path == PROGRAMS else "cohort_code"
                    payload[code_field] = str(uuid4())
                    key = str(uuid4())
                    if target != creation:
                        self.assert_created(self.post(path, payload, self.manager_a, key=key), payload)

                    def committed_state():
                        with self.store.connection() as reader:
                            return tuple(reader.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                                         for table in ("resource", "replay", "audit_event",
                                                       "program_audit_detail"))

                    before = committed_state()
                    inspected = []

                    def fail_after_append(event):
                        if event.event_type != target:
                            return
                        for table, column in (("audit_event", "physical_attempt_id"),
                                              ("program_audit_detail", "event_id")):
                            row = self.active_sql.execute(
                                f"SELECT 1 FROM {table} WHERE {column} = ?", (event.event_id,)
                            ).fetchone()
                            self.assertEqual(row, (1,))
                        self.assertEqual(committed_state(), before)
                        inspected.append(event.event_id)
                        raise OSError("Synthetic failure after both audit writes")

                    with patch.object(self, "audit_hook", fail_after_append):
                        self.assert_problem(
                            self.post(path, payload, self.manager_a, key=key), 503, "unavailable")
                    self.assertEqual(len(inspected), 1)
                    self.assertEqual(committed_state(), before)

                    with self.store.connection() as sql:
                        sql.executescript("""
                            CREATE TABLE commit_parent (id INTEGER PRIMARY KEY);
                            CREATE TABLE commit_child (
                                id INTEGER REFERENCES commit_parent(id) DEFERRABLE INITIALLY DEFERRED
                            );
                            CREATE TRIGGER fail_commit AFTER INSERT ON program_audit_detail
                            BEGIN INSERT INTO commit_child VALUES (1); END;
                        """)
                    deferred = []

                    def see_deferred_failure(event):
                        if event.event_type == target:
                            inspected.append(event.event_id)
                            deferred.extend(self.active_sql.execute("PRAGMA foreign_key_check").fetchall())

                    with patch.object(self, "audit_hook", see_deferred_failure):
                        self.assert_problem(
                            self.post(path, payload, self.manager_a, key=key), 503, "unavailable")
                    self.assertEqual(len(deferred), 1)
                    self.assertEqual(len(inspected), 2)
                    self.assertEqual(deferred[0][0], "commit_child")
                    self.assertEqual(committed_state(), before)
                    with self.store.connection() as sql:
                        self.assertEqual(sql.execute("SELECT count(*) FROM commit_child").fetchone(), (0,))
                        sql.executescript("DROP TRIGGER fail_commit; DROP TABLE commit_child; "
                                          "DROP TABLE commit_parent;")
                    with self.store.connection(self.store.denials) as sql:
                        chain = verify_chain(sql, TENANT_A, "denial")
                        self.assertGreaterEqual(chain.seq, 2)
                        for attempt_id in inspected:
                            self.assertIsNotNone(sql.execute(
                                "SELECT 1 FROM program_audit_detail WHERE event_id = ?", (attempt_id,)
                            ).fetchone())
                    result = self.post(path, payload, self.manager_a, key=key)
                    self.assert_created(result, payload)
                    self.assertEqual(result[1].get("idempotent-replayed"),
                                     "true" if target != creation else None)

    def test_independent_handlers_share_one_creation_transaction(self):
        peer = ProgramCreateContracts()
        self.addCleanup(peer.doCleanups)
        peer.setUp()
        peer.handler = import_module(MODULE).create_program_create_handler(
            access=peer.handler.access, clock=lambda: peer.now, store=self.store)
        key = str(uuid4())
        start = Barrier(2, timeout=5)

        def send(fixture):
            start.wait()
            return fixture.post(LOCAL_COHORTS, COHORT_BODY, fixture.manager_a, key=key)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = tuple(executor.map(send, (self, peer), timeout=10))
        self.assertEqual(self.assert_created(first, COHORT_BODY), self.assert_created(second, COHORT_BODY))
        self.assertCountEqual([first[1].get("idempotent-replayed"),
                               second[1].get("idempotent-replayed")], [None, "true"])
        self.assertEqual(len(self.store.cohorts), 1)
        self.assertEqual(len(self.replays), 1)
        with self.store.connection() as sql:
            self.assertEqual(verify_chain(sql, TENANT_A, "success").seq, 2)

    def test_disturbed_audit_detail_blocks_new_material_action(self):
        self.assert_created(self.post(PROGRAMS, PROGRAM_BODY, self.manager_a), PROGRAM_BODY)
        with self.store.connection() as sql:
            sql.execute("DROP TRIGGER program_audit_no_update")
            sql.execute("UPDATE program_audit_detail SET content = '{}'")
        before = self.replays
        self.assert_problem(self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a), 503, "unavailable")
        self.assertEqual(dict(self.cohorts), {})
        self.assertEqual(self.replays, before)
        with self.store.connection() as sql:
            self.assertEqual(verify_chain(sql, TENANT_A, "success").seq, 1)

    def test_creation_validation_and_duplicate_leave_rows_untouched(self):
        checks = (
            (PROGRAMS, {**PROGRAM_BODY, "title_ar": " "}, 422, "validation_failed"),
            (LOCAL_COHORTS, {**COHORT_BODY, "period_end": "2030-01-10"}, 422, "validation_failed"),
            (LOCAL_COHORTS, {**COHORT_BODY, "declared_versions": [UNKNOWN_PROGRAM]}, 422, "validation_failed"),
            (PROGRAMS, {**PROGRAM_BODY, "program_code": "L2-EXISTING-A"}, 409, "state_conflict"),
        )
        for path, body, status, code in checks:
            with self.subTest(path=path, code=code):
                self.assert_rejected_without_write(path, body, self.manager_a, status, code)
        self.assert_created(self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a), COHORT_BODY)
        self.assert_rejected_without_write(
            LOCAL_COHORTS, COHORT_BODY, self.manager_a, 409, "state_conflict"
        )

    def test_invalid_and_missing_keys_are_rejected(self):
        before = deepcopy(self.programs)
        for key in (None, "", "L2-invalid-key"):
            with self.subTest(key=key):
                self.assert_problem(
                    self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key),
                    400, "malformed_request",
                )
        self.assertEqual(self.programs, before)

    def test_replay_records_one_safe_attempt_and_audit_failure_allows_retry(self):
        key = str(uuid4())
        result = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        resource_id = self.assert_created(result, PROGRAM_BODY)
        snapshot = deepcopy(self.programs), dict(self.replays)
        self.audit_blocked = "programs.create_replayed"
        self.assert_problem(self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key), 503, "unavailable")
        self.assertEqual((self.programs, self.replays), snapshot)
        self.audit_blocked = None
        replay = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        self.assertEqual(self.assert_created(replay, PROGRAM_BODY), resource_id)
        self.assertEqual(replay[1]["idempotent-replayed"], "true")
        attempts = [event for event in self.audit if event.event_type in {"program.created", "programs.create_replayed"}]
        self.assertEqual([event.event_type for event in attempts], ["program.created", "programs.create_replayed"])
        self.assertNotEqual(attempts[0].event_id, attempts[1].event_id)
        self.assertEqual(attempts[1].resource_id, resource_id)
        for value in (key, PROGRAM_BODY["title_en"], self.manager_a.identifier):
            self.assertNotIn(value, repr(attempts[1]))

    def test_live_replay_rejects_missing_and_malformed_rows_in_both_languages(self):
        key = str(uuid4())
        result = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key)
        resource_id = result[2]["id"]
        row = self.programs.pop((TENANT_A, resource_id))
        for language, title in (("en", "Not found"), ("ar", "غير موجود")):
            missing = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key, language=language)
            self.assert_problem(missing, 404, "not_found")
            self.assertEqual(missing[2]["title"], title)
            for change in ({"tenant_id": TENANT_B}, {"title_en": {"secret": "hidden"}},
                           {"title_ar": " "}, {"version": True}, {"id": FOREIGN_PROGRAM},
                           {"status": "unknown"}, {"purpose": "\ud800"}):
                self.programs[TENANT_A, resource_id] = row | change
                denied = self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, key=key, language=language)
                self.assert_problem(denied, 404, "not_found")
                self.assertEqual(denied[1], missing[1])
                self.assertEqual({k: v for k, v in denied[2].items() if k != "request_id"},
                                 {k: v for k, v in missing[2].items() if k != "request_id"})
            self.programs.pop((TENANT_A, resource_id))

    def test_malformed_or_unavailable_cohort_replay_cannot_publish(self):
        key = str(uuid4())
        cohort_id = self.assert_created(self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a, key=key),
                                        COHORT_BODY)
        row = self.cohorts[TENANT_A, cohort_id].copy()
        for change in ({"program_id": FOREIGN_PROGRAM}, {"period_end": "2030-01-01"},
                       {"declared_versions": [INSTRUMENT_VERSION, INSTRUMENT_VERSION]},
                       {"declared_versions": [{"private": "hidden"}]}):
            with self.subTest(change=change):
                self.cohorts[TENANT_A, cohort_id] = row | change
                self.assert_problem(self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a, key=key),
                                    404, "not_found")
        self.cohorts[TENANT_A, cohort_id] = row
        self.change_version(TENANT_A, LOCAL_PROGRAM, INSTRUMENT_VERSION)
        self.assert_problem(self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a, key=key),
                            409, "state_conflict")

    def test_archived_and_malformed_parents_are_ineligible(self):
        row = self.programs[TENANT_A, LOCAL_PROGRAM].copy()
        self.programs[TENANT_A, LOCAL_PROGRAM] = row | {"status": "archived"}
        self.assert_rejected_without_write(LOCAL_COHORTS, COHORT_BODY, self.manager_a, 409, "state_conflict")
        for invalid in ([], row | {"id": FOREIGN_PROGRAM}, row | {"tenant_id": TENANT_B},
                        row | {"status": None}, row | {"title_ar": []}):
            self.programs[TENANT_A, LOCAL_PROGRAM] = invalid
            self.assert_rejected_without_write(LOCAL_COHORTS, COHORT_BODY, self.manager_a, 404, "not_found")

    def test_session_withdrawal_at_either_audit_boundary_prevents_creation(self):
        for event_type in ("access.decision", "program.created"):
            with self.subTest(event_type=event_type):
                cookie = self.sign_in("manager-a")
                programs, replays = deepcopy(self.programs), dict(self.replays)
                previous = self.record_audit

                def revoke(event):
                    if event.event_type == "access.decision":
                        previous(event)
                    if event.event_type == event_type:
                        self.sessions.revoke_session(cookie.identifier)

                with patch.object(self.handler.access, "record_audit", revoke), patch.object(
                    self, "audit_hook", revoke,
                ):
                    self.assert_problem(self.post(PROGRAMS, PROGRAM_BODY, cookie), 401, "unauthenticated")
                self.assertEqual((self.programs, self.replays), (programs, replays))
                self.assertFalse(any(event.event_type == "program.created" for event in self.audit))

    def test_replay_publication_checks_session_expiry_and_current_resource(self):
        for fault, expected in (("revoke", (401, "unauthenticated")),
                                ("expire", (409, "state_conflict")), ("delete", (404, "not_found"))):
            with self.subTest(fault=fault):
                cookie = self.sign_in("manager-a")
                key = str(uuid4())
                body = {**PROGRAM_BODY, "program_code": f"L2-{fault}"}
                resource_id = self.assert_created(self.post(PROGRAMS, body, cookie, key=key), body)

                def change(event):
                    if event.event_type == "programs.create_replayed":
                        if fault == "revoke":
                            self.sessions.revoke_session(cookie.identifier)
                        elif fault == "expire":
                            self.now += timedelta(minutes=5)
                        else:
                            self.programs.pop((TENANT_A, resource_id))

                with patch.object(self, "audit_hook", change):
                    denied = self.post(PROGRAMS, body, cookie, key=key)
                self.assert_problem(denied, *expected)
                self.assertNotIn("idempotent-replayed", denied[1])
                self.assertFalse(any(event.event_type == "programs.create_replayed" for event in self.audit))
                self.assertIn((TENANT_A, resource_id), self.programs)

    def test_parent_and_declared_versions_rechecked_after_audit(self):
        row = self.programs[TENANT_A, LOCAL_PROGRAM].copy()
        for fault, expected in (("parent", (404, "not_found")), ("version", (409, "state_conflict"))):
            with self.subTest(fault=fault):
                def change(event):
                    if event.event_type == "cohort.created":
                        if fault == "parent":
                            self.programs.pop((TENANT_A, LOCAL_PROGRAM))
                        else:
                            self.change_version(TENANT_A, LOCAL_PROGRAM, INSTRUMENT_VERSION)

                with patch.object(self, "audit_hook", change):
                    self.assert_problem(self.post(LOCAL_COHORTS, COHORT_BODY, self.manager_a), *expected)
                self.assertEqual((self.cohorts, self.replays), ({}, {}))
                self.assertEqual(self.programs[TENANT_A, LOCAL_PROGRAM], row)
                self.assertFalse(any(event.event_type == "cohort.created" for event in self.audit))

    def test_expired_epoch_changed_and_role_switched_sessions_are_denied(self):
        key = (TENANT_A, fixture_id("manager-a"))
        identity = self.identities_by_key[key]
        for change in ({"auth_epoch": 2}, {"role": Role.ORG_ADMIN}):
            with self.subTest(change=change):
                self.identities_by_key[key] = identity
                cookie = self.sign_in("manager-a")
                self.identities_by_key[key] = replace(identity, **change)
                self.assert_rejected_without_write(PROGRAMS, PROGRAM_BODY, cookie, 401, "unauthenticated")
        self.identities_by_key[key] = identity
        cookie = self.sign_in("manager-a")
        self.now += timedelta(hours=2)
        self.assert_rejected_without_write(PROGRAMS, PROGRAM_BODY, cookie, 401, "unauthenticated")

    def test_invalid_cookie_origin_referer_media_and_query(self):
        cookie = f"__Host-qisha_session={self.manager_a.identifier}"
        for overrides, code in (
            ({"COOKIE": cookie}, (400, "malformed_request")),
            ({"Cookie": f"{cookie}; {cookie}"}, (401, "unauthenticated")),
            ({"Cookie": f"{cookie}; invalid"}, (401, "unauthenticated")),
            ({"Origin": "https://other.example.test"}, (403, "csrf_rejected")),
            ({"Origin": "", "Referer": ORIGIN + "/path"}, (403, "csrf_rejected")),
            ({"Content-Type": "text/plain"}, (415, "unsupported_media_type")),
            ({"X-Request": "bad\r\nvalue"}, (400, "malformed_request")),
        ):
            with self.subTest(overrides=overrides):
                self.assert_problem(self.post(PROGRAMS, PROGRAM_BODY, self.manager_a, overrides=overrides), *code)
        for query in ("tenant_id=other", "a=1&a=2"):
            self.assert_problem(self.post(f"{PROGRAMS}?{query}", PROGRAM_BODY, self.manager_a),
                                400, "unknown_parameter")

    def test_input_schema_bounds_controls_bad_dates_and_version_uniqueness(self):
        for body in ([], {1: "unexpected"}, {**PROGRAM_BODY, "\ud800": "value"},
                     {**PROGRAM_BODY, "title_en": "hidden\x00text"},
                     {**PROGRAM_BODY, "title_ar": "\ud800"},
                     {**PROGRAM_BODY, "title_en": "x" * 201}):
            self.assert_rejected_without_write(PROGRAMS, body, self.manager_a, 422, "validation_failed")
        for field in ("owner_id", "status", "internal_note"):
            self.assert_rejected_without_write(PROGRAMS, {**PROGRAM_BODY, field: "forbidden"},
                                               self.manager_a, 422, "field_not_permitted")
        boundary = {**PROGRAM_BODY, "program_code": "c" * 40, "program_version": "v" * 20,
                    "title_ar": "ع" * 200, "title_en": "x" * 200, "purpose": "p" * 2000, "type": "t" * 60}
        self.assert_created(self.post(PROGRAMS, boundary, self.manager_a), boundary)
        for delta in ({"period_start": "2030-02-30"}, {"period_end": "20300210"},
                      {"declared_versions": [INSTRUMENT_VERSION, INSTRUMENT_VERSION.upper()]},
                      {"declared_versions": [False]}, {"cohort_code": "x" * 41}):
            self.assert_rejected_without_write(LOCAL_COHORTS, {**COHORT_BODY, **delta},
                                               self.manager_a, 422, "validation_failed")

    def test_authority_provider_exceptions_and_missing_obligations_are_sanitized(self):
        policy = import_module("qisha.modules.m02.policy")
        for malformed in (None, SimpleNamespace(decision=policy.Decision.PERMIT),
                          __import__("unittest.mock", fromlist=["Mock"]).Mock(
                              spec=policy.PolicyResult,
                              decision=policy.Decision.PERMIT,
                              reason_code=policy.ReasonCode.PERMITTED,
                              policy_version=policy.POLICY_VERSION,
                              obligations=None)):
            with patch.object(policy, "authorize", return_value=malformed):
                self.assert_rejected_without_write(PROGRAMS, PROGRAM_BODY, self.manager_a, 503, "unavailable")
        with patch.object(policy, "authorize", side_effect=RuntimeError("private evidence")):
            _, body = self.assert_rejected_without_write(PROGRAMS, PROGRAM_BODY, self.manager_a, 503, "unavailable")
        self.assertNotIn("private evidence", dumps(body))

    def test_failed_or_malformed_audit_acknowledgements_never_publish(self):
        for acknowledgement in (False, {}, 0):
            for body in (PROGRAM_BODY, {**PROGRAM_BODY, "title_ar": ""}):
                with patch.object(self, "audit_hook", lambda event: acknowledgement):
                    self.assert_rejected_without_write(PROGRAMS, body, self.manager_a, 503, "unavailable")
                self.assertEqual(self.replays, {})

    def test_concurrent_conflicts_and_independent_creates(self):
        def race(target, bodies, keys):
            start = Barrier(2, timeout=5)

            def post(body, key):
                start.wait()
                return self.post(target, body, self.manager_a, key=key)

            with ThreadPoolExecutor(max_workers=2) as pool:
                pending = [pool.submit(post, body, key) for body, key in zip(bodies, keys)]
                return [future.result(timeout=10) for future in pending]

        shared = str(uuid4())
        result = race(PROGRAMS, [PROGRAM_BODY, {**PROGRAM_BODY, "title_en": "Different"}], [shared, shared])
        self.assertCountEqual([entry[0] for entry in result], [201, 409])
        self.assertEqual(next(entry[2]["code"] for entry in result if entry[0] != 201), "idempotency_key_reused")
        result = race(LOCAL_COHORTS, [COHORT_BODY, COHORT_BODY], [str(uuid4()), str(uuid4())])
        self.assertCountEqual([entry[0] for entry in result], [201, 409])
        result = race(LOCAL_COHORTS, [dict(COHORT_BODY, cohort_code="One"), dict(COHORT_BODY, cohort_code="Two")],
                      [str(uuid4()), str(uuid4())])
        self.assertEqual([entry[0] for entry in result], [201, 201])
        self.assertEqual(len(self.cohorts), 3)
        self.assertEqual(len(self.replays), 4)
        self.assertEqual(sum(event.event_type == "cohort.created" for event in self.audit), 3)

    def test_created_rows_work_with_existing_read_handler_and_tenant_scope(self):
        program_id = self.assert_created(self.post(PROGRAMS, PROGRAM_BODY, self.manager_a), PROGRAM_BODY)
        cohort_body = {**COHORT_BODY, "declared_versions": []}
        cohort_id = self.assert_created(self.post(f"{PROGRAMS}/{program_id}/cohorts", cohort_body,
                                                  self.manager_a), cohort_body)
        read_module = import_module("qisha.modules.m03.program_read_http")

        def scope(token):
            identity = self.sessions.current(token)
            return SimpleNamespace(tenant_id=identity.tenant_id,
                                   program_ids=frozenset({program_id}), cohort_ids=frozenset({cohort_id}))

        read = read_module.create_program_read_handler(resolve_session=scope, programs=self.store.programs,
                                                        cohorts=self.store.cohorts)
        for path, expected in (
            (f"{PROGRAMS}/{program_id}", {**PROGRAM_BODY, "status": "active", "version": 1}),
            (f"/api/v1/cohorts/{cohort_id}", {**cohort_body, "program_id": program_id, "version": 1}),
        ):
            status, _, body = read("GET", path, {"Cookie": f"__Host-qisha_session={self.manager_a.identifier}"})
            self.assertEqual(status, 200)
            for field, value in expected.items():
                self.assertEqual(body[field], value)
            status, headers, body = read("GET", path, {"Cookie": f"__Host-qisha_session={self.manager_b.identifier}"})
            self.assertEqual((status, body["code"]), (404, "not_found"))
            self.assertNotIn("ETag", headers)
        with self.store.connection() as sql:
            sql.execute("UPDATE resource SET content = 'invalid-json' WHERE id = ?", (program_id,))
        headers = {"Cookie": f"__Host-qisha_session={self.manager_a.identifier}"}
        status, headers, body = read("GET", f"{PROGRAMS}/{program_id}", headers)
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertEqual({key.lower(): value for key, value in headers.items()}["cache-control"], "no-store")
