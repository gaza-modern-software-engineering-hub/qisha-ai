"""Scoped audit acceptance on the guarded disposable PostgreSQL profile."""
from contextlib import contextmanager
from hashlib import sha256
from os import getenv
from urllib.parse import urlencode
from uuid import uuid4
import json
import unittest

import test_f05_03_postgres as pg
import test_qisha_int001_authority as authority_fixture
import test_s1_bl_025_postgres as import_fixture
from test_f05_04_session import POLICY


AUDIT_PATH = "/api/v1/audit-events"


@unittest.skipUnless(getenv("QISHA_BL010_PG") == "1", "requires the guarded PostgreSQL profile")
class AuditReadPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        authority_fixture.AuthorityFoundationTests.setUpClass()
        import_fixture.StorageTests.setUpClass()

    def setUp(self):
        from qisha.composition import create_postgres_audit_profile
        from qisha.modules.m01.session import SessionPolicy

        self.authority = authority_fixture.AuthorityFoundationTests()
        self.fixture = import_fixture.StorageTests()
        self.fixture.setUp()
        self.addCleanup(self.authority.reset_fixture)
        self.batch = self.fixture.create()
        self.proof = self.fixture.proof
        self.proof_brokers = {}
        self.dsn = f"host=127.0.0.1 port={self.authority.port} dbname={pg.DATABASE} user={pg.APP}"

        @contextmanager
        def open_application(proof):
            broker_proof = self.proof_brokers.get(proof, "l2-session-a")
            with self.authority.connect(pg.APP) as sql:
                sql.execute("SELECT app.bind_session(%s)", (broker_proof,))
                yield sql

        self.app = create_postgres_audit_profile(
            application_dsn=self.dsn, open_application=open_application,
            session_policy=SessionPolicy(**POLICY), cursor_key=b"l2-audit-pagination-key" * 2,
        )
        with self.authority.connect() as sql:
            self.event_id, = sql.execute("""
                SELECT id FROM audit.audit_event
                WHERE tenant_id = %s AND event_type = 'import.batch_created' AND resource_id = %s
                """, (pg.TENANT_A, self.batch)).fetchone()

    def org_admin(self, tenant):
        user, reviewer, requester, role, session = (uuid4() for _ in range(5))
        proof = str(uuid4())
        with self.authority.connect() as sql:
            with sql.cursor() as cursor:
                cursor.executemany("INSERT INTO core.user_account VALUES (%s, %s, 1, true)",
                                   [(tenant, account) for account in (user, reviewer, requester)])
            sql.execute("""
                INSERT INTO gov.role_assignment
                    (tenant_id,id,user_id,role,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,'OrgAdmin',tstzrange(clock_timestamp() - interval '1 minute',NULL),%s,%s,%s)
                """, (tenant, role, user, requester, reviewer, uuid4()))
            sql.execute("""
                INSERT INTO core.session
                    (tenant_id,id,user_id,role_assignment_id,token_sha256,csrf_sha256,
                     auth_epoch,idle_expires_at,absolute_expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,1,clock_timestamp() + interval '1 minute',
                        clock_timestamp() + interval '2 minutes')
                """, (tenant, session, user, role, sha256(proof.encode()).digest(), bytes(32)))
        self.proof_brokers[proof] = "l2-session-a" if tenant == pg.TENANT_A else "l2-session-b"
        return proof

    def request(self, path=AUDIT_PATH, *, proof=None, query=None, method="GET"):
        response = {}
        environ = {
            "PATH_INFO": path,
            "REQUEST_METHOD": method,
            "HTTP_COOKIE": f"__Host-qisha_session={proof if proof is not None else self.proof}",
            "QUERY_STRING": urlencode(query or {}),
        }
        output = self.app(environ, lambda status, headers:
                          response.update(status=int(status.split()[0]), headers=dict(headers)))
        body = json.loads(b"".join(output))
        return response["status"], {k.lower(): v for k, v in response["headers"].items()}, body

    def test_canonical_scoped_writer_event_is_retrievable_and_minimal(self):
        status, headers, body = self.request(query={"action": "import.batch_created"})
        self.assertEqual(status, 200, body)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(set(body), {"data", "page", "meta"})
        self.assertEqual([event["event_id"] for event in body["data"]], [self.event_id])
        event = body["data"][0]
        self.assertEqual(event["outcome"], "allowed")
        self.assertTrue(event["occurred_at"].endswith("Z"))
        self.assertTrue({"event_id", "occurred_at", "action", "outcome"} <= set(event))
        self.assertFalse({"tenant_id", "cohort_id", "actor_id", "event_hash", "prev_hash",
                          "reference", "before_reference", "after_reference", "justification_ref"} & set(event))
        self.assertNotIn(self.fixture.actor, json.dumps(body))
        status, _, detail = self.request(f"{AUDIT_PATH}/{self.event_id}")
        self.assertEqual((status, detail), (200, event))
        self.assertTrue(body["meta"]["synthetic"])
        self.assertEqual(self.request(method="POST")[0], 405)
        with self.authority.connect() as sql:
            decisions = sql.execute("""
                SELECT outcome, resource_id, reference
                FROM audit.audit_event
                WHERE tenant_id = %s AND actor_id = %s
                  AND event_type = 'access.decision' AND resource_type = 'R24'
                ORDER BY chain_seq
                """, (pg.TENANT_A, self.fixture.actor)).fetchall()
        self.assertIn("denied", {outcome for outcome, _, _ in decisions})
        self.assertTrue(all(resource is None and reference is None
                            for outcome, resource, reference in decisions if outcome == "denied"))

    def test_other_tenant_and_missing_detail_share_the_concealed_response(self):
        proof = self.org_admin(pg.TENANT_B)
        replies = [self.request(f"{AUDIT_PATH}/{event_id}", proof=proof)
                   for event_id in (self.event_id, str(uuid4()))]
        for status, headers, body in replies:
            self.assertEqual((status, body["code"]), (404, "not_found"))
            self.assertNotIn("etag", headers)
        for name in ("content-type", "content-length", "cache-control"):
            self.assertEqual(replies[0][1][name], replies[1][1][name])
        self.assertEqual({**replies[0][2], "request_id": ""}, {**replies[1][2], "request_id": ""})
        status, _, body = self.request(proof=proof)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"], [])

    def test_current_assignment_and_session_are_rechecked(self):
        with self.authority.connect() as sql:
            sql.execute("""
                UPDATE core.staff_assignment SET validity = tstzrange(
                    clock_timestamp() - interval '2 days', clock_timestamp() - interval '1 day')
                WHERE (tenant_id, user_id) = (%s, %s)
                """, (pg.TENANT_A, self.fixture.actor))
        status, _, body = self.request(f"{AUDIT_PATH}/{self.event_id}")
        self.assertEqual((status, body["code"]), (404, "not_found"))
        with self.authority.connect() as sql:
            sql.execute("""UPDATE core.session SET idle_expires_at = clock_timestamp() - interval '1 minute'
                           WHERE token_sha256 = %s""", (sha256(self.proof.encode()).digest(),))
        status, _, body = self.request()
        self.assertEqual((status, body["code"]), (401, "unauthenticated"))

    def test_cursor_pages_visible_events_without_exposing_other_filters(self):
        self.fixture.upload(self.batch, b"pseudo_id\nSYN-L2-913\n")
        status, _, page = self.request(query={"limit": "1"})
        self.assertEqual(status, 200, page)
        self.assertTrue(page["page"]["has_more"])
        cursor = page["page"]["next_cursor"]
        self.assertIsInstance(cursor, str)
        status, _, continuation = self.request(query={"limit": "1", "cursor": cursor})
        self.assertEqual(status, 200, continuation)
        self.assertNotEqual(continuation["data"][0]["event_id"], page["data"][0]["event_id"])
        status, _, body = self.request(query={"limit": "1", "cursor": cursor, "action": "import.batch_created"})
        self.assertEqual((status, body["code"]), (400, "malformed_request"))

    def test_chain_status_is_org_admin_only_and_has_no_hash_projection(self):
        route = "/api/v1/audit/chain-status"
        status, _, body = self.request(route)
        self.assertEqual((status, body["code"]), (403, "forbidden"))
        admin = self.org_admin(pg.TENANT_A)
        status, _, body = self.request(route, proof=admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["verification"], "intact")
        self.assertEqual(set(body), {"verification", "head_seq", "last_verified_at", "anchor_state"})
        self.assertEqual(body["anchor_state"], "not_configured")
        with self.authority.connect() as sql:
            sql.execute("""
                INSERT INTO audit.audit_event
                    (tenant_id,id,occurred_at,event_type,action,outcome,event_hash)
                VALUES (%s,%s,clock_timestamp(),%s,%s,'succeeded',%s)
                """, (pg.TENANT_A, str(uuid4()), "import.staged", "import.staged", "0" * 64))
        status, _, body = self.request(route, proof=admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["verification"], "broken")

    def test_review_visibility_checks_exact_catalogue_and_current_manager(self):
        from test_s2_bl_008_coordination_postgres import Bl008CoordinationPostgresTests

        review = Bl008CoordinationPostgresTests()
        review.setUp()
        review._assign()
        proof = review.credentials["session_proof"]
        self.assertEqual(review.tenant, pg.TENANT_A)
        with self.authority.connect() as sql:
            event, = sql.execute("""
                SELECT audit_event_id FROM decision.review_coordination_command
                WHERE tenant_id = %s AND recommendation_id = %s
                """, (review.tenant, review.scope["id"])).fetchone()
            unregistered = str(uuid4())
            sql.execute("""
                INSERT INTO audit.audit_event
                    (tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,resource_id,action,outcome)
                VALUES (%s,%s,clock_timestamp(),'review.unregistered',%s,'TrainingManager',
                        'R16',%s,'review.unregistered','succeeded')
                """, (review.tenant, unregistered, review.actor, review.scope["id"]))
        status, _, body = self.request(proof=proof)
        self.assertEqual(status, 200, body)
        self.assertEqual([(row["event_id"], row["action"]) for row in body["data"]],
                         [(str(event), "U")])
        self.assertEqual(self.request(f"{AUDIT_PATH}/{unregistered}", proof=proof)[0], 404)
        with self.authority.connect() as sql:
            sql.execute("""
                UPDATE core.session SET revoked_at = clock_timestamp()
                WHERE token_sha256 = %s
                """, (sha256(proof.encode()).digest(),))
        self.assertEqual(self.request(proof=proof)[0], 401)

    def test_triage_metadata_hides_protected_response_and_label_evidence(self):
        from test_s2_bl_015_postgres import Bl015PostgresTests

        triage = Bl015PostgresTests()
        triage.setUp()
        self.addCleanup(triage.doCleanups)
        with triage.app() as sql:
            triage.label(sql)
        proof = triage.fixture.session_proof
        self.proof_brokers[proof] = triage.fixture.proofs[triage.tenant]
        status, _, body = self.request(proof=proof, query={"resource_type": "R15", "action": "C"})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["data"]), 1, body)
        event, = body["data"]
        self.assertEqual(event["action"], "C")
        projected = json.dumps(event)
        self.assertNotIn(str(triage.response), projected)
        self.assertNotIn("assessment", projected)
        self.assertNotIn("redacted", projected)
        self.assertIsNone(event.get("resource_ref"))
        status, _, body = self.request(proof=proof, query={"resource_ref": str(triage.response)})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"], [])
