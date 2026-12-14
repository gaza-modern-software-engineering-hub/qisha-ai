"""S1-BL-001: W04-03 P-02/P-07 creation (FR-001/002, AC-001/002).

All records, identities, credentials and version references here are newly
authored L2 synthetic fixtures. The local HTTP adapter uses M01 sessions
and the canonical M02 R03 create policy. PostgreSQL and the shared router are
outside this batch's in-memory boundary.
"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from importlib import import_module
from json import dumps
from secrets import token_urlsafe
from threading import Barrier
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.program_create_access import LocalProgramCreateAccess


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


class ProgramCreateContracts(unittest.TestCase):
    def setUp(self):
        self.audit = []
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
        identities_by_key = {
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
            current_identity=lambda tenant, user: identities_by_key.get((tenant, user)),
            authenticate=lambda handle, password: (
                identities.get(handle) if password == self.fixture_password else None
            ),
            reauthenticate_identity=lambda identity, password: password == self.fixture_password,
            verify_factor=lambda identity, option, proof: proof == "L2-fixture-factor",
            record_event=self.audit.append,
        )
        self.manager_a = self.sign_in("manager-a")
        self.manager_b = self.sign_in("manager-b")
        self.admin_a = self.sign_in("admin-a")
        self.programs = {
            (tenant, program): {
                **PROGRAM_BODY, "id": program, "program_code": code, "status": "active",
            }
            for tenant, program, code in (
                (TENANT_A, LOCAL_PROGRAM, "L2-EXISTING-A"),
                (TENANT_B, FOREIGN_PROGRAM, "L2-EXISTING-B"),
            )
        }
        self.cohorts = {}
        self.declared_versions = frozenset(
            (tenant, program, version)
            for tenant, program in ((TENANT_A, LOCAL_PROGRAM), (TENANT_B, FOREIGN_PROGRAM))
            for version in COHORT_BODY["declared_versions"]
        )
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
            programs=self.programs,
            cohorts=self.cohorts,
            declared_versions=self.declared_versions,
            record_audit=self.record_audit,
            replay_ttl=timedelta(minutes=5),
        )

    def record_audit(self, event):
        if event.event_type == self.audit_blocked:
            raise OSError("Synthetic audit sink unavailable")
        self.audit.append(event)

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

    def post(self, path, body, actor, *, language="en", key=AUTO_KEY, csrf=None):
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
