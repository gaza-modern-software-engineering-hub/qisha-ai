"""PostgreSQL proof for the trainee's own Passport (migration 050).

Runs come from the real approved-definition, leased-worker and committed-run
producer. Trainee accounts are bound only through the API-A-02 command.
"""
import json
import os
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import test_s1_bl_027_aggregate_command_postgres as producer

ENABLED = os.getenv("QISHA_BL025_POSTGRES") == "1"
CREATE = "SELECT app.m01_create_trainee_account(%s,%s,%s,%s,%s)"
READ = "SELECT app.m10_own_passport(%s)"
DIMENSIONS = ("attendance", "completion", "learning_improvement", "threshold_attainment",
              "evidence_sufficiency", "reviewed_practical_competency", "institutional_certification")
REPOSITORY_ENGINES = ("S1-BL-026/1", "S1-BL-026/2", "S1-BL-026/3")


class PassportFixture:
    """Session, account and read helpers over an AuthorityFoundationTests fixture."""

    def use(self, fixture):
        self.fixture, self.tenant, self.program = fixture, fixture.tenant, fixture.program
        self.tenants = {}
        # The migration leaves the binding command closed; only this suite opens it, temporarily.
        command = "FUNCTION app.m01_create_trainee_account(text,text,uuid,text,uuid)"
        self.assertEqual(self.query("SELECT has_function_privilege('qisha_app',%s,'EXECUTE')",
                                    command.removeprefix("FUNCTION ")), [(False,)])
        self.change(f"GRANT EXECUTE ON {command} TO qisha_app")
        self.addCleanup(self.change, f"REVOKE EXECUTE ON {command} FROM qisha_app")

    def query(self, statement, *values):
        with self.fixture.connect() as db:
            return db.execute(statement, values).fetchall()

    def change(self, statement, *values):
        with self.fixture.connect() as db:
            return db.execute(statement, values).rowcount

    def session(self, role, *, user=None, tenant=None, program=None, cohort=None, assignment=None):
        """Sign a user in directly; account and role issue have no route on main."""
        tenant = tenant or self.tenant
        assignment, proof, csrf = assignment or uuid4(), str(uuid4()), str(uuid4())
        with self.fixture.connect() as db:
            if user is None:
                user = uuid4()
                db.execute("INSERT INTO core.user_account VALUES (%s,%s,1,true)", (tenant, user))
            db.execute("""INSERT INTO gov.role_assignment
                    (tenant_id,id,user_id,role,program_id,cohort_id,validity,requested_by,approved_by,audit_ref)
                VALUES (%s,%s,%s,%s,%s,%s,tstzrange(clock_timestamp()-interval '1 minute',NULL),%s,%s,%s)""",
                       (tenant, assignment, user, role, program, cohort,
                        self.fixture.user, self.fixture.reviewer, uuid4()))
            db.execute("""INSERT INTO core.session (tenant_id,id,user_id,role_assignment_id,token_sha256,
                    csrf_sha256,auth_epoch,idle_expires_at,absolute_expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,1,clock_timestamp()+interval '3 minutes',
                    clock_timestamp()+interval '4 minutes')""",
                       (tenant, uuid4(), user, assignment, sha256(proof.encode()).digest(),
                        sha256(csrf.encode()).digest()))
        self.tenants[proof] = tenant
        return SimpleNamespace(proof=proof, csrf=csrf, user=user, role=assignment, tenant=tenant)

    @contextmanager
    def application(self, proof):
        with self.fixture.connect("qisha_app") as db:
            self.fixture.bind(db, self.tenants.get(proof, self.tenant))
            yield db

    def create(self, admin, trainee, *, handle=None, key=None, csrf=None):
        with self.application(admin.proof) as db:
            return db.execute(CREATE, (admin.proof, csrf or admin.csrf, key or uuid4(),
                                       handle or "l2." + uuid4().hex, trainee)).fetchone()[0]

    def trainee(self, admin, trainee, *, program=None, **options):
        """Create the account through its command, then sign it in."""
        answer = self.create(admin, trainee, **options)
        self.assertNotIn("code", answer)
        return self.session("Trainee", user=UUID(answer["user"]["id"]), program=program or self.program)

    def activate(self, tenant=None):
        """Positive evidence that the tenant is institutional, as the maintainer's activation leaves it."""
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            db.execute("INSERT INTO defs.rubric_activation (tenant_id,rubric_id,content_sha256,authority_reference) "
                       "VALUES (%s,%s,%s,'TEST-ONLY')", (tenant or self.tenant, uuid4(), "0" * 64))

    def read(self, actor):
        with self.application(actor.proof) as db:
            return db.execute(READ, (actor.proof,)).fetchone()[0]

    def enroll(self, *, tenant=None, program=None):
        tenant, program = tenant or self.tenant, program or self.program
        trainee, pseudo = uuid4(), "L2-PSEUDO-" + uuid4().hex
        self.change("INSERT INTO core.trainee_in_program(tenant_id,program_id,id,pseudo_id) "
                    "VALUES(%s,%s,%s,%s)", tenant, program, trainee, pseudo)
        return trainee, pseudo

    def denials(self, actor, resource="R20"):
        return [tuple(row) for row in self.query(
            "SELECT action,reason_code FROM audit.audit_event WHERE tenant_id=%s AND actor_id=%s "
            "AND outcome='denied' AND event_type='access.decision' AND resource_type=%s "
            "ORDER BY occurred_at", actor.tenant, str(actor.user), resource)]


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class TraineeAccountPostgresTests(PassportFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_qisha_int001_authority as authority
        authority.AuthorityFoundationTests.setUpClass()
        cls.authority = authority

    def setUp(self):
        fixture = self.authority.AuthorityFoundationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.use(fixture)

    def accounts(self):
        return self.query("SELECT count(*) FROM core.trainee_account")[0][0]

    def test_an_institution_admin_creates_a_bound_account_without_privileges(self):
        admin, (trainee, _) = self.session("OrgAdmin"), self.enroll()
        answer = self.create(admin, trainee, handle="l2.trainee-01")
        user = UUID(answer["user"]["id"])
        self.assertEqual(answer, {"replayed": False, "user": {
            "id": str(user), "kind": "trainee", "login_handle": "l2.trainee-01",
            "status": "active", "trainee_in_program_id": str(trainee)}})
        self.assertEqual(self.query("SELECT auth_epoch,active FROM core.user_account WHERE id=%s", user),
                         [(1, True)])
        self.assertEqual(self.query("SELECT count(*) FROM gov.role_assignment WHERE user_id=%s", user),
                         [(0,)])
        event, = self.query("SELECT actor_id,actor_role,resource_type,resource_id,action,outcome,"
                            "to_jsonb(e)::text FROM audit.audit_event e "
                            "WHERE tenant_id=%s AND event_type='user.created'", self.tenant)
        self.assertEqual(event[:6], (str(admin.user), "OrgAdmin", "R02", str(user), "C", "succeeded"))
        self.assertNotIn("l2.trainee-01", event[6])

    def test_binding_is_one_to_one_and_replays_only_the_same_request(self):
        admin, (first, _), (second, _) = self.session("OrgAdmin"), self.enroll(), self.enroll()
        key = uuid4()
        created = self.create(admin, first, handle="l2.first", key=key)
        self.assertEqual(self.create(admin, first, handle="l2.first", key=key),
                         {**created, "replayed": True})
        self.assertEqual(self.create(admin, second, handle="l2.first", key=key),
                         {"code": "idempotency_key_reused"})
        self.assertEqual(self.create(admin, first, handle="l2.other"), {"code": "state_conflict"})
        self.assertEqual(self.create(admin, second, handle="l2.first"), {"code": "state_conflict"})
        self.assertEqual(self.accounts(), 1)

    def test_only_an_institution_admin_with_csrf_may_create(self):
        trainee, _ = self.enroll()
        for role in ("TrainingManager", "Trainer", "MEOfficer", "Trainee", "ExpertApprover"):
            with self.subTest(role=role):
                actor = self.session(role)
                self.assertEqual(self.create(actor, trainee), {"code": "forbidden"})
                self.assertEqual(self.denials(actor, "R02"), [("C", "no_rule")])
        limited = self.session("OrgAdmin", program=self.program)
        self.assertEqual(self.create(limited, trainee), {"code": "forbidden"})
        self.assertEqual(self.denials(limited, "R02"), [("C", "scope_denied")])
        admin = self.session("OrgAdmin")
        self.assertEqual(self.create(admin, trainee, csrf="wrong"), {"code": "csrf_rejected"})
        self.assertEqual(self.denials(admin, "R02"), [("C", "csrf_rejected")])
        self.assertEqual(self.create(SimpleNamespace(proof="unknown", csrf="x"), trainee),
                         {"code": "unauthenticated"})
        self.assertEqual(self.accounts(), 0)

    def test_invalid_foreign_or_ambiguous_trainees_are_refused_alike(self):
        admin, (trainee, _) = self.session("OrgAdmin"), self.enroll()
        foreign, _ = self.enroll(tenant=self.fixture.foreign)
        for target in (None, uuid4(), foreign):
            self.assertEqual(self.create(admin, target), {"code": "validation_failed"})
        for handle in ("ab", "x" * 65, "has space", "name@example", "اسم-متدرب", "line\nbreak",
                       "0599123456", "970-59-912.3456"):
            with self.subTest(handle=handle):
                self.assertEqual(self.create(admin, trainee, handle=handle), {"code": "validation_failed"})
        other = uuid4()
        self.change("INSERT INTO core.program(tenant_id,id,program_code,program_version) "
                    "VALUES(%s,%s,'L2-OTHER','1')", self.tenant, other)
        self.change("INSERT INTO core.trainee_in_program VALUES(%s,%s,%s,'L2-PSEUDO-same')",
                    self.tenant, other, trainee)
        self.assertEqual(self.create(admin, trainee), {"code": "validation_failed"})
        self.assertEqual(self.accounts(), 0)

    def test_storage_is_private_append_only_and_forced_through_functions(self):
        import psycopg
        admin, (trainee, _) = self.session("OrgAdmin"), self.enroll()
        self.create(admin, trainee)
        for statement in ("SELECT 1 FROM core.trainee_account",
                          "INSERT INTO core.trainee_account (tenant_id) VALUES (NULL)",
                          "SELECT * FROM passport.passport_dimension_v(NULL,NULL,NULL)"):
            with self.subTest(statement), self.application(admin.proof) as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(statement)
        for statement in ("UPDATE core.trainee_account SET login_handle='l2.changed'",
                          "DELETE FROM core.trainee_account"):
            with self.subTest(statement), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.change(statement)
        self.assertEqual(self.query("SELECT relrowsecurity,relforcerowsecurity FROM pg_class "
                                    "WHERE oid='core.trainee_account'::regclass"), [(True, True)])
        functions = self.query(
            "SELECT p.oid::regproc::text,prosecdef,proconfig,has_function_privilege('qisha_app',p.oid,'EXECUTE'),"
            "has_function_privilege('qisha_worker',p.oid,'EXECUTE'),pg_get_userbyid(proowner) "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid=pronamespace WHERE nspname='passport' "
            "OR proname IN ('m01_create_trainee_account','m10_own_passport') ORDER BY 1")
        public = {"app.m01_create_trainee_account", "app.m10_own_passport"}
        self.assertTrue(public < {row[0] for row in functions})
        for name, *properties in functions:
            with self.subTest(name):
                self.assertEqual(properties, [name in public, ["search_path=pg_catalog"], name in public,
                                              False, "qisha_f05_03_owner"])

    def test_reads_fail_closed_without_an_exact_current_binding(self):
        admin, (trainee, pseudo) = self.session("OrgAdmin"), self.enroll()
        # A matching handle or a Trainee role is never treated as a binding.
        unbound = self.session("Trainee", program=self.program)
        self.assertEqual(self.read(unbound), {"code": "forbidden"})
        self.assertEqual(self.denials(unbound), [("R", "scope_denied")])
        named = self.trainee(admin, self.enroll()[0], handle=pseudo)
        self.assertNotEqual(self.read(named)["trainee_pseudo_id"], pseudo)
        for role in ("OrgAdmin", "TrainingManager", "Trainer", "MEOfficer", "ExpertApprover"):
            with self.subTest(role=role):
                actor = self.session(role)
                self.assertEqual(self.read(actor), {"code": "forbidden"})
                self.assertEqual(self.denials(actor), [("R", "no_rule")])
        user = UUID(self.create(admin, trainee)["user"]["id"])
        other = uuid4()
        self.change("INSERT INTO core.program(tenant_id,id,program_code,program_version) "
                    "VALUES(%s,%s,'L2-OTHER','1')", self.tenant, other)
        elsewhere = self.session("Trainee", user=user, program=other)
        self.assertEqual(self.read(elsewhere), {"code": "forbidden"})
        self.assertEqual(self.denials(elsewhere), [("R", "scope_denied")])
        self.assertEqual(self.read(SimpleNamespace(proof="unknown")), {"code": "unauthenticated"})
        # Own scope is identity with the bound trainee, so a narrower role in the same program reads it.
        # A session binds every current assignment of its role; which one sorts first decides nothing.
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                trainee, pseudo = self.enroll()
                user = UUID(self.create(admin, trainee)["user"]["id"])
                first, second = sorted((uuid4(), uuid4()), reverse=reverse)
                self.session("Trainee", user=user, program=other, assignment=first)
                in_cohort = self.session("Trainee", user=user, program=self.program,
                                         cohort=self.fixture.cohort, assignment=second)
                self.assertEqual(self.read(in_cohort).get("trainee_pseudo_id"), pseudo)

    def test_an_empty_record_belongs_to_the_bound_program_and_ends_with_the_account(self):
        admin, (trainee, pseudo) = self.session("OrgAdmin"), self.enroll()
        actor = self.trainee(admin, trainee)
        self.assertEqual(self.read(actor), {
            "trainee_pseudo_id": pseudo, "skills": [],
            "program": {"id": str(self.program), "title_ar": "برنامج", "title_en": "Program"}})
        self.assertEqual(self.query("SELECT count(*) FROM audit.audit_event WHERE actor_id=%s",
                                    str(actor.user)), [(0,)])
        # The same session cannot be used while another tenant is bound.
        self.tenants[actor.proof] = self.fixture.foreign
        self.assertEqual(self.read(actor), {"code": "unauthenticated"})
        self.tenants[actor.proof] = self.tenant
        self.change("UPDATE gov.role_assignment SET revoked_at=clock_timestamp() WHERE id=%s", actor.role)
        self.assertEqual(self.read(actor), {"code": "unauthenticated"})
        again = self.session("Trainee", user=actor.user, program=self.program)
        self.assertEqual(self.read(again)["trainee_pseudo_id"], pseudo)
        self.change("UPDATE core.user_account SET active=false WHERE id=%s", actor.user)
        self.assertEqual(self.read(again), {"code": "unauthenticated"})

    def test_mounted_route_uses_the_current_session(self):
        from qisha.composition import create_app, create_postgres_passport_app
        from qisha.modules.m01.session import SessionPolicy
        from test_f05_04_session import POLICY
        policy = SessionPolicy(**POLICY)
        trainee, pseudo = self.enroll()
        actor, manager = self.trainee(self.session("OrgAdmin"), trainee), self.session("TrainingManager")
        app = create_app(sessions=SimpleNamespace(policy=policy), passport_app=create_postgres_passport_app(
            open_application=self.application, session_policy=policy))

        def call(who):
            captured = {}
            data = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/api/v1/me/passport",
                                 "HTTP_COOKIE": "__Host-qisha_session=" + who.proof},
                                lambda status, headers: captured.update(status=int(status[:3]))))
            return captured["status"], json.loads(data)

        status, body = call(actor)
        self.assertEqual((status, body["trainee_pseudo_id"], body["projection"]), (200, pseudo, "P-OWN"))
        # A tenant that nobody registered or activated stays labelled synthetic.
        self.assertIs(body["meta"]["synthetic"], True)
        self.activate(self.fixture.foreign)
        self.assertIs(call(actor)[1]["meta"]["synthetic"], True)
        self.activate()
        self.assertIs(call(actor)[1]["meta"]["synthetic"], False)
        # Both gates exclude each other; if both were ever recorded, the label stays on.
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            db.execute("INSERT INTO defs.synthetic_tenant (tenant_id,registered_reference) VALUES (%s,'TEST-ONLY')",
                       (self.tenant,))
        self.assertIs(call(actor)[1]["meta"]["synthetic"], True)
        status, body = call(manager)
        self.assertEqual((status, body["code"]), (403, "forbidden"))
        self.assertEqual(self.denials(manager), [("R", "no_rule")])


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class PassportDerivationPostgresTests(PassportFixture, unittest.TestCase):
    def with_runs(self, check, *, evidence=None, raw_only=False):
        def run(client, me, application, requests):
            self.use(client.fixture)
            self.requests = requests
            check(self.session("OrgAdmin"))

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=raw_only, after_sources=run, evidence=evidence)

    def members(self, position):
        """Trainees of one group in the order the producer was given their scores."""
        rows = self.query(
            'SELECT t.id FROM "import".source_record s JOIN measure.calculation_run r '
            "ON (r.tenant_id,r.batch_id)=(s.tenant_id,s.batch_id) JOIN core.trainee_in_program t "
            "ON (t.tenant_id,t.program_id,t.pseudo_id)=(r.tenant_id,r.program_id,s.cells->>'trainee_pseudo_id') "
            "WHERE r.id=%s GROUP BY t.id ORDER BY min(s.row_locator)", self.requests[position]["run_id"])
        return [row[0] for row in rows]

    def dimensions(self, actor):
        skill, = self.read(actor)["skills"]
        self.assertEqual([item["dimension"] for item in skill["dimensions"]], list(DIMENSIONS))
        return {item.pop("dimension"): item for item in skill["dimensions"]}

    def copy_batch(self, position, *, same_assessment=False, skill=None, instrument=None, raw=False):
        """A second committed import for the same frozen roster, by default of another assessment."""
        batch = uuid4()
        self.assertEqual(self.change("""INSERT INTO "import".import_batch
            SELECT (jsonb_populate_record(b, jsonb_build_object('id',%s::text,'replay_key',%s::text,
              'destination',jsonb_set(CASE WHEN %s THEN b.destination ELSE jsonb_set(b.destination,
                '{validation,occurrences}',jsonb_build_object('pre',gen_random_uuid(),'post',gen_random_uuid()))
              END,'{versions,skills,id}',coalesce(to_jsonb(%s::text),b.destination#>'{versions,skills,id}'))))).*
              FROM "import".import_batch b JOIN measure.calculation_run r
                ON (r.tenant_id,r.batch_id)=(b.tenant_id,b.id) WHERE r.id=%s""",
                                     batch, str(uuid4()), same_assessment, skill,
                                     self.requests[position]["run_id"]), 1)
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            if instrument:
                db.execute("""UPDATE "import".import_batch SET destination=jsonb_set(destination,
                    '{versions,instruments,id}',to_jsonb(%s::text)) WHERE id=%s""", (instrument, batch))
            if raw:
                db.execute("""UPDATE "import".import_batch SET destination=(destination
                    #- '{versions,skills}' #- '{versions,skill-maps}' #- '{versions,targets}')
                    || '{"measurement_mode":"raw_units"}' WHERE id=%s""", (batch,))
        return str(batch)

    def remove_batch(self, batch):
        """Fixture reset only: history triggers stay on for every other connection."""
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            db.execute("DELETE FROM measure.calculation_run WHERE batch_id=%s", (batch,))
            db.execute('DELETE FROM "import".import_batch WHERE id=%s', (batch,))

    def copy_definition(self, kind, **changes):
        """Another approved definition of this kind, or another version of the one in use."""
        definition = str(uuid4())
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            db.execute("""INSERT INTO defs.skill_version
                SELECT (jsonb_populate_record(s,%s::jsonb)).* FROM defs.skill_version s
                  JOIN "import".import_batch b ON b.tenant_id=s.tenant_id
                   AND b.destination#>>ARRAY['versions',%s,'id']=s.id::text
                  JOIN measure.calculation_run r ON (r.tenant_id,r.batch_id)=(b.tenant_id,b.id)
                 WHERE r.id=%s""", (json.dumps({"id": definition, **changes}), kind, self.requests[0]["run_id"]))
        return definition

    def assert_withheld(self, actor):
        """No value and no source is presented while two unordered batches may both apply."""
        shown = self.dimensions(actor)
        for name, status in zip(DIMENSIONS[2:5], ("unavailable", "unavailable", "insufficient")):
            self.assertEqual(shown[name], {"status": status, "reason_code": "stale", "needs_re_review": True})
        for name in (*DIMENSIONS[:2], *DIMENSIONS[5:]):
            self.assertIs(shown[name]["needs_re_review"], False)

    def seen(self, member, occasion, score, days):
        return {"source_record_id": str(uuid4()), "row_locator": 1, "member": str(member),
                "occasion": occasion, "score": score, "separator": ".", "attempt_seq": 1,
                "assessed_at": datetime.now(timezone.utc) + timedelta(days=days), "status": "accepted"}

    def save_snapshot(self, position, edit, *, batch=None):
        """Store a snapshot the producer would refuse, under its own correct digest."""
        from qisha.modules.m06.provenance import _decode, _payload
        run, source = str(uuid4()), self.requests[position]["run_id"]
        snapshot = _decode(json.loads(self.query(
            "SELECT snapshot_payload FROM measure.calculation_run WHERE id=%s", source)[0][0]))
        edit(snapshot)
        payload = _payload(snapshot)
        self.change("""INSERT INTO measure.calculation_run
            SELECT tenant_id,program_id,cohort_id,group_id,roster_version_id,%s,coalesce(%s,batch_id),%s,%s,
              result_payload,clock_timestamp() FROM measure.calculation_run WHERE id=%s""",
                    run, batch, sha256(payload.encode()).hexdigest(), payload, source)
        return run

    def mark_stale(self, run):
        self.change("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                    "VALUES(%s,%s,'stale')", self.tenant, run)

    def replace_run(self, position, *, batch=None, **changes):
        """Save a later run of the same committed source, or of another batch."""
        from qisha.modules.m06.provenance import CalculationRun, _decode
        from qisha.modules.m06.provenance_postgres import load_run, save_run
        scope = {k: v for k, v in self.requests[position].items() if k != "run_id"}
        with self.fixture.connect() as db:
            original = load_run(db, scope, self.requests[position]["run_id"])
            snapshot = _decode(json.loads(original.storage_payload()["snapshot_payload"]))
            batch = batch or original.source["batch"]
            changes["source"] = {**original.source, "batch": batch}
            run = CalculationRun.create(snapshot={**snapshot, **changes})
            save_run(db, scope, batch, run)
        return run, {**snapshot, **changes}

    def test_a_trainee_in_a_small_group_sees_only_their_own_exact_values(self):
        def check(admin):
            first, second = self.members(0)
            actor = self.trainee(admin, first)
            record = self.read(actor)
            skill, = record["skills"]
            self.assertEqual(set(record), {"trainee_pseudo_id", "program", "skills"})
            self.assertEqual(set(skill), {"skill_version_id", "skill_label", "dimensions"})
            self.assertEqual(skill["skill_label"], {"ar": "مهارة اصطناعية", "en": "Synthetic skill"})
            run = str(self.requests[0]["run_id"])
            current = {"needs_re_review": False, "source_ref": run}
            fixed = {"needs_re_review": False}
            self.assertEqual(self.dimensions(actor), {
                "attendance": {**fixed, "status": "unassessed", "reason_code": "NO_APPROVED_SOURCE"},
                "completion": {**fixed, "status": "unassessed", "reason_code": "NO_APPROVED_SOURCE"},
                "learning_improvement": {**current, "status": "available", "value": {
                    "state": "available", "exact": "20", "unit": "pp", "display": "20.00",
                    "display_text": "+20.00 pp"}},
                "threshold_attainment": {**current, "status": "attained"},
                "evidence_sufficiency": {**current, "status": "sufficient"},
                "reviewed_practical_competency": {**fixed, "status": "unassessed"},
                "institutional_certification": {**fixed, "status": "external_not_recorded"}})
            text = json.dumps(record)
            for other in self.query("SELECT id::text,pseudo_id FROM core.trainee_in_program "
                                    "WHERE id<>%s", first):
                for value in other:
                    self.assertNotIn(value, text)
            # The other group in the same program is a different run and value.
            peer = self.trainee(admin, self.members(1)[0])
            improvement = self.dimensions(peer)["learning_improvement"]
            self.assertEqual(improvement["value"]["display_text"], "-10.00 pp")
            self.assertEqual(improvement["source_ref"], str(self.requests[1]["run_id"]))
            self.assertEqual(self.dimensions(peer)["threshold_attainment"]["status"], "not_attained")
            self.assertEqual(self.query("SELECT count(*) FROM measure.aggregate_read_context"), [(0,)])
        self.with_runs(check)

    def test_missing_evidence_is_unavailable_with_its_reason_and_never_zero(self):
        def check(admin):
            expected = (
                (("unavailable", "EX-MISSING-PRE"), ("attained", None), ("sufficient", None)),
                (("unavailable", "EX-MISSING-POST"), ("unavailable", "EX-MISSING-POST"),
                 ("partial", "EX-MISSING-POST")),
                (("available", None), ("not_attained", None), ("sufficient", None)),
            )
            for trainee, statuses in zip(self.members(0), expected, strict=True):
                shown = self.dimensions(self.trainee(admin, trainee))
                self.assertEqual(tuple(
                    (shown[name]["status"], shown[name].get("reason_code")) for name in DIMENSIONS[2:5]),
                    statuses)
                self.assertEqual("value" in shown["learning_improvement"], statuses[0][0] == "available")
            # The threshold uses the exact value, not the rounded 80.00.
            self.assertEqual(shown["learning_improvement"]["value"], {
                "state": "available", "exact": "9999/200", "unit": "pp",
                "display": "50.00", "display_text": "+50.00 pp"})
        self.with_runs(check, evidence={0: [(None, "85"), ("70", None), ("30", "79.995")]})

    def test_every_trainee_matches_the_pinned_engine_for_every_input_shape(self):
        from qisha.modules.m06.provenance import _ENGINE_HANDLERS, _INPUTS

        def expected(snapshot, member):
            inputs = {key: snapshot[key] for key in snapshot.keys() & _INPUTS}
            seen = [o["assessed_at"] for o in inputs["observations"] if o["member"] in inputs["eligible"]]
            approved = inputs["policy_approved_at"]
            if approved is not None and (not seen or approved >= min(seen)):
                approved = None
            return _ENGINE_HANDLERS[snapshot["engine_version"]](**{
                **inputs, "eligible": [member], "policy_approved_at": approved,
                "observations": [o for o in inputs["observations"] if o["member"] == member]})

        def check(admin):
            actors = {str(t): self.trainee(admin, t) for t in self.members(0)}
            one, two, three = actors
            at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=1)

            def seen(member, occasion, score, minutes=0, seq=1, separator="."):
                return {"source_record_id": str(uuid4()), "row_locator": 1, "member": member,
                        "occasion": occasion, "score": score, "separator": separator,
                        "assessed_at": at + timedelta(minutes=minutes), "attempt_seq": seq,
                        "status": "accepted"}
            pair = [seen(m, o, s) for m in actors for o, s in (("pre", "40"), ("post", "80"))]
            before, after = at - timedelta(days=1), at + timedelta(days=1)
            shapes = {
                "first valid attempt, never the best": dict(policy_approved_at=before, observations=[
                    *pair, seen(one, "post", "99", 5), seen(two, "pre", "10", 0, 2)]),
                "several attempts without an effective policy": dict(policy_approved_at=after, observations=[
                    *pair, seen(one, "post", "99", 5), seen(two, "pre", "10", 5)]),
                "several attempts without any policy": dict(policy_approved_at=None, observations=[
                    *pair, seen(three, "post", "81", 5)]),
                "tied attempts with different and equal scores": dict(policy_approved_at=before, observations=[
                    *pair, seen(one, "post", "81"), seen(two, "post", "80.0")]),
                "out of range values are skipped": dict(policy_approved_at=before, observations=[
                    seen(one, "pre", "40"), seen(one, "post", "101"), seen(one, "post", "70", 5),
                    seen(two, "pre", "-1"), seen(two, "post", "80"), seen(three, "post", "200")]),
                "scale, repeating fractions and rounding": dict(bounds=(1, "7"), target="66.67", observations=[
                    seen(one, "pre", "2"), seen(one, "post", "5"), seen(two, "pre", "5,5", separator=","),
                    seen(two, "post", "2,25", separator=","), seen(three, "pre", "1"),
                    seen(three, "post", "1.0003")]),
                "Arabic digits and decimal separator": dict(observations=[
                    seen(one, "pre", "٤٠"), seen(one, "post", "٧٩٫٥"), seen(two, "pre", "40"),
                    seen(two, "post", "+80")]),
                "individual applicability": dict(
                    applicability={one: True, two: False}, universal_applicability=False, observations=pair),
                "no approved target": dict(target=None, observations=pair),
                "not eligible any more": dict(eligible=(one, two), observations=pair),
            }
            for engine in REPOSITORY_ENGINES:
                for name, changes in shapes.items():
                    if engine != REPOSITORY_ENGINES[-1] and "Arabic" in name:
                        continue  # Retained engines reject that separator, so no such run exists.
                    run, snapshot = self.replace_run(0, engine_version=engine, **changes)
                    for member, actor in actors.items():
                        with self.subTest(name, engine=engine, member=member):
                            self.compare(run, snapshot, member, actor, expected)
        self.with_runs(check, evidence={0: [("40", "80")] * 3})

    def compare(self, run, snapshot, member, actor, expected):
        if member not in snapshot["eligible"]:
            # A later run of the same source superseded the one that included this person.
            shown = self.dimensions(actor)
            for name, status in zip(DIMENSIONS[2:5], ("unavailable", "unavailable", "insufficient")):
                self.assertEqual((shown[name]["status"], shown[name]["reason_code"], shown[name]["source_ref"]),
                                 (status, "EX-NOT-ELIGIBLE", run.id))
            return
        exact, shown = expected(snapshot, member), self.dimensions(actor)
        improvement, threshold, evidence = (shown[name] for name in DIMENSIONS[2:5])
        self.assertEqual({item["source_ref"] for item in (improvement, threshold, evidence)}, {run.id})
        self.assertEqual(improvement["status"], "available" if exact["K"] else "unavailable")
        if exact["K"]:
            value = improvement["value"]
            self.assertEqual(Fraction(value["exact"]), exact["improvement_pp"])
            self.assertEqual(value["exact"], str(exact["improvement_pp"]))
            from qisha.modules.m06.projection import _display
            self.assertEqual(value["display"], _display(exact["improvement_pp"]))
        else:
            self.assertIn(improvement["reason_code"], exact["exclusions"])
        self.assertEqual(threshold["status"], (
            "attained" if exact["A"] else "not_attained") if exact["V"] else "unavailable")
        if not exact["V"]:
            self.assertIn(threshold["reason_code"], {*exact["exclusions"], exact["status"]})
        self.assertEqual(evidence["status"] == "sufficient", exact["V"] == 1)
        if exact["K"] and not exact["V"]:
            self.assertEqual(evidence["status"], "partial")

    def test_a_stale_result_is_unavailable_until_a_new_run_replaces_it(self):
        def check(admin):
            actor = self.trainee(admin, self.members(0)[0])
            self.assertEqual(self.dimensions(actor)["learning_improvement"]["status"], "available")
            stale = self.requests[0]["run_id"]
            self.mark_stale(stale)
            shown = self.dimensions(actor)
            for name, status in (("learning_improvement", "unavailable"),
                                 ("threshold_attainment", "unavailable"),
                                 ("evidence_sufficiency", "insufficient")):
                self.assertEqual(shown[name], {"status": status, "reason_code": "stale",
                                               "source_ref": str(stale), "needs_re_review": True})
            for name in (*DIMENSIONS[:2], *DIMENSIONS[5:]):
                self.assertIs(shown[name]["needs_re_review"], False)
            run, _ = self.replace_run(0, target=95)
            shown = self.dimensions(actor)
            self.assertEqual(shown["threshold_attainment"], {
                "status": "not_attained", "source_ref": run.id, "needs_re_review": True})
            # Only the dimension whose exact result changed is flagged.
            self.assertIs(shown["learning_improvement"]["needs_re_review"], False)
            self.assertIs(shown["evidence_sufficiency"]["needs_re_review"], False)
            # An equal later recomputation does not clear a change nobody has reviewed.
            self.mark_stale(run.id)
            again, _ = self.replace_run(0, target=96)
            self.assertEqual(self.dimensions(actor)["threshold_attainment"], {
                "status": "not_attained", "source_ref": again.id, "needs_re_review": True})
        self.with_runs(check)

    def test_a_possible_correction_in_another_batch_withholds_the_result(self):
        def check(admin):
            member = self.members(0)[0]
            actor = self.trainee(admin, member)
            before = self.dimensions(actor)
            self.assertEqual(before["learning_improvement"]["status"], "available")

            def own(rows, occasion=None):
                return [row for row in rows if row["member"] == str(member)
                        and occasion in (None, row["occasion"])]

            def rescore(snapshot):
                own(snapshot["observations"], "post")[0]["score"] = "10"

            def drop_attempt(snapshot):
                snapshot["observations"].remove(own(snapshot["observations"], "post")[0])

            def drop_row(snapshot):
                for row in own(snapshot["observations"]):
                    snapshot["observations"].remove(row)

            def renumber(snapshot):
                own(snapshot["observations"], "post")[0].update(score="10", attempt_seq=2)

            skill = self.copy_definition("skills", code="L2-OTHER-SKILL")
            instrument = self.copy_definition("instruments", code="L2-OTHER-TOOL")
            for name, edit, options in (
                    ("the same attempt has another score", rescore, {"same_assessment": True}),
                    ("an attempt is dropped", drop_attempt, {"same_assessment": True}),
                    ("the trainee's row is dropped", drop_row, {"same_assessment": True}),
                    ("the attempt number changed", renumber, {"same_assessment": True}),
                    ("the occurrence id is new", rescore, {}),
                    ("the later import is not calculated yet", None, {"same_assessment": True}),
                    ("the skill has a new version", None, {
                        "skill": self.copy_definition("skills", def_version="L2-NEXT"), "instrument": instrument}),
                    ("the same occurrence names another skill", None, {
                        "same_assessment": True, "skill": skill, "instrument": instrument}),
                    ("the same occurrence is imported as raw units", None, {
                        "same_assessment": True, "raw": True, "instrument": instrument}),
                    ("the same instrument names another skill and occurrence", None, {"skill": skill}),
                    ("the same instrument is imported as raw units of another occurrence", None, {"raw": True}),
                    ("a new version of the instrument names another skill and occurrence", None, {
                        "skill": skill, "instrument": self.copy_definition("instruments", def_version="L2-NEXT")})):
                with self.subTest(name):
                    batch = self.copy_batch(0, **options)
                    try:
                        if edit:
                            self.save_snapshot(0, edit, batch=batch)
                        self.assert_withheld(actor)
                        # A recomputation of the first batch does not settle which batch is right.
                        self.replace_run(0)
                        self.assert_withheld(actor)
                    finally:
                        self.remove_batch(batch)
                    shown = self.dimensions(actor)
                    for dimension in DIMENSIONS[2:5]:
                        self.assertEqual({**shown[dimension], "source_ref": None},
                                         {**before[dimension], "source_ref": None})
        self.with_runs(check)

    def record_commit(self, batch, sequence, occasions, *, attributed=True, trainee):
        """The record that the worker's commit writes, for a batch that a test copied."""
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            for table in ("batch_commit_member", "batch_commit"):
                db.execute(f'DELETE FROM "import".{table} WHERE batch_id=%s', (batch,))
            db.execute('INSERT INTO "import".batch_commit VALUES (%s,%s,%s,%s,%s)',
                       (self.tenant, batch, self.program, sequence, attributed))
            db.execute('INSERT INTO "import".batch_commit_member VALUES (%s,%s,%s,%s)',
                       (self.tenant, batch, str(trainee), occasions))

    def test_the_commit_records_order_and_occasions(self):
        def check(admin):
            rows = self.query("""SELECT c.batch_id,c.attributed,m.trainee_id,m.occasions
                FROM "import".batch_commit c JOIN "import".batch_commit_member m USING (tenant_id,batch_id)
                JOIN measure.calculation_run r ON (r.tenant_id,r.batch_id)=(c.tenant_id,c.batch_id)
                WHERE r.id=%s""", self.requests[0]["run_id"])
            self.assertEqual({(row[1], row[2], tuple(row[3])) for row in rows}, set(zip(
                (True,) * 3, map(str, self.members(0)), (("post",), ("pre",), ("post", "pre")))))
            order = [self.query('SELECT c.commit_seq FROM "import".batch_commit c JOIN measure.calculation_run r '
                                "ON (r.tenant_id,r.batch_id)=(c.tenant_id,c.batch_id) WHERE r.id=%s",
                                request["run_id"])[0][0] for request in self.requests[:2]]
            self.assertLess(*order)
        self.with_runs(check, evidence={0: [(None, "85"), ("70", None), ("30", "80")]})

    def test_only_a_recorded_pre_then_post_split_releases_the_later_batch(self):
        def check(admin):
            trainee = self.members(0)[0]
            actor = self.trainee(admin, trainee)
            alone = self.dimensions(actor)
            self.assertEqual((alone["learning_improvement"]["reason_code"], alone["threshold_attainment"]["status"]),
                             ("EX-MISSING-PRE", "attained"))
            shown, = self.query('SELECT c.commit_seq FROM "import".batch_commit c JOIN measure.calculation_run r '
                                "ON (r.tenant_id,r.batch_id)=(c.tenant_id,c.batch_id) WHERE r.id=%s",
                                self.requests[0]["run_id"])[0]
            before, after = shown - 1000, shown + 1000
            batch = self.copy_batch(0, same_assessment=True)
            # A batch without a commit record proves nothing.
            self.assert_withheld(actor)
            self.record_commit(batch, before, ["pre"], trainee=trainee)
            self.assertEqual(self.dimensions(actor), alone)
            for name, sequence, occasions, options in (
                    ("post again", before, ["post"], {}), ("both", before, ["post", "pre"], {}),
                    ("pre after post", after, ["pre"], {}), ("post later", after, ["post"], {}),
                    ("unattributed row", before, ["pre"], {"attributed": False}),
                    ("no row of the trainee", before, ["pre"], {"trainee": self.members(0)[1]})):
                with self.subTest(name):
                    self.record_commit(batch, sequence, occasions, **{"trainee": trainee, **options})
                    self.assert_withheld(actor)
            # Another occurrence, or another definition version, is not the same assessment.
            self.record_commit(batch, before, ["pre"], trainee=trainee)
            for path, value in (("{validation,occurrences,pre}", str(uuid4())), ("{versions,extra}", "x"),
                                ("{scope,group_id}", str(uuid4()))):
                with self.subTest(path), self.fixture.connect() as db:
                    db.execute("SET LOCAL session_replication_role=replica")
                    original, = db.execute('SELECT destination FROM "import".import_batch WHERE id=%s',
                                           (batch,)).fetchone()
                    db.execute('UPDATE "import".import_batch SET destination=jsonb_set(destination,%s,'
                               "to_jsonb(%s::text)) WHERE id=%s", (path, value, batch))
                    db.commit()
                    self.assert_withheld(actor)
                    db.execute("SET LOCAL session_replication_role=replica")
                    db.execute('UPDATE "import".import_batch SET destination=%s::jsonb WHERE id=%s',
                               (json.dumps(original), batch))
            self.assertEqual(self.dimensions(actor), alone)
            # One unexplained batch beside the recorded split withholds everything again.
            self.copy_batch(0, same_assessment=True)
            self.assert_withheld(actor)
        self.with_runs(check, evidence={0: [(None, "85")] * 6})

    def test_the_read_is_bounded_when_many_batches_bear_on_one_trainee(self):
        from time import perf_counter

        def check(admin):
            trainee = self.members(0)[0]
            actor = self.trainee(admin, trainee)
            alone = self.dimensions(actor)

            def fastest():
                spent = []
                for _ in range(3):
                    start = perf_counter()
                    record = self.dimensions(actor)
                    spent.append(perf_counter() - start)
                return record, min(spent)
            _, one = fastest()
            for number in range(199):
                self.record_commit(self.copy_batch(0, same_assessment=True), -number - 1, ["pre"], trainee=trainee)
            record, full = fastest()
            print(f"passport read: 1 batch {one * 1000:.1f} ms, 200 batches {full * 1000:.1f} ms")
            self.assertEqual(record, alone)
            self.assertLess(full, 2)
            self.record_commit(self.copy_batch(0, same_assessment=True), -500, ["pre"], trainee=trainee)
            shown = self.dimensions(actor)
            for name in DIMENSIONS[2:5]:
                item = shown[name]
                self.assertEqual((item["reason_code"], item["needs_re_review"], "value" in item, "source_ref" in item),
                                 ("COMPARISON_LIMIT", False, False, False), name)
        self.with_runs(check, evidence={0: [(None, "85")] * 6})

    def test_another_skill_or_another_trainees_batch_withholds_nothing(self):
        def check(admin):
            actor, other = (self.trainee(admin, self.members(group)[0]) for group in (0, 1))
            before = self.dimensions(actor)
            self.save_snapshot(1, lambda snapshot: None, batch=self.copy_batch(1))
            self.assertEqual(self.dimensions(actor), before)
            self.assert_withheld(other)

            # Another skill counts as unrelated when its instrument and occurrences differ too.
            skill = self.copy_definition("skills", code="L2-OTHER-SKILL")
            instrument = self.copy_definition("instruments", code="L2-OTHER-TOOL")
            batch = self.copy_batch(0, skill=skill, instrument=instrument)
            self.copy_batch(0, raw=True, instrument=self.copy_definition("instruments", code="L2-RAW-TOOL"))
            self.assertEqual(self.dimensions(actor), before)

            def another(snapshot):
                snapshot["versions"]["definitions"]["skills"]["id"] = skill
            self.save_snapshot(0, another, batch=batch)
            skills = self.read(actor)["skills"]
            self.assertEqual(len(skills), 2)
            for item in skills:
                shown = {row["dimension"]: row for row in item["dimensions"]}
                self.assertEqual(shown["learning_improvement"]["value"], before["learning_improvement"]["value"])
                self.assertFalse(any(row["needs_re_review"] for row in shown.values()))
        self.with_runs(check)

    def test_a_recomputation_that_loses_evidence_stays_flagged(self):
        def check(admin):
            member = self.members(0)[0]
            actor = self.trainee(admin, member)
            changed, _ = self.replace_run(0, observations=[self.seen(member, "post", "80", 5)])
            self.assertEqual(self.dimensions(actor)["learning_improvement"], {
                "status": "unavailable", "reason_code": "EX-MISSING-PRE",
                "source_ref": changed.id, "needs_re_review": True})
            empty, _ = self.replace_run(0, observations=[])
            for name in DIMENSIONS[2:5]:
                item = self.dimensions(actor)[name]
                self.assertEqual((item["source_ref"], item["needs_re_review"]), (empty.id, True))
        self.with_runs(check)

    def test_a_classmates_malformed_data_cannot_fail_the_read(self):
        def check(admin):
            member, peer = self.members(0)
            actor = self.trainee(admin, member)
            before = self.dimensions(actor)

            def damage(snapshot):
                for row in snapshot["observations"]:
                    if row["member"] == str(peer):
                        row.update(assessed_at=["datetime", "not-a-time"], attempt_seq="x", score={"x": 1})
            run = self.save_snapshot(0, damage)
            shown = self.dimensions(actor)
            for name in DIMENSIONS[2:5]:
                self.assertEqual(shown[name], {**before[name], "source_ref": run})
            # The damaged person's own record fails closed instead of raising.
            own = self.dimensions(self.trainee(admin, peer))
            self.assertEqual({own[name]["reason_code"] for name in DIMENSIONS[2:5]}, {"CALCULATION_FAILED"})
        self.with_runs(check)

    def test_a_weighted_item_run_releases_no_value(self):
        def check(admin):
            member = self.members(0)[0]
            actor = self.trainee(admin, member)

            def weighted(snapshot):
                snapshot["engine_version"] = "S1-BL-026/4"
                rows = [self.seen(member, "post", None, 5)]
                for row in rows:
                    del row["score"], row["separator"]
                    row.update(item="item-1", ratio=1)
                snapshot["observations"] = rows
            run = self.save_snapshot(0, weighted)
            for name in DIMENSIONS[2:5]:
                item = self.dimensions(actor)[name]
                self.assertEqual((item["reason_code"], item["source_ref"]), ("CALCULATION_FAILED", run))
        self.with_runs(check)

    def test_a_run_or_batch_committed_during_the_read_is_not_hidden(self):
        from concurrent.futures import ThreadPoolExecutor

        def check(admin):
            member = self.members(0)[0]
            actor = self.trainee(admin, member)

            def during_read(commit):
                with self.fixture.connect() as writer, ThreadPoolExecutor(max_workers=1) as pool:
                    # Hold the reader at the run lock, after it has listed the batches it may read.
                    writer.execute("SELECT 1 FROM measure.calculation_run WHERE id=%s FOR UPDATE",
                                   (self.requests[0]["run_id"],))
                    reading = pool.submit(self.read, actor)
                    try:
                        self.fixture.await_any_fence_writer(writer.info.backend_pid, "qisha_app")
                        result = commit()
                    finally:
                        writer.rollback()
                    skill, = reading.result(timeout=8)["skills"]
                return result, {item["dimension"]: item for item in skill["dimensions"]}["learning_improvement"]
            (newer, _), shown = during_read(lambda: self.replace_run(0, observations=[
                self.seen(member, "pre", "50", 3), self.seen(member, "post", "60", 5)]))
            self.assertEqual(shown["source_ref"], newer.id)
            _, shown = during_read(lambda: self.copy_batch(0))
            self.assertEqual((shown["status"], shown["reason_code"]), ("unavailable", "stale"))
        self.with_runs(check)

    def test_weighted_unknown_and_altered_runs_release_no_value(self):
        def check(admin):
            actor = self.trainee(admin, self.members(0)[0])

            def save(alter, digest):
                run = str(uuid4())
                self.change("""INSERT INTO measure.calculation_run
                    SELECT tenant_id,program_id,cohort_id,group_id,roster_version_id,%s,batch_id,
                      coalesce(%s,encode(sha256(convert_to(replace(snapshot_payload,%s,%s),'UTF8')),'hex')),
                      replace(snapshot_payload,%s,%s),result_payload,clock_timestamp()
                    FROM measure.calculation_run WHERE id=%s""",
                            run, digest, *alter, *alter, self.requests[0]["run_id"])
                return run
            engine = REPOSITORY_ENGINES[-1]
            for name, arguments in (
                    ("weighted", ((engine, "S1-BL-026/4"), None)),
                    ("unknown engine", ((engine, "S1-BL-026/9"), None)),
                    ("altered", (('"70"', '"10"'), "0" * 64))):
                with self.subTest(name):
                    run = save(*arguments)
                    shown = self.dimensions(actor)
                    source = {"source_ref": run, "needs_re_review": False, "reason_code": "CALCULATION_FAILED"}
                    for dimension, status in zip(DIMENSIONS[2:5], ("unavailable", "unavailable", "insufficient")):
                        self.assertEqual(shown[dimension], {**source, "status": status})
        self.with_runs(check)

    def test_raw_unit_runs_name_no_skill_and_are_not_attributed(self):
        def check(admin):
            self.assertEqual(self.read(self.trainee(admin, self.members(0)[0]))["skills"], [])
        self.with_runs(check, raw_only=True)

    def test_a_read_waits_for_a_concurrent_stale_marker(self):
        from concurrent.futures import ThreadPoolExecutor

        def check(admin):
            actor = self.trainee(admin, self.members(0)[0])
            with self.fixture.connect() as writer, ThreadPoolExecutor(max_workers=1) as pool:
                writer.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                               "VALUES(%s,%s,'stale')", (self.tenant, self.requests[0]["run_id"]))
                reading = pool.submit(self.dimensions, actor)
                try:
                    self.fixture.await_any_fence_writer(writer.info.backend_pid, "qisha_app")
                finally:
                    writer.commit()
                self.assertEqual(reading.result(timeout=8)["learning_improvement"]["reason_code"], "stale")
        self.with_runs(check)


if __name__ == "__main__":
    unittest.main()
