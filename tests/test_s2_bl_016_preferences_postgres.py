"""S2-BL-016: API-S-09 preferences and API-L-01 as mounted, on PostgreSQL."""
import io
import json
import os
import unittest
from contextlib import contextmanager
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import test_f05_03_postgres as pg
import test_qisha_int001_authority as authority_fixture
from test_f05_04_session import ORIGIN, POLICY

ENABLED = os.getenv("QISHA_BL025_POSTGRES") == "1"
PREFERENCES = "/api/v1/me/preferences"


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class PreferencesPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        authority_fixture.AuthorityFoundationTests.setUpClass()

    def setUp(self):
        from qisha.composition import create_app, create_postgres_locale_app
        from qisha.modules.m01.session import SessionPolicy

        self.fixture = authority_fixture.AuthorityFoundationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.tenant, self.user = self.fixture.tenant, self.fixture.user
        self.brokers = {}

        @contextmanager
        def open_application(proof):
            with self.fixture.connect(pg.APP) as sql:
                self.fixture.bind(sql, self.brokers.get(proof))
                yield sql

        policy = SessionPolicy(**POLICY)
        self.app = create_app(
            sessions=SimpleNamespace(policy=policy), allowed_origins=policy.allowed_origins,
            locale_app=create_postgres_locale_app(open_application=open_application, session_policy=policy))

    def call(self, body=None, *, method="PATCH", path=PREFERENCES, query="", session=None, csrf=None,
             origin=ORIGIN, language="en", content_type="application/json", raw=None):
        data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
        captured = {}
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
            "HTTP_COOKIE": "__Host-qisha_session=" + (self.fixture.session_proof if session is None else session),
            "HTTP_X_CSRF_TOKEN": self.fixture.csrf_proof if csrf is None else csrf,
            "HTTP_ORIGIN": origin, "HTTP_ACCEPT_LANGUAGE": language, "CONTENT_TYPE": content_type,
            "CONTENT_LENGTH": str(len(data)), "wsgi.input": io.BytesIO(data),
        }
        output = b"".join(self.app(environ, lambda status, headers: captured.update(
            status=int(status[:3]), headers={k.lower(): v for k, v in headers})))
        return captured["status"], captured["headers"], json.loads(output) if output else None

    def rows(self):
        with self.fixture.connect() as sql:
            return sql.execute("SELECT tenant_id,user_id,locale,digits FROM m15_private.user_preference "
                               "ORDER BY tenant_id,user_id").fetchall()

    def denials(self):
        with self.fixture.connect() as sql:
            return sql.execute("""
                SELECT event_type,actor_id,actor_role,resource_type,resource_id,action,reason_code
                FROM audit.audit_event WHERE outcome='denied' AND action='updatePreferences'
                ORDER BY occurred_at""").fetchall()

    def other_session(self, tenant, user):
        """A current session for another account; returns (session proof, CSRF proof)."""
        role, proof, csrf = uuid4(), str(uuid4()), str(uuid4())
        with self.fixture.connect() as sql:
            sql.execute("""
                INSERT INTO gov.role_assignment
                    (tenant_id,id,user_id,role,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'Trainee',tstzrange(clock_timestamp()-interval '1 minute',NULL),%s,%s,%s)
                """, (tenant, role, user, self.fixture.requester,
                      self.fixture.reviewer if user != self.fixture.reviewer else self.user, uuid4()))
            sql.execute("""
                INSERT INTO core.session (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,
                    auth_epoch,idle_expires_at,absolute_expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,1,clock_timestamp()+interval '1 minute',
                        clock_timestamp()+interval '2 minutes')
                """, (tenant, uuid4(), user, role, sha256(proof.encode()).digest(), sha256(csrf.encode()).digest()))
        self.brokers[proof] = tenant
        return proof, csrf

    def test_patch_persists_exact_values_and_merges_last_write(self):
        status, headers, body = self.call({"locale": "ar", "digits": "arabic_indic"})
        self.assertEqual((status, body), (200, {"locale": "ar", "digits": "arabic_indic"}))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(self.call({"digits": "western"})[2], {"locale": "ar", "digits": "western"})
        self.assertEqual(self.call({"locale": "en"})[2], {"locale": "en", "digits": "western"})
        self.assertEqual(self.rows(), [(self.tenant, self.user, "en", "western")])
        self.assertEqual(self.denials(), [])

    def test_unset_fields_are_resolved_but_never_stored(self):
        self.assertEqual(self.call({}, language="ar")[2], {"locale": "ar", "digits": "western"})
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.call({"digits": "arabic_indic"}, language="ar")[2],
                         {"locale": "ar", "digits": "arabic_indic"})
        self.assertEqual(self.rows(), [(self.tenant, self.user, None, "arabic_indic")])
        self.assertEqual(self.call({}, language="en")[2], {"locale": "en", "digits": "arabic_indic"})

    def test_users_and_tenants_are_separate(self):
        self.call({"locale": "ar"})
        colleague, colleague_csrf = self.other_session(self.tenant, self.fixture.reviewer)
        foreign, foreign_csrf = self.other_session(self.fixture.foreign, self.user)
        for session, csrf in ((colleague, colleague_csrf), (foreign, foreign_csrf)):
            self.assertEqual(self.call({}, session=session, csrf=csrf)[2], {"locale": "en", "digits": "western"})
            self.assertEqual(self.call({"locale": "en"}, session=session, csrf=csrf)[0], 200)
        self.assertEqual(self.call({})[2]["locale"], "ar")
        self.assertEqual({row[:3] for row in self.rows()}, {
            (self.tenant, self.user, "ar"), (self.tenant, self.fixture.reviewer, "en"),
            (self.fixture.foreign, self.user, "en")})

    def test_an_identity_in_the_body_is_refused_and_audited(self):
        for field in ("user_id", "tenant_id"):
            status, _, body = self.call({"locale": "ar", field: str(self.fixture.reviewer)})
            self.assertEqual((status, body["code"]), (422, "field_not_permitted"))
            self.assertEqual(body["errors"], [{"pointer": "/" + field, "code": "not_permitted"}])
            self.assertNotIn(str(self.fixture.reviewer), json.dumps(body))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.denials(), [("access.decision", str(self.user), "TrainingManager", None, None,
                                           "updatePreferences", "field_not_permitted")] * 2)

    def test_csrf_refusal_is_audited_and_precedes_the_body(self):
        attempts = ({"csrf": "wrong"}, {"csrf": ""}, {"origin": "https://other.example"},
                    {"csrf": "wrong", "content_type": "text/plain"}, {"csrf": "wrong", "raw": b"{"})
        for options in attempts:
            with self.subTest(options):
                status, _, body = self.call({"locale": "ar"}, **options)
                self.assertEqual((status, body["code"]), (403, "csrf_rejected"))
        self.assertEqual(self.rows(), [])
        self.assertEqual([row[-1] for row in self.denials()], ["csrf_rejected"] * len(attempts))

    def test_missing_expired_and_revoked_sessions_change_nothing(self):
        self.assertEqual(self.call({"locale": "ar"}, session="")[0], 401)
        self.assertEqual(self.call({"locale": "ar"}, session=str(uuid4()))[0], 401)
        with self.fixture.connect() as sql:
            sql.execute("UPDATE core.session SET revoked_at=clock_timestamp() WHERE id=%s", (self.fixture.session,))
        for body in ({"locale": "ar"}, {"user_id": "x"}):
            status, _, problem = self.call(body)
            self.assertEqual((status, problem["code"]), (401, "unauthenticated"))
        self.assertEqual(self.call(method="GET", path="/api/v1/i18n/catalog")[0], 401)
        self.assertEqual(self.rows(), [])

    def test_malformed_bodies_and_values_are_refused(self):
        cases = (({"raw": b"{"}, 400, "malformed_request"), ({"raw": b""}, 400, "malformed_request"),
                 ({"raw": b'{"locale":"ar","locale":"en"}'}, 400, "malformed_request"),
                 ({"raw": b"\xff"}, 400, "malformed_request"),
                 ({"raw": b" " * 65537}, 413, "payload_too_large"),
                 ({"body": {"locale": "ar"}, "content_type": "text/plain"}, 415, "unsupported_media_type"),
                 ({"body": {"locale": "ar"}, "query": "user_id=x"}, 400, "unknown_parameter"),
                 ({"body": ["ar"]}, 422, "validation_failed"), ({"body": {"locale": "fr"}}, 422, "validation_failed"),
                 ({"body": {"locale": None}}, 422, "validation_failed"),
                 ({"body": {"digits": ["western"]}}, 422, "validation_failed"),
                 ({"body": {"locale": "ar\x00"}}, 422, "validation_failed"))
        for options, status, code in cases:
            with self.subTest(code=code, options=str(options)[:60]):
                answer = self.call(**options)
                self.assertEqual((answer[0], answer[2]["code"]), (status, code))
        self.assertEqual(self.rows(), [])

    def test_runtime_role_has_no_direct_access_and_functions_are_pinned(self):
        errors = self.fixture.driver.errors
        for statement in ("SELECT * FROM m15_private.user_preference",
                          "DELETE FROM m15_private.user_preference", "SELECT m15_private.current_actor()"):
            with self.subTest(statement), self.fixture.connect(pg.APP) as sql:
                self.fixture.bind(sql)
                with self.assertRaises(errors.InsufficientPrivilege):
                    sql.execute(statement)
        with self.fixture.connect() as sql:
            self.assertEqual(sql.execute("""
                SELECT count(*) FILTER (WHERE relrowsecurity AND relforcerowsecurity), count(*)
                FROM pg_class WHERE relnamespace='m15_private'::regnamespace AND relkind='r'""").fetchone(), (2, 2))
            functions = sql.execute("""
                SELECT p.oid::regprocedure::text, p.proconfig, pg_get_userbyid(p.proowner),
                       has_function_privilege('qisha_worker', p.oid, 'EXECUTE'),
                       EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                               WHERE a.grantee = 0)
                FROM pg_proc p WHERE p.pronamespace='m15_private'::regnamespace
                    OR p.proname='m15_patch_preference'""").fetchall()
        self.assertEqual(len(functions), 2)
        for _, config, owner, worker, public in functions:
            self.assertEqual((config, owner, worker, public),
                             (["search_path=pg_catalog"], "qisha_f05_03_owner", False, False))

    def test_policy_hides_other_users_even_from_the_owner(self):
        self.call({"locale": "ar"})
        colleague, csrf = self.other_session(self.tenant, self.fixture.reviewer)
        self.call({"locale": "en"}, session=colleague, csrf=csrf)
        with self.fixture.connect() as sql:
            sql.execute("""
                CREATE FUNCTION app.m15_probe(actor uuid) RETURNS uuid[]
                LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
                BEGIN
                    INSERT INTO m15_private.request_actor
                        VALUES (pg_backend_pid(), pg_current_xact_id(), app.current_tenant(), actor);
                    RETURN ARRAY(SELECT user_id FROM m15_private.user_preference);
                END $$;
                ALTER FUNCTION app.m15_probe(uuid) OWNER TO qisha_f05_03_owner;
                CREATE FUNCTION app.m15_unbound_probe() RETURNS bigint
                LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
                AS 'SELECT count(*) FROM m15_private.user_preference';
                ALTER FUNCTION app.m15_unbound_probe() OWNER TO qisha_f05_03_owner;
                GRANT EXECUTE ON FUNCTION app.m15_probe(uuid), app.m15_unbound_probe() TO qisha_app;
                SET SESSION AUTHORIZATION qisha_app""")
            self.fixture.bind(sql)
            self.assertEqual(sql.execute("SELECT app.m15_unbound_probe()").fetchone(), (0,))
            self.assertEqual(sql.execute("SELECT app.m15_probe(%s)", (self.user,)).fetchone(), ([self.user],))
            sql.rollback()

    def test_audit_failure_refuses_without_success(self):
        with self.fixture.connect() as sql:
            sql.execute("ALTER TABLE audit.audit_event ADD CONSTRAINT m15_test_outage "
                        "CHECK (action <> 'updatePreferences') NOT VALID")
        try:
            with self.assertLogs("qisha.modules.m15.locale_http", "ERROR"):
                status, _, body = self.call({"locale": "ar"}, csrf="wrong")
        finally:
            with self.fixture.connect() as sql:
                sql.execute("ALTER TABLE audit.audit_event DROP CONSTRAINT m15_test_outage")
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertEqual((self.rows(), self.denials()), ([], []))

    def test_catalogue_is_mounted_and_preferences_never_change_exact_values(self):
        from qisha.modules.m00.contracts import ExactNumber
        from qisha.modules.m15.ports import render_aggregate_metric

        seen = []
        for locale, digits in (("ar", "arabic_indic"), ("en", "western")):
            chosen = self.call({"locale": locale, "digits": digits})[2]
            status, headers, body = self.call(method="GET", path="/api/v1/i18n/catalog",
                                              query="locale=" + chosen["locale"])
            self.assertEqual((status, body["locale"]), (200, locale))
            self.assertEqual(headers["access-control-allow-origin"], ORIGIN)
            metric = render_aggregate_metric(locale, value=ExactNumber(25, 2), unit="pp")
            self.assertTrue(metric["display_text"].endswith(body["status_dictionary"]["pp"]))
            seen.append((metric["exact"], metric["display"], metric["unit"]))
        self.assertEqual(seen, [("25/2", "12.50", "pp")] * 2)

    def test_unmounted_routes_stay_absent(self):
        from qisha.composition import create_app

        self.app = create_app(sessions=SimpleNamespace(policy=SimpleNamespace(allowed_origins=frozenset())))
        for method, path in (("PATCH", PREFERENCES), ("GET", "/api/v1/i18n/catalog")):
            self.assertEqual(self.call({}, method=method, path=path)[0], 404)


if __name__ == "__main__":
    unittest.main()
