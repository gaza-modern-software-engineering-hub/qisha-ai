"""Red integration contract for P-01/P-03/P-06/P-08, AC-208/209/219.

The fixture reuses the F05-03 L2 synthetic schema, rows and proof issuer.
Extra rows and scope assignments are locally authored synthetic values.
M01 issues and revalidates cookies. Fixture scopes drive the adapter in this
exercise. Live BL-023 grant resolution is outside this test boundary.
"""

from dataclasses import dataclass, replace
from importlib import import_module
from os import getenv
from types import SimpleNamespace
from unittest.mock import patch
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
            UPDATE core.program SET title_ar = 'برنامج اصطناعي', title_en = 'Synthetic program',
                status = 'active';
            INSERT INTO core.program (tenant_id, id, program_code, program_version, title_ar, title_en, status) VALUES
                ('{TENANT_A}', '{EARLY_HIDDEN_PROGRAM}', 'L2-A-Hidden-Early', 1, 'مخفي', 'Hidden', 'active'),
                ('{TENANT_A}', '{LAST_VISIBLE_PROGRAM}', 'L2-A-Visible-Last', 1, 'مرئي', 'Visible', 'active'),
                ('{TENANT_A}', '{LATE_HIDDEN_PROGRAM}', 'L2-A-Hidden-Late', 1, 'مخفي', 'Hidden', 'archived');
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

    def bind_handler(self, **overrides):
        try:
            module = import_module(ADAPTER)
        except ModuleNotFoundError as error:
            if error.name != ADAPTER:
                raise
            self.fail("Red: the M03 PostgreSQL read adapter for M01 sessions and F05-03 RLS is missing.")
        # A single runtime login is used for both tenants. The adapter must bind
        # the server-side proof in the transaction that executes each read.
        options = dict(sessions=self.sessions,
                       application_dsn=(f"host=127.0.0.1 port={self.db.port} dbname={postgres.DATABASE} "
                             f"user={postgres.APP} connect_timeout=5"),
                       resolve_scope=lambda identity: self.scopes.get((identity.tenant_id, identity.user_id)),
                       resolve_db_proof=lambda identity: self.proofs.get(identity.tenant_id))
        self.handle = module.create_postgres_program_read_handler(**(options | overrides))
        return module

    def get(self, target, *, tenant=TENANT_A, language="en", etag=None):
        headers = {
            "Accept-Language": language,
            "Cookie": f"__Host-qisha_session={self.cookies[tenant]}",
        }
        if etag is not None:
            headers["If-None-Match"] = etag
        return self.handle("GET", target, headers)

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
        self.assert_unavailable(self.get(path))
        self.assertEqual(self.get(path, tenant=TENANT_B)[0], 200)

    def assert_unavailable(self, response):
        self.assert_problem(response, status=503, code="unavailable", title="Service unavailable")

    def assert_unauthenticated(self, response):
        self.assert_problem(response, status=401, code="unauthenticated", title="Authentication required")

    def set_scope(self, **changes):
        key = (TENANT_A, USER)
        self.scopes[key] = replace(self.scopes[key], **changes)

    def test_unavailable_providers_fail_before_connection(self):
        def unavailable(*args):
            raise RuntimeError("private provider diagnostic")

        identity = self.identities[TENANT_A, USER]
        cases = (
            {"sessions": SimpleNamespace(current=unavailable)},
            {"sessions": SimpleNamespace(current=lambda _: object())},
            {"sessions": SimpleNamespace(current=lambda _: replace(identity, tenant_id="invalid"))},
            {"resolve_scope": unavailable}, {"resolve_scope": lambda _: None},
            {"resolve_scope": lambda _: ReadScope(None, frozenset())},
            {"resolve_scope": lambda _: ReadScope(frozenset(), {"invalid"})},
            {"resolve_scope": lambda _: ReadScope(SHARED_PROGRAM, frozenset())},
            {"resolve_db_proof": unavailable},
        ) + tuple({"resolve_db_proof": lambda _, proof=proof: proof}
                  for proof in (None, "", b"bytes", ["l2"], "nul\x00", "\ud800"))
        for providers in cases:
            with self.subTest(providers=providers):
                module = self.bind_handler(**providers)
                with patch.object(module.psycopg, "connect") as connect:
                    self.assert_unavailable(self.get(PROGRAMS))
                    connect.assert_not_called()

    def test_empty_scope_and_invalid_path_identifiers(self):
        self.bind_handler()
        self.set_scope(program_ids=[], cohort_ids=[])
        self.assert_page(self.get(PROGRAMS), "program_code", [], has_more=False)
        for target in (f"{PROGRAMS}/invalid", f"{COHORTS}/{SHARED_COHORT.replace('-', '')}",
                       f"{PROGRAMS}/invalid/cohorts"):
            self.assert_problem(self.get(target))

    def test_expired_revoked_and_foreign_proofs_are_unavailable(self):
        self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        self.proofs[TENANT_A] = self.proofs[TENANT_B]
        self.assert_unavailable(self.get(path))
        self.proofs[TENANT_A] = "l2-session-a"
        for assignment in ("expires_at = clock_timestamp() - interval '1 second'",
                           "expires_at = clock_timestamp() + interval '1 hour', revoked_at = clock_timestamp()"):
            with self.subTest(assignment=assignment):
                self.db.rows(postgres.ADMIN, f"""
                    UPDATE f05_03_private.session_grant SET {assignment}
                    WHERE tenant_id = '{TENANT_A}';
                """)
                self.assert_unavailable(self.get(path, etag="*"))
                self.assertEqual(self.get(path, tenant=TENANT_B)[0], 200)

    def test_same_tenant_proof_is_a_tenant_capability_and_cannot_expand_scope(self):
        self.bind_handler()
        self.db.rows(postgres.ADMIN, f"""
            INSERT INTO f05_03_private.session_grant (digest, tenant_id, login_role, expires_at)
            VALUES (sha256(convert_to('l2-other-proof', 'UTF8')), '{TENANT_A}', 'qisha_app',
                    clock_timestamp() + interval '1 hour');
        """)
        self.proofs[TENANT_A] = "l2-other-proof"
        self.assertEqual(self.get(f"{PROGRAMS}/{SHARED_PROGRAM}")[0], 200)
        self.assert_problem(self.get(f"{PROGRAMS}/{EARLY_HIDDEN_PROGRAM}"))

    def test_role_withdrawal_and_session_revocation(self):
        self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        self.assertEqual(self.get(path, tenant=TENANT_B)[0], 200)
        self.assertEqual(self.get(path)[0], 200)
        self.assertTrue(self.sessions.revoke_role(TENANT_A, USER, Role.TRAINER))
        self.assert_unauthenticated(self.get(path, etag="*"))
        self.assertTrue(self.sessions.revoke_session(self.cookies[TENANT_B]))
        self.assert_unauthenticated(self.get(path, tenant=TENANT_B))

    def test_identity_is_rechecked_after_scope_resolution(self):
        def changing_scope(identity):
            self.identities[TENANT_A, USER] = replace(identity, auth_epoch=identity.auth_epoch + 1)
            return self.scopes[TENANT_A, USER]

        module = self.bind_handler(resolve_scope=changing_scope)
        with patch.object(module.psycopg, "connect") as connect:
            self.assert_unauthenticated(self.get(PROGRAMS))
            connect.assert_not_called()

    def test_authority_is_rechecked_after_connection_setup(self):
        module = self.bind_handler()
        connect = module.psycopg.connect

        def changing_scope(*args, **kwargs):
            connection = connect(*args, **kwargs)
            self.set_scope(program_ids=[])
            return connection

        with patch.object(module.psycopg, "connect", side_effect=changing_scope):
            with patch.object(module._PostgresProgramReader, "program", side_effect=AssertionError):
                self.assert_unavailable(self.get(f"{PROGRAMS}/{SHARED_PROGRAM}"))
        self.assert_problem(self.get(f"{PROGRAMS}/{SHARED_PROGRAM}"))

    def test_publication_rechecks_session_and_scope_after_successful_transaction(self):
        from contextlib import contextmanager

        module = self.bind_handler()
        connect = module.psycopg.connect
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"

        @contextmanager
        def changing_scope(*args, **kwargs):
            with connect(*args, **kwargs) as connection:
                yield connection
            self.set_scope(program_ids=[])

        with patch.object(module.psycopg, "connect", side_effect=changing_scope):
            self.assert_unavailable(self.get(path, etag="*"))

        self.set_scope(program_ids=[SHARED_PROGRAM])

        @contextmanager
        def revoking_session(*args, **kwargs):
            with connect(*args, **kwargs) as connection:
                yield connection
            self.assertTrue(self.sessions.revoke_session(self.cookies[TENANT_A]))

        with patch.object(module.psycopg, "connect", side_effect=revoking_session):
            self.assert_unauthenticated(self.get(path, etag="*"))

    def test_scope_is_refreshed_for_details_and_page_continuations(self):
        self.bind_handler()
        program_path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        cohort_path = f"{COHORTS}/{SHARED_COHORT}"
        cohort_list = f"{program_path}/cohorts"
        program_etag = self.get(program_path)[1]["ETag"]
        cohort_etag = self.get(cohort_path)[1]["ETag"]
        program_cursor = self.get(f"{PROGRAMS}?limit=1")[2]["page"]["next_cursor"]
        cohort_cursor = self.get(f"{cohort_list}?limit=1")[2]["page"]["next_cursor"]
        self.set_scope(cohort_ids=[])
        for tag in (None, cohort_etag):
            self.assert_problem(self.get(cohort_path, etag=tag))
        self.assert_page(self.get(f"{cohort_list}?cursor={cohort_cursor}", etag="*"),
                         "cohort_code", [], has_more=False)
        self.set_scope(program_ids=[LAST_VISIBLE_PROGRAM], cohort_ids=[SHARED_COHORT])
        for tag in (None, program_etag):
            self.assert_problem(self.get(program_path, etag=tag))
        self.assert_problem(self.get(cohort_path, etag=cohort_etag))
        self.assert_problem(self.get(f"{cohort_list}?cursor={cohort_cursor}", etag="*"))
        self.assert_page(self.get(f"{PROGRAMS}?cursor={program_cursor}", etag="*"),
                         "program_code", [(LAST_VISIBLE_PROGRAM, "L2-A-Visible-Last")], has_more=False)
        self.set_scope(program_ids=[])
        self.assert_page(self.get(f"{PROGRAMS}?cursor={program_cursor}"),
                         "program_code", [], has_more=False)

    def test_cursor_is_bound_to_tenant_session_route_parent_and_filter(self):
        self.bind_handler()
        path = f"{PROGRAMS}?status=active&limit=1"
        cursor = self.get(path)[2]["page"]["next_cursor"]
        self.assertTrue(cursor)
        continuation = f"{path}&cursor={cursor}"
        other = "0" if cursor[-1] != "0" else "1"
        cohort_list = f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?limit=1"
        cohort_cursor = self.get(cohort_list)[2]["page"]["next_cursor"]
        self.assertTrue(cohort_cursor)
        for target, tenant in (
            (f"{path}&cursor={cursor[:-1]}{other}", TENANT_A),
            (continuation, TENANT_B),
            (f"{PROGRAMS}?status=archived&cursor={cursor}", TENANT_A),
            (f"{cohort_list}&cursor={cursor}", TENANT_A),
            (f"{PROGRAMS}/{LAST_VISIBLE_PROGRAM}/cohorts?cursor={cohort_cursor}", TENANT_A),
        ):
            self.assert_problem(self.get(target, tenant=tenant), status=400,
                                code="malformed_request", title="Invalid request")
        pre = self.sessions.issue_pre_session()
        other_session = self.sessions.sign_in(
            pre_session_id=pre.identifier, handle="synthetic-reader-1", password=SYNTHETIC_PASSWORD,
            proof=session.RequestProof(token=pre.csrf_token, origin=ORIGIN, referer=None, fetch_site="same-origin"),
        ).session
        self.cookies[TENANT_A] = other_session.identifier
        self.assert_problem(self.get(continuation), status=400, code="malformed_request", title="Invalid request")

    def test_projection_and_etag_use_real_public_columns(self):
        self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        cohort_path = f"{COHORTS}/{SHARED_COHORT}"
        self.db.rows(postgres.ADMIN, f"""
            UPDATE core.program SET program_code = 'L2-Shared', status = NULL
            WHERE id = '{SHARED_PROGRAM}';
            UPDATE core.cohort SET cohort_code = 'L2-Shared' WHERE id = '{SHARED_COHORT}';
        """)
        for target in (path, cohort_path):
            status, headers, body = self.get(target)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            _, other_headers, other_body = self.get(target, tenant=TENANT_B)
            self.assertEqual({k: v for k, v in body.items() if k != "meta"},
                             {k: v for k, v in other_body.items() if k != "meta"})
            self.assertNotEqual(other_headers["ETag"], headers["ETag"])
            new_status, new_headers, new_body = self.get(target, etag=headers["ETag"])
            self.assertEqual((new_status, new_headers["ETag"]), (200, headers["ETag"]))
            self.assertNotEqual(new_body["meta"]["request_id"], body["meta"]["request_id"])
        program_body = self.get(path)[2]
        self.assertEqual(set(program_body), {"id", "program_code", "program_version", "title_ar", "title_en", "meta"})
        self.assertEqual((program_body["title_ar"], program_body["program_version"]), ("برنامج اصطناعي", "1"))
        self.set_scope(program_ids=[SHARED_PROGRAM, LAST_VISIBLE_PROGRAM, LATE_HIDDEN_PROGRAM])
        self.assert_page(self.get(f"{PROGRAMS}?status=archived"), "program_code",
                         [(LATE_HIDDEN_PROGRAM, "L2-A-Hidden-Late")], has_more=False)
        cohort_body = self.get(cohort_path)[2]
        self.assertEqual(set(cohort_body), {"id", "program_id", "cohort_code", "period_start", "period_end", "meta"})
        self.assertEqual((cohort_body["period_start"], cohort_body["period_end"]), ("2030-01-01", "2030-02-01"))
        original_tag = self.get(path)[1]["ETag"]
        self.db.rows(postgres.ADMIN, f"""
            UPDATE core.program SET program_version = 2 WHERE tenant_id = '{TENANT_A}' AND id = '{SHARED_PROGRAM}';
        """)
        self.assertNotEqual(self.get(path)[1]["ETag"], original_tag)

    def test_malformed_database_rows_fail_closed_without_partial_page(self):
        self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        self.db.rows(postgres.ADMIN, f"""
            UPDATE core.program SET title_en = NULL WHERE tenant_id = '{TENANT_A}' AND id = '{SHARED_PROGRAM}';
        """)
        self.assert_unavailable(self.get(path))
        self.assert_unavailable(self.get(f"{PROGRAMS}?limit=1"))
        self.assert_unavailable(self.get(f"{COHORTS}/{SHARED_COHORT}"))
        self.db.rows(postgres.ADMIN, f"""
            UPDATE core.program SET title_en = 'Synthetic program' WHERE tenant_id = '{TENANT_A}';
            UPDATE core.cohort SET period = '[2030-01-01,)' WHERE tenant_id = '{TENANT_A}' AND id = '{SHARED_COHORT}';
        """)
        self.assert_unavailable(self.get(f"{COHORTS}/{SHARED_COHORT}"))
        self.assert_unavailable(self.get(f"{path}/cohorts?limit=1"))

    def test_unavailable_connection_and_query_completion_errors_are_sanitized(self):
        module = self.bind_handler()
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        with patch.object(module.psycopg, "connect", side_effect=module.psycopg.OperationalError):
            self.assert_unavailable(self.get(path))

        self.db.rows(postgres.ADMIN, "REVOKE SELECT ON core.program FROM qisha_app;")
        try:
            self.assert_unavailable(self.get(path))
        finally:
            self.db.rows(postgres.ADMIN, "GRANT SELECT ON core.program TO qisha_app;")

        self.db.rows(postgres.ADMIN, """
            CREATE FUNCTION f05_03_test.fail_bl024_commit() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'Synthetic deferred database failure';
            END;
            $$;
            CREATE CONSTRAINT TRIGGER fail_bl024_commit
            AFTER INSERT OR UPDATE ON f05_03_private.binding
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION f05_03_test.fail_bl024_commit();
        """)
        read_program = module._PostgresProgramReader.program
        rows = []

        def capture_read(reader, resource_id):
            row = read_program(reader, resource_id)
            rows.append(row)
            return row

        try:
            with patch.object(module._PostgresProgramReader, "program", capture_read):
                self.assert_unavailable(self.get(path, etag="*"))
            self.assertEqual([row["id"] for row in rows], [SHARED_PROGRAM])
        finally:
            self.db.rows(postgres.ADMIN, """
                DROP TRIGGER fail_bl024_commit ON f05_03_private.binding;
                DROP FUNCTION f05_03_test.fail_bl024_commit();
            """)
        self.assertEqual(self.get(path)[0], 200)

    def test_wrong_runtime_role_or_disabled_force_rls_fail_closed(self):
        module = self.bind_handler()
        base = f"host=127.0.0.1 port={self.db.port} dbname={postgres.DATABASE}"
        for dsn in (f"{base} user=postgres", f"{base} user=qisha_app options='-c row_security=off'",
                    "host='private configuration", base.replace("127.0.0.1", "localhost") + " user=qisha_app"):
            with self.assertRaisesRegex(ValueError, "^Expected the disposable F05-03 application connection[.]$"):
                self.bind_handler(application_dsn=dsn)
        connect = module.psycopg.connect

        def wrong_role(*args, **kwargs):
            return connect(f"{base} user=qisha_worker", **kwargs)

        with patch.object(module.psycopg, "connect", side_effect=wrong_role):
            self.assert_unavailable(self.get(PROGRAMS))
        self.db.rows(postgres.ADMIN, "ALTER TABLE core.cohort NO FORCE ROW LEVEL SECURITY;")
        try:
            self.assert_unavailable(self.get(PROGRAMS))
        finally:
            self.db.rows(postgres.ADMIN, "ALTER TABLE core.cohort FORCE ROW LEVEL SECURITY;")

    def test_binding_loss_before_publication_discards_prepared_detail(self):
        module = self.bind_handler()
        original = module._PostgresProgramReader.program

        def revoke_proof(reader, resource_id):
            row = original(reader, resource_id)
            self.assertIsNotNone(row)
            self.db.rows(postgres.ADMIN, f"""
                UPDATE f05_03_private.session_grant SET revoked_at = clock_timestamp()
                WHERE tenant_id = '{TENANT_A}';
            """)
            return row

        with patch.object(module._PostgresProgramReader, "program", revoke_proof):
            self.assert_unavailable(self.get(f"{PROGRAMS}/{SHARED_PROGRAM}", etag="*"))
