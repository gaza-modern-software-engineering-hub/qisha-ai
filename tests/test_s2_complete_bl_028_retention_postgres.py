"""PostgreSQL proof for retention schedule proposals (migration 048)."""
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

ENABLED = os.getenv("QISHA_BL025_POSTGRES") == "1"
PATH = "/api/v1/retention-schedules"
PROPOSE = "SELECT app.m14_propose_retention_schedule(%s,%s,%s,%s,%s,%s)"
LIST = "SELECT app.m14_list_retention_schedules(%s)"
READERS = ("OrgAdmin", "MEOfficer", "ExpertApprover")


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class RetentionSchedulePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_qisha_int001_authority as authority
        authority.AuthorityFoundationTests.setUpClass()
        cls.authority = authority

    def setUp(self):
        self.fixture = self.authority.AuthorityFoundationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.tenant, self.foreign = self.fixture.tenant, self.fixture.foreign
        self.tenants = {}

    def session(self, role="OrgAdmin", *, tenant=None, scoped=False, step_up=True):
        tenant = tenant or self.tenant
        user, assignment, proof, csrf = uuid4(), uuid4(), str(uuid4()), str(uuid4())
        with self.fixture.connect() as db:
            db.execute("INSERT INTO core.user_account VALUES (%s,%s,1,true)", (tenant, user))
            db.execute("""INSERT INTO gov.role_assignment
                    (tenant_id,id,user_id,role,program_id,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,%s,%s,tstzrange(clock_timestamp()-interval '1 minute',NULL),%s,%s,%s)""",
                       (tenant, assignment, user, role, self.fixture.program if scoped else None,
                        self.fixture.user, self.fixture.reviewer, uuid4()))
            db.execute("""INSERT INTO core.session (tenant_id,id,user_id,role_assignment_id,token_sha256,
                    csrf_sha256,auth_epoch,idle_expires_at,absolute_expires_at,step_up_expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,1,clock_timestamp()+interval '1 minute',
                    clock_timestamp()+interval '2 minutes',
                    CASE WHEN %s THEN clock_timestamp()+interval '1 minute' END)""",
                       (tenant, uuid4(), user, assignment, sha256(proof.encode()).digest(),
                        sha256(csrf.encode()).digest(), step_up))
        self.tenants[proof] = tenant
        return SimpleNamespace(proof=proof, csrf=csrf, user=user, role=role, tenant=tenant)

    @contextmanager
    def application(self, proof):
        with self.fixture.connect("qisha_app") as db:
            self.fixture.bind(db, self.tenants.get(proof, self.tenant))
            yield db

    def propose(self, actor, category="results", *, key=None, code="synthetic_reason", note=None, csrf=None):
        with self.application(actor.proof) as db:
            return db.execute(PROPOSE, (actor.proof, csrf or actor.csrf, key or uuid4(), category,
                                        code, note)).fetchone()[0]

    def listed(self, actor):
        with self.application(actor.proof) as db:
            return db.execute(LIST, (actor.proof,)).fetchone()[0]

    def query(self, statement, *values):
        with self.fixture.connect() as db:
            return db.execute(statement, values).fetchall()

    def denials(self, actor):
        return [row[0] for row in self.query(
            "SELECT reason_code FROM audit.audit_event WHERE tenant_id=%s AND actor_id=%s "
            "AND outcome='denied' AND event_type='access.decision' AND resource_type='R01' "
            "ORDER BY occurred_at", actor.tenant, str(actor.user))]

    def rows(self, tenant=None):
        return self.query("SELECT count(*) FROM gov.retention_schedule WHERE tenant_id=%s",
                          tenant or self.tenant)[0][0]

    def test_proposal_persists_as_non_effective_and_is_audited(self):
        actor = self.session()
        result = self.propose(actor, note="ملاحظة synthetic")
        self.assertFalse(result["replayed"])
        schedule = result["schedule"]
        self.assertEqual(set(schedule), {"id", "data_category", "period", "status", "version"})
        self.assertEqual({**schedule, "id": None}, {
            "id": None, "data_category": "results", "period": None, "status": "proposed", "version": 1})
        self.assertEqual(self.query("SELECT reason_code,reason_note,drafted_by FROM gov.retention_schedule "
                                    "WHERE tenant_id=%s", self.tenant),
                         [("synthetic_reason", "ملاحظة synthetic", actor.user)])
        event, = self.query("SELECT actor_id,actor_role,resource_type,resource_id,action,outcome,"
                            "justification_ref,to_jsonb(e)::text FROM audit.audit_event e "
                            "WHERE tenant_id=%s AND event_type='retention.proposed'", self.tenant)
        self.assertEqual(event[:7], (str(actor.user), "OrgAdmin", "R01", schedule["id"], "U",
                                     "succeeded", UUID(schedule["id"])))
        self.assertNotIn("synthetic", event[7].replace("L2 SYNTHETIC", ""))
        self.assertEqual(self.listed(actor), {"data": [schedule]})

    def test_versions_advance_per_category_and_the_list_shows_the_latest(self):
        actor = self.session()
        first, second = self.propose(actor), self.propose(actor)
        audit = self.propose(actor, "audit")
        self.assertEqual([r["schedule"]["version"] for r in (first, second, audit)], [1, 2, 1])
        self.assertEqual(self.listed(actor)["data"], [audit["schedule"], second["schedule"]])
        self.assertEqual(self.rows(), 3)

    def test_only_the_contracted_roles_may_list(self):
        self.propose(self.session())
        for role in READERS:
            with self.subTest(role=role):
                actor = self.session(role, step_up=False)
                self.assertEqual(len(self.listed(actor)["data"]), 1)
                self.assertEqual(self.denials(actor), [])
                # R01 is read at institution scope; an assignment to one program does not carry it.
                limited = self.session(role, scoped=True, step_up=False)
                self.assertEqual(self.listed(limited), {"code": "forbidden"})
                self.assertEqual(self.denials(limited), ["scope_denied"])
        for role in ("TrainingManager", "Trainer", "Trainee"):
            with self.subTest(role=role):
                actor = self.session(role)
                self.assertEqual(self.listed(actor), {"code": "forbidden"})
                self.assertEqual(self.denials(actor), ["no_rule"])

    def test_database_and_canonical_policy_agree_on_who_may_propose(self):
        from qisha.modules.m01.contracts import Role
        from qisha.modules.m02.policy import (
            RETENTION_PROPOSE_PURPOSE, Decision, FeatureFlags, Principal, Resource, authorize)
        for role in Role:
            for step_up in (True, False):
                with self.subTest(role=role, step_up=step_up):
                    actor = self.session(role.value, step_up=step_up)
                    before = self.rows()
                    result = self.propose(actor)
                    policy = authorize(
                        principal=Principal(str(self.tenant), str(actor.user), role, "session", 1),
                        resource=Resource(str(self.tenant), "R01", None, None, None, None, "proposed", "L2"),
                        action="U", purpose=RETENTION_PROPOSE_PURPOSE, as_of=datetime.now(timezone.utc),
                        features=FeatureFlags(False, False, False), assignments=None, assignment_duty=None,
                        grant=None, resolve_audit_reference=None, fresh_step_up=step_up,
                        authority_current=None, artifact_parties=frozenset(),
                        eligible_reviewers=frozenset(), record_event=lambda event: None)
                    expected = {Decision.PERMIT: None, Decision.REAUTH_REQUIRED: "reauth_required"}.get(
                        policy.decision, "forbidden")
                    self.assertEqual(result.get("code"), expected)
                    self.assertEqual(self.rows() - before, 0 if expected else 1)
                    self.assertEqual(self.denials(actor), [policy.reason_code.value] if expected else [])

    def test_scope_csrf_and_session_failures_write_nothing(self):
        limited = self.session(scoped=True)
        self.assertEqual(self.propose(limited), {"code": "forbidden"})
        self.assertEqual(self.denials(limited), ["scope_denied"])
        actor = self.session()
        self.assertEqual(self.propose(actor, csrf="wrong"), {"code": "csrf_rejected"})
        self.assertEqual(self.denials(actor), ["csrf_rejected"])
        self.query("UPDATE core.session SET revoked_at=clock_timestamp() WHERE token_sha256=%s RETURNING 1",
                   sha256(actor.proof.encode()).digest())
        self.assertEqual(self.propose(actor), {"code": "unauthenticated"})
        self.assertEqual(self.listed(actor), {"code": "unauthenticated"})
        self.assertEqual(self.rows(), 0)

    def test_invalid_values_are_refused_by_the_database(self):
        actor = self.session()
        for change in ({"category": "other"}, {"category": None}, {"code": None}, {"code": "a b"},
                       {"code": "x" * 81}, {"note": "x" * 1001}):
            with self.subTest(change=change):
                self.assertEqual(self.propose(actor, **change), {"code": "validation_failed"})
        with self.application(actor.proof) as db:
            self.assertEqual(db.execute(PROPOSE, (actor.proof, actor.csrf, None, "results", "ok", None))
                             .fetchone()[0], {"code": "validation_failed"})
        self.assertEqual(self.rows(), 0)

    def test_replay_reauthorizes_and_a_changed_request_conflicts(self):
        actor, key = self.session(), uuid4()
        first = self.propose(actor, key=key)
        self.assertEqual(self.propose(actor, key=key), {**first, "replayed": True})
        for change in ({"category": "audit"}, {"code": "other_reason"}, {"note": "added"}):
            self.assertEqual(self.propose(actor, key=key, **change), {"code": "idempotency_key_reused"})
        self.assertEqual(self.rows(), 1)
        self.assertEqual(self.query("SELECT count(*) FROM audit.audit_event WHERE tenant_id=%s "
                                    "AND event_type='retention.proposed'", self.tenant), [(1,)])
        self.assertFalse(self.propose(self.session(), key=key)["replayed"])
        self.query("UPDATE core.session SET step_up_expires_at=NULL WHERE token_sha256=%s RETURNING 1",
                   sha256(actor.proof.encode()).digest())
        self.assertEqual(self.propose(actor, key=key), {"code": "reauth_required"})

    def test_concurrent_retries_create_one_version(self):
        actor, key = self.session(), uuid4()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.propose(actor, key=key), range(4)))
        self.assertEqual(sorted(r["replayed"] for r in results), [False, True, True, True])
        self.assertEqual(len({r["schedule"]["id"] for r in results}), 1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            versions = list(pool.map(lambda _: self.propose(actor)["schedule"]["version"], range(4)))
        self.assertEqual(sorted(versions), [2, 3, 4, 5])

    def test_tenants_are_isolated(self):
        self.propose(self.session())
        other = self.session(tenant=self.foreign)
        self.assertEqual(self.listed(other), {"data": []})
        self.assertEqual(self.propose(other)["schedule"]["version"], 1)
        # A session of one tenant is unusable while another tenant is bound.
        self.tenants[other.proof] = self.tenant
        self.assertEqual(self.listed(other), {"code": "unauthenticated"})
        self.assertEqual(self.propose(other), {"code": "unauthenticated"})
        with self.fixture.connect() as db:
            db.execute("SET ROLE qisha_f05_03_owner")
            self.assertEqual(db.execute("SELECT count(*) FROM gov.retention_schedule").fetchone()[0], 0)

    def test_history_is_append_only_and_nothing_can_become_effective(self):
        import psycopg
        actor = self.session()
        self.propose(actor)
        for statement in ("UPDATE gov.retention_schedule SET reason_code='changed'",
                          "DELETE FROM gov.retention_schedule"):
            with self.subTest(statement), self.fixture.connect() as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(statement)
        copy = """INSERT INTO gov.retention_schedule (tenant_id,id,data_category,version,period,status,
                reason_code,drafted_by,drafted_at,key_digest,payload_digest)
            SELECT tenant_id,gen_random_uuid(),data_category,9,{},{},reason_code,drafted_by,drafted_at,
                sha256('x'),payload_digest FROM gov.retention_schedule"""
        for period, status in (("interval '1 year'", "'proposed'"), ("NULL", "'approved'"),
                               ("NULL", "'superseded'")):
            with self.subTest(period=period, status=status), self.fixture.connect() as db:
                with self.assertRaises(psycopg.errors.CheckViolation):
                    db.execute(copy.format(period, status))

    def test_objects_are_closed_to_everyone_but_the_application(self):
        import psycopg
        actor = self.session()
        for statement in ("SELECT * FROM gov.retention_schedule",
                          "INSERT INTO gov.retention_schedule (tenant_id) VALUES (NULL)"):
            with self.subTest(statement), self.application(actor.proof) as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(statement)
        self.assertEqual(self.query("SELECT relrowsecurity,relforcerowsecurity FROM pg_class "
                                    "WHERE oid='gov.retention_schedule'::regclass"), [(True, True)])
        functions = self.query(
            "SELECT proname,prosecdef,proconfig,has_function_privilege('qisha_app',oid,'EXECUTE'),"
            "has_function_privilege('qisha_worker',oid,'EXECUTE'),pg_get_userbyid(proowner) "
            "FROM pg_proc WHERE proname LIKE 'm14%%' ORDER BY proname")
        self.assertEqual(functions, [
            (name, True, ["search_path=pg_catalog"], True, False, "qisha_f05_03_owner")
            for name in ("m14_list_retention_schedules", "m14_propose_retention_schedule")])

    def test_mounted_routes_use_the_current_session(self):
        from qisha.composition import create_app, create_postgres_retention_app
        from qisha.modules.m01.session import SessionPolicy
        from test_f05_04_session import ORIGIN, POLICY
        policy, actor = SessionPolicy(**POLICY), self.session()
        manager = self.session("TrainingManager")
        app = create_app(sessions=SimpleNamespace(policy=policy), retention_app=create_postgres_retention_app(
            open_application=self.application, session_policy=policy))

        def call(method, who, body=None, path=PATH):
            captured, raw = {}, json.dumps(body).encode()
            data = b"".join(app({
                "REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_TYPE": "application/json",
                "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw),
                "HTTP_COOKIE": "__Host-qisha_session=" + who.proof, "HTTP_X_CSRF_TOKEN": who.csrf,
                "HTTP_ORIGIN": ORIGIN, "HTTP_SEC_FETCH_SITE": "same-origin",
                "HTTP_IDEMPOTENCY_KEY": str(uuid4()),
            }, lambda status, headers: captured.update(status=int(status[:3]))))
            return captured["status"], json.loads(data)

        body = {"data_category": "sessions", "justification": {"code": "synthetic_reason"}}
        status, created = call("POST", actor, body)
        self.assertEqual(status, 201, created)
        status, listing = call("GET", actor)
        self.assertEqual((status, listing["data"]), (200, [created]))
        self.assertEqual(call("POST", actor, {**body, "period": "P1Y"})[0], 422)
        self.assertEqual([call(method, manager, body)[0] for method in ("GET", "POST")], [403, 403])
        self.assertEqual(self.denials(manager), ["no_rule", "no_rule"])
        for path in (PATH + "/" + created["id"] + "/approve", "/api/v1/deletion-jobs"):
            self.assertEqual(call("POST", actor, {}, path)[0], 404)
        self.assertEqual(self.rows(), 1)


if __name__ == "__main__":
    unittest.main()
