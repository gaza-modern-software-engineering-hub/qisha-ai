"""Red integration contract for P-01/P-03/P-06/P-08, AC-208/209/219.

The fixture reuses the F05-03 L2 synthetic schema, rows and proof issuer.
Extra rows and scope assignments are locally authored synthetic values.
M01 issues and revalidates cookies. The scope provider is a fixture until
S1-BL-023 supplies program and cohort authority on the integration base.
"""

from dataclasses import dataclass, replace
from importlib import import_module
from os import getenv
from urllib.parse import urlencode
import unittest

import test_f05_03_postgres as postgres
from test_f05_04_session import NOW, ORIGIN, POLICY, SYNTHETIC_PASSWORD
from test_s1_bl_024_program_read_isolation import (
    COHORTS, FOREIGN_COHORT, FOREIGN_PROGRAM, MISSING, PROGRAMS,
    SHARED_COHORT, SHARED_PROGRAM, TENANT_A, TENANT_B, fixture_id,
)

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role


USER = fixture_id(0x70)
EARLY_HIDDEN_PROGRAM, LAST_VISIBLE_PROGRAM = fixture_id(0x02), fixture_id(0x41)
EARLY_HIDDEN_COHORT, LAST_VISIBLE_COHORT = fixture_id(0x03), fixture_id(0x42)
OTHER_PARENT_COHORT = fixture_id(0x12)
LATE_HIDDEN_PROGRAM, LATE_HIDDEN_COHORT = fixture_id(0x50), fixture_id(0x51)
ADAPTER = "qisha.modules.m03.program_read_postgres"


@dataclass(frozen=True)
class ReadScope:
    program_ids: frozenset[str]
    cohort_ids: frozenset[str]


@unittest.skipUnless(getenv("QISHA_BL024_POSTGRES") == "1",
                     "requires the disposable S1-BL-024 PostgreSQL runner")
class PostgresProgramReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the cluster identity check and psql transport from F05-03.
        cls.db = postgres.PostgresIsolationTests()
        cls.db.setUpClass()

    def setUp(self):
        self.db.seed()
        self.db.rows(postgres.ADMIN, f"""
            INSERT INTO core.program (tenant_id, id, program_code, program_version) VALUES
                ('{TENANT_A}', '{EARLY_HIDDEN_PROGRAM}', 'L2-A-Hidden-Early', 1),
                ('{TENANT_A}', '{LAST_VISIBLE_PROGRAM}', 'L2-A-Visible-Last', 1),
                ('{TENANT_A}', '{LATE_HIDDEN_PROGRAM}', 'L2-A-Hidden-Late', 1);
            INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period) VALUES
                ('{TENANT_A}', '{EARLY_HIDDEN_COHORT}', '{SHARED_PROGRAM}', 'L2-A-Hidden-Early',
                    '[2030-01-01,2030-02-01)'),
                ('{TENANT_A}', '{OTHER_PARENT_COHORT}', '{LAST_VISIBLE_PROGRAM}', 'L2-A-Other-Parent',
                    '[2030-01-01,2030-02-01)'),
                ('{TENANT_A}', '{LAST_VISIBLE_COHORT}', '{SHARED_PROGRAM}', 'L2-A-Visible-Last',
                    '[2030-01-01,2030-02-01)'),
                ('{TENANT_A}', '{LATE_HIDDEN_COHORT}', '{SHARED_PROGRAM}', 'L2-A-Hidden-Late',
                    '[2030-01-01,2030-02-01)'),
                ('{TENANT_B}', '{FOREIGN_COHORT}', '{FOREIGN_PROGRAM}', 'L2-B-Only',
                    '[2030-01-01,2030-02-01)');
        """)
        self.identities = {
            (tenant, USER): session.Identity(tenant, USER, Role.TRAINER, 1)
            for tenant in (TENANT_A, TENANT_B)
        }
        self.scopes = {
            (TENANT_A, USER): ReadScope(
                frozenset({SHARED_PROGRAM, LAST_VISIBLE_PROGRAM}),
                frozenset({SHARED_COHORT, LAST_VISIBLE_COHORT, OTHER_PARENT_COHORT}),
            ),
            (TENANT_B, USER): ReadScope(
                frozenset({SHARED_PROGRAM, FOREIGN_PROGRAM}),
                frozenset({SHARED_COHORT, FOREIGN_COHORT}),
            ),
        }
        self.proofs = {TENANT_A: "l2-session-a", TENANT_B: "l2-session-b"}
        handles = {f"synthetic-reader-{number}": key
                   for number, key in enumerate(self.identities, start=1)}
        audit = []
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**POLICY),
            clock=lambda: NOW,
            current_identity=lambda tenant, user: self.identities.get((tenant, user)),
            authenticate=lambda handle, password: (
                self.identities.get(handles.get(handle)) if password == SYNTHETIC_PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: False,
            verify_factor=lambda identity, option, proof: False,
            record_event=audit.append,
        )
        self.cookies = {}
        for handle, (tenant, _) in handles.items():
            pre = self.sessions.issue_pre_session()
            result = self.sessions.sign_in(
                pre_session_id=pre.identifier, handle=handle, password=SYNTHETIC_PASSWORD,
                proof=session.RequestProof(token=pre.csrf_token, origin=ORIGIN, referer=None,
                                           fetch_site="same-origin"),
            )
            self.assertIs(result.status, session.SessionStatus.ACTIVE)
            self.cookies[tenant] = result.session.identifier

    def bind_handler(self):
        try:
            module = import_module(ADAPTER)
        except ModuleNotFoundError as error:
            if error.name != ADAPTER:
                raise
            self.fail("Red: the M03 PostgreSQL read adapter for M01 sessions and F05-03 RLS is missing.")
        # A single runtime login is used for both tenants. The adapter must bind
        # the server-side proof in the transaction that executes each read.
        self.handle = module.create_postgres_program_read_handler(
            sessions=self.sessions,
            application_dsn=(f"host=127.0.0.1 port={self.db.port} dbname={postgres.DATABASE} "
                             f"user={postgres.APP} connect_timeout=5"),
            resolve_scope=lambda identity: self.scopes.get((identity.tenant_id, identity.user_id)),
            resolve_db_proof=lambda identity: self.proofs.get(identity.tenant_id),
        )

    def get(self, target, *, tenant=TENANT_A, language="en"):
        return self.handle("GET", target, {
            "Accept-Language": language,
            "Cookie": f"__Host-qisha_session={self.cookies[tenant]}",
        })

    def assert_page(self, response, code_field, expected, *, has_more):
        status, headers, body = response
        self.assertEqual(status, 200)
        self.assert_no_count_headers(headers)
        self.assertEqual(set(body), {"data", "page", "meta"})
        self.assertEqual([(row["id"], row[code_field]) for row in body["data"]], expected)
        self.assertEqual(set(body["page"]), {"has_more", "next_cursor"})
        self.assertIs(body["page"]["has_more"], has_more)
        self.assertEqual(body["meta"]["privacy_level"], "L2")
        self.assertIs(body["meta"]["synthetic"], True)
        cursor = body["page"]["next_cursor"]
        if has_more:
            self.assertIsInstance(cursor, str)
            self.assertTrue(cursor)
        else:
            self.assertIsNone(cursor)
        return cursor

    def assert_no_count_headers(self, headers):
        for name in headers:
            self.assertNotRegex(name.lower(), r"(?:^|[-_])(?:count|total)(?:[-_]|$)|^content-range$")

    def assert_problem(self, response, *, status=404, code="not_found", title="Not found"):
        actual_status, headers, body = response
        self.assertEqual(actual_status, status)
        headers = {name.lower(): value for name, value in headers.items()}
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertIn("no-store", headers["cache-control"].lower())
        self.assertNotIn("etag", headers)
        self.assert_no_count_headers(headers)
        request_id = body["request_id"]
        self.assertRegex(request_id, r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
        self.assertEqual(body, {
            "type": f"urn:qisha:problem:{code}", "title": title, "status": status,
            "code": code, "request_id": request_id,
        })
        if "x-request-id" in headers:
            self.assertEqual(headers.pop("x-request-id"), request_id)
        return headers, {**body, "request_id": "<request-id>"}

    def test_disposable_fixture_enforces_force_rls_for_runtime_login(self):
        for table in ("program", "cohort"):
            with self.subTest(table=table):
                self.assertEqual(self.db.rows(postgres.APP, f"""
                    SELECT current_user = session_user, relrowsecurity, relforcerowsecurity,
                           NOT rolsuper, NOT rolbypassrls,
                           NOT pg_has_role(current_user, relowner, 'MEMBER')
                    FROM pg_class JOIN pg_roles ON rolname = current_user
                    WHERE pg_class.oid = 'core.{table}'::regclass;
                    SELECT count(*) FROM core.{table};
                """), ["t|t|t|t|t|t", "0"])
        for tenant, label in ((TENANT_A, "A"), (TENANT_B, "B")):
            self.assertEqual(self.db.rows(postgres.APP, f"""
                BEGIN;
                {self.db.bind(tenant)}
                SELECT program_code FROM core.program WHERE id = '{SHARED_PROGRAM}';
                SELECT cohort_code FROM core.cohort WHERE id = '{SHARED_COHORT}';
                COMMIT;
                SELECT (SELECT count(*) FROM core.program), (SELECT count(*) FROM core.cohort);
            """), [f"L2-Program-{label}", f"L2-{label}", "0|0"])

    def test_shared_program_and_cohort_ids_follow_the_current_m01_session(self):
        self.bind_handler()
        for tenant, label in ((TENANT_A, "A"), (TENANT_B, "B"), (TENANT_A, "A")):
            with self.subTest(tenant=tenant):
                for target, code_field, code in (
                    (f"{PROGRAMS}/{SHARED_PROGRAM}", "program_code", f"L2-Program-{label}"),
                    (f"{COHORTS}/{SHARED_COHORT}", "cohort_code", f"L2-{label}"),
                ):
                    status, _, body = self.get(target, tenant=tenant)
                    self.assertEqual(status, 200)
                    self.assertEqual(body[code_field], code)
                    self.assertEqual(body["meta"]["privacy_level"], "L2")
                    self.assertIs(body["meta"]["synthetic"], True)

    def test_program_scope_filters_before_pagination(self):
        self.bind_handler()
        cursor = self.assert_page(self.get(f"{PROGRAMS}?limit=1"), "program_code",
                                  [(SHARED_PROGRAM, "L2-Program-A")], has_more=True)
        query = urlencode({"limit": 1, "cursor": cursor})
        self.assert_page(self.get(f"{PROGRAMS}?{query}"), "program_code",
                         [(LAST_VISIBLE_PROGRAM, "L2-A-Visible-Last")], has_more=False)
        self.assert_page(self.get(PROGRAMS, tenant=TENANT_B), "program_code",
                         [(SHARED_PROGRAM, "L2-Program-B"), (FOREIGN_PROGRAM, "L2-Program-B-Only")],
                         has_more=False)

    def test_cohort_scope_and_parent_filter_before_pagination(self):
        self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts"
        cursor = self.assert_page(self.get(f"{path}?limit=1"), "cohort_code",
                                  [(SHARED_COHORT, "L2-A")], has_more=True)
        query = urlencode({"limit": 1, "cursor": cursor})
        self.assert_page(self.get(f"{path}?{query}"), "cohort_code",
                         [(LAST_VISIBLE_COHORT, "L2-A-Visible-Last")], has_more=False)
        self.assert_page(self.get(f"{path}?limit=1", tenant=TENANT_B), "cohort_code",
                         [(SHARED_COHORT, "L2-B")], has_more=False)

    def test_missing_foreign_and_outside_scope_have_the_same_localized_problem(self):
        self.bind_handler()
        for pattern, foreign, hidden in (
            (PROGRAMS + "/{}", FOREIGN_PROGRAM, EARLY_HIDDEN_PROGRAM),
            (COHORTS + "/{}", FOREIGN_COHORT, EARLY_HIDDEN_COHORT),
            (PROGRAMS + "/{}/cohorts", FOREIGN_PROGRAM, EARLY_HIDDEN_PROGRAM),
        ):
            self.assertEqual(self.get(pattern.format(foreign), tenant=TENANT_B)[0], 200)
            for language, title in (("en", "Not found"), ("ar", "غير موجود")):
                with self.subTest(route=pattern, language=language):
                    missing = self.assert_problem(self.get(pattern.format(MISSING), language=language),
                                                  title=title)
                    for resource in (foreign, hidden):
                        self.assertEqual(self.assert_problem(
                            self.get(pattern.format(resource), language=language), title=title,
                        ), missing)

    def test_first_read_after_m01_identity_epoch_change_rejects_the_same_cookie(self):
        self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        self.assertEqual(self.get(path)[0], 200)
        key = (TENANT_A, USER)
        self.identities[key] = replace(self.identities[key], auth_epoch=2)
        self.assert_problem(self.get(path), status=401, code="unauthenticated",
                            title="Authentication required")
        self.assertEqual(self.get(path, tenant=TENANT_B)[0], 200)

    def test_valid_m01_cookie_with_unissued_database_proof_cannot_read(self):
        self.bind_handler()
        path = f"{COHORTS}/{SHARED_COHORT}"
        self.assertEqual(self.get(path, tenant=TENANT_B)[0], 200)
        self.proofs[TENANT_A] = "unissued-l2-database-proof"
        self.assertIs(self.sessions.resolve(self.cookies[TENANT_A]).status, session.SessionStatus.ACTIVE)
        response = self.get(path)
        if response[0] == 401:
            self.assert_problem(response, status=401, code="unauthenticated",
                                title="Authentication required")
        else:
            self.assert_problem(response)
        self.assertEqual(self.get(path, tenant=TENANT_B)[0], 200)
