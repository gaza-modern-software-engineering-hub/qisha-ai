"""The decision loop as mounted by create_app, on canonical runs and the application login (migration 057).

Each record comes from the operation that owns it. Rules and staff identities are deployment
data without a route, so the tests insert them. Only become_delegate and reviewer_duty replace
stored authority: the profile has one TrainingManager and one reviewer.
"""

from datetime import UTC, datetime, timedelta
import hashlib
import io
import json
import os
from types import SimpleNamespace
from unicodedata import category
import unittest
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.types.json import Jsonb

from qisha.modules.m11.export_csv import render_csv
from qisha.modules.m15.catalogue import message_catalogue
import test_s1_bl_027_aggregate_command_postgres as producer
from test_s1_bl_027_release_ledger_postgres import MIXED
import test_s1_bl_027_report_snapshot_postgres as snapshots
import test_s2_bl_006_postgres as baseline
import test_s2_bl_010_staff_identity_postgres as identity

LOW = baseline.CONTENT | {"coverage_threshold": "30"}
UNKNOWN = str(uuid4())
# The approved codes with the decisions or loop events that each may explain.
REVIEW_CODES = {
    "REV-EVIDENCE-SUPPORTS": {"accept"}, "REV-SCOPE-NARROWED": {"modify"}, "REV-WORDING-CLARIFIED": {"modify"},
    "REV-EVIDENCE-INSUFFICIENT": {"reject"}, "REV-FEEDBACK-CONTRADICTS": {"reject", "modify"},
    "REV-NOT-APPLICABLE": {"reject"}, "REV-ALREADY-ADDRESSED": {"reject"}}
LOOP_CODES = {
    "LOOP-FOLLOWUP-RECORDED": {"close"}, "LOOP-DRAFT-REJECTED": {"close"}, "LOOP-NO-ACTION-NEEDED": {"close"},
    "LOOP-DECISION-RECONSIDERED": {"reopen"}, "LOOP-ESCALATED-REVIEW": {"reopen"}}
CATALOGUE = {"API-C-06": REVIEW_CODES, "API-C-10": LOOP_CODES}
USUAL = {"accept": "REV-EVIDENCE-SUPPORTS", "modify": "REV-SCOPE-NARROWED", "reject": "REV-EVIDENCE-INSUFFICIENT",
         "close": "LOOP-FOLLOWUP-RECORDED", "reopen": "LOOP-DECISION-RECONSIDERED"}
CLOSING = [code for code, events in LOOP_CODES.items() if "close" in events]
NOTE = "The group already repeats this practice every week."
NO_ACTION = {"code": "LOOP-NO-ACTION-NEEDED", "note": NOTE}
CATALOGUE_REF = "m15.decision_loop_reason:1.0.0"


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1" and os.getenv("QISHA_BL025_POSTGRES") == "1",
                     "requires the guarded follow-up profile")
class DecisionLoopHttpTests(unittest.TestCase):
    def with_app(self, check, *, release=True):
        measured = datetime.now(UTC) + timedelta(days=3)
        self.window = {"start": (measured - timedelta(days=1)).date().isoformat(),
                       "end": (measured + timedelta(days=1)).date().isoformat()}

        def run(client, me, application, requests):
            from qisha.composition import (
                create_app, create_postgres_decisions_app, create_postgres_followups_app,
                create_postgres_generation_jobs_app, create_postgres_reports_app,
            )
            from qisha.modules.m11.ports import create_result_release_service

            self.client, self.me, self.application = client, me, application
            bindings = {"open_application": application, "session_policy": client.session_policy}
            app = create_app(
                sessions=SimpleNamespace(policy=client.session_policy),
                followups_app=create_postgres_followups_app(**bindings),
                decisions_app=create_postgres_decisions_app(**bindings),
                reports_app=create_postgres_reports_app(**bindings),
                jobs_app=create_postgres_generation_jobs_app(**bindings),
                allowed_origins=client.session_policy.allowed_origins)
            origin = next(iter(client.session_policy.allowed_origins))

            def call(method, path, body=None, *, session=me, csrf=True, raw=None, query="", **headers):
                data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
                environ = {"REQUEST_METHOD": method, "PATH_INFO": "/api/v1" + path, "HTTP_ORIGIN": origin,
                           "QUERY_STRING": query, "HTTP_SEC_FETCH_SITE": "same-origin",
                           "wsgi.input": io.BytesIO(data), "CONTENT_TYPE": "application/json",
                           "CONTENT_LENGTH": str(len(data)),
                           **{"HTTP_" + name.upper(): value for name, value in headers.items()}}
                if session is not None:
                    environ["HTTP_COOKIE"] = "__Host-qisha_session=" + session.identifier
                    if csrf:
                        environ["HTTP_X_CSRF_TOKEN"] = session.csrf_token
                captured = {}
                answer = b"".join(app(environ, lambda status, sent: captured.update(
                    status=int(status[:3]), headers={name.lower(): value for name, value in sent})))
                return captured["status"], captured["headers"], json.loads(answer)

            self.call = call
            self.baseline, self.later = requests
            self.release = lambda: create_result_release_service(open_application=application).metrics(
                me.identifier, self.baseline["run_id"])
            self.manager = client.sign_in("manager")
            self.reviewer = client.step_up(client.sign_in("reviewer"))
            self.seed_identities()
            self.rule = self.seed_rule("R1", LOW)
            if release:
                self.assertEqual(self.release()["state"], "available")
            check()

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run, evidence={0: MIXED, 1: MIXED}, later_run=measured)

    def admin(self, statement, *values):
        with self.client.fixture.connect() as db:
            return db.execute(statement, values or None)

    def query(self, statement, *values):
        """Read as the owner of this tenant: other tests leave their own tenants behind."""
        with self.client.fixture.connect() as db:
            self.bind(db)
            return db.execute(statement, values or None).fetchall()

    def seed_identities(self):
        """Register one person for each account, through the governed two-person command."""
        self.registry = identity.StaffIdentityPostgresTests()
        owner = baseline.Bl006PostgresTests()
        owner.tenant, owner.owner_proofs = UUID(self.client.tenant_id), {}
        owner.add_proof(owner.tenant, "postgres")
        self.bind = owner.bind
        self.registry.seed_registry(owner)
        self.drafter, self.approver = uuid4(), uuid4()
        self.persons = {}
        with self.client.fixture.connect() as db:
            self.bind(db)
            for account in (self.drafter, self.approver):
                db.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.client.tenant_id, account))
            for name in ("me", "manager", "trainer", "reviewer"):
                self.persons[name] = uuid4()
                self.registry.change(db, UUID(self.client.identities[name].user_id), self.persons[name])
            self.registry.change(db, self.drafter, uuid4())

    def seed_rule(self, code, content):
        content = content | {"rule_code": code}
        rule = str(uuid4())
        digest = hashlib.sha256(json.dumps({"content": content, "version": 1}, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":")).encode()).hexdigest()
        self.admin("""
            INSERT INTO decision.recommendation_rule_version (tenant_id, id, rule_code, version, content, drafter_id)
            VALUES (%s, %s, %s, 1, %s, %s)""", self.client.tenant_id, rule, code, Jsonb(content), self.drafter)
        self.admin("UPDATE decision.recommendation_rule_version SET state = 'approved', approver_id = %s, "
                   "content_sha256 = %s WHERE id = %s", self.approver, digest, rule)
        return rule

    def user(self, name):
        return self.client.identities[name].user_id

    def generate(self, rules=None, *, key=None, run=None, **options):
        return self.call("POST", "/recommendation-generations", {
            "run_id": run or self.baseline["run_id"], "rule_version_ids": rules or [self.rule]},
            idempotency_key=key or str(uuid4()), **options)

    def draft(self):
        self.assertEqual(self.generate()[0], 202)
        (identifier, digest), = self.query("SELECT id, draft_sha256 FROM decision.recommendation WHERE state = 'draft'")
        self.digest, self.path = digest, "/recommendations/" + str(UUID(identifier))

    def assign(self, tag='"1:1:0"', reviewer=None, **options):
        return self.call("POST", self.path + "/reviewer-assignment",
                         {"reviewer_user_id": reviewer or self.user("reviewer")}, if_match=tag,
                         **{"session": self.manager, "idempotency_key": str(uuid4()), **options})

    def escalate(self, tag='"1:1:0"', kind="no_eligible_reviewer", **options):
        return self.call("POST", self.path + "/escalations", {"kind": kind, "reason": {"code": kind}}, if_match=tag,
                         **{"session": self.manager, "idempotency_key": str(uuid4()), **options})

    def review(self, tag='"1"', changes=(), **options):
        body = {"decision": "accept", "draft_sha256": self.digest, **dict(changes)}
        body.setdefault("reason", {"code": USUAL[body["decision"]]})
        return self.call("POST", self.path + "/reviews", body, if_match=tag,
                         **{"session": self.reviewer, **options})

    def event(self, event, tag, reason=None, **options):
        return self.call("POST", self.path + "/loop-events",
                         {"event": event, "reason": reason or {"code": USUAL[event]}},
                         if_match=tag, **{"session": self.reviewer, **options})

    def link(self):
        self.assertEqual(self.call("POST", self.path + "/feedback-evidence", {"mode": "no_feedback_evidence"},
                                   if_match='"1"')[0], 200)

    def decide(self, cycle, decision="accept", version=2, **reason):
        """Assign and decide one review cycle, and return the tag that C-10 takes with the review."""
        self.assertEqual(self.assign(f'"{version}:{cycle}:0"')[0], 200)
        changes = {"decision": decision, "reason": {"code": USUAL[decision], **reason}}
        if decision == "modify":
            changes["modified_text"] = {"en": LOW["template_en"], "ar": LOW["template_ar"]}
        status, headers, review = self.review(f'"{version}"', changes)
        self.assertEqual((status, review["decision"]), (201, decision), review)
        return headers["etag"], review

    def advance(self, event, tag, reason=None):
        status, headers, body = self.event(event, tag, reason)
        self.assertEqual((status, body["event"]), (201, event), body)
        return headers["etag"]

    def follow_up(self, action):
        status, _, body = self.call("POST", f"/corrective-actions/{action['id']}/follow-ups", {
            "indicator": action["indicator"], "window": self.window,
            "baseline_run_id": self.baseline["run_id"]}, idempotency_key=str(uuid4()))
        self.assertEqual(status, 201, body)
        return body

    def outcome(self, follow_up, body=None, *, measured=True):
        """Record an outcome. The later run was measured in three days, so it is dated after that unless told otherwise."""
        status, _, answer = self.call("POST", f"/follow-ups/{follow_up['id']}/outcome",
                                      body or {"outcome_run_id": self.later["run_id"]}, if_match='"1"')
        self.assertEqual((status, answer["version"]), (200, 2), answer)
        if body is None and measured:
            with self.client.fixture.connect() as db, db.transaction():
                db.execute("SET LOCAL session_replication_role = replica")
                db.execute("UPDATE decision.follow_up_outcome SET recorded_at = recorded_at + interval '4 days' "
                           "WHERE follow_up_id = %s", (follow_up["id"],))

    def reviewer_duty(self, *, held):
        """End or restore the only reviewer duty, without the session epoch that a revocation advances."""
        with self.client.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role = replica")
            db.execute("UPDATE core.staff_assignment SET "
                       "revoked_at = CASE WHEN %s THEN NULL ELSE clock_timestamp() END, revocation_reason = CASE WHEN %s THEN NULL ELSE 'synthetic_scope_revoked' END "
                       "WHERE duty = 'reviewer' AND tenant_id = %s", (held, held, self.client.tenant_id))

    def action_body(self, **changes):
        with self.client.fixture.connect() as db:
            definitions, = db.execute("""
            SELECT b.destination->'versions' FROM "import".import_batch b JOIN measure.calculation_run r
            ON (r.tenant_id, r.batch_id) = (b.tenant_id, b.id) WHERE r.id = %s""", (self.baseline["run_id"],)).fetchone()
        return {"owner_user_id": self.user("trainer"), "due_date": "2040-01-01", "follow_up_window": self.window,
                "indicator": {"metric_code": "mean_post_pct", **{
                    name + "_version_id": definitions[kind]["id"] for name, kind in (
                        ("instrument", "instruments"), ("skill", "skills"), ("target", "targets"))}}, **changes}

    def act(self, review, body=None, **options):
        return self.call("POST", f"/reviews/{review}/corrective-actions", body or self.action_body(),
                         **{"session": self.manager, "idempotency_key": str(uuid4()), **options})

    def problem(self, expected, answer):
        status, headers, body = answer
        self.assertEqual((status, body.get("code")), expected, body)
        self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
        self.assertNotIn("etag", headers)

    def count(self, source):
        return self.query("SELECT count(*) FROM " + source)[0][0]

    def test_the_whole_loop_runs_on_persisted_authority(self):
        def check():
            key = str(uuid4())
            status, headers, job = self.generate(key=key)
            self.assertEqual((status, job["state"], job["resource_type"], job["resource_id"]),
                             (202, "succeeded", "calculation_run", self.baseline["run_id"]), job)
            self.assertNotIn("idempotent-replayed", headers)
            status, headers, replay = self.generate(key=key)
            self.assertEqual((status, headers["idempotent-replayed"], replay), (202, "true", job))
            path = "/jobs/" + job["job_id"]
            self.assertEqual(self.call("GET", path)[::2], (200, job | {"type": "rec.generate"}))
            for answer in (self.call("GET", path, session=self.manager), self.call("GET", "/jobs/" + UNKNOWN),
                           self.call("GET", "/jobs/x")):
                self.problem((404, "not_found"), answer)
            self.problem((401, "unauthenticated"), self.call("GET", path, session=None))
            self.problem((409, "idempotency_key_reused"), self.generate([self.seed_rule("R2", LOW)], key=key))
            self.draft()
            # Generation assigns nobody: the platform holds no authority to choose a reviewer.
            self.assertEqual(self.count("decision.review_assignment"), 0)
            self.assertEqual(self.query("""
                SELECT g.requested_by::text, e.actor_role, r.evidence->>'observed', r.evidence->>'coverage_pct'
                FROM decision.recommendation_generation g
                JOIN decision.recommendation r ON (r.tenant_id, r.id) = (g.tenant_id, g.recommendation_id)
                JOIN audit.audit_event e ON (e.tenant_id, e.id) = (g.tenant_id, g.audit_event_id)"""),
                             [(self.user("me"), "MEOfficer", "-10", "100/3")])

            status, headers, linked = self.call(
                "POST", self.path + "/feedback-evidence", {"mode": "no_feedback_evidence"}, if_match='"1"')
            self.assertEqual((status, headers["etag"], linked["version"]), (200, '"2"', 2), linked)
            key = str(uuid4())
            status, headers, assigned = self.assign('"2:1:0"', idempotency_key=key)
            self.assertEqual((status, headers["etag"], assigned["state"]), (200, '"2:1:1"', "pending_review"), assigned)
            self.assertEqual(self.assign('"2:1:0"', idempotency_key=key)[1]["idempotent-replayed"], "true")
            self.problem((412, "precondition_failed"), self.assign('"2:1:0"'))
            status, headers, review = self.review('"2"')
            self.assertEqual((status, headers["etag"], review["decision"], review["coi_result"],
                              review["reviewer_role"]), (201, '"2:1:0"', "accept", "clear", "ExpertApprover"), review)
            self.problem((409, "state_conflict"), self.review('"2"'))

            key = str(uuid4())
            status, headers, action = self.act(review["id"], idempotency_key=key)
            self.assertEqual((status, action["state"], action["overdue"], action["review_id"]),
                             (201, "open", False, review["id"]), action)
            self.assertEqual(self.act(review["id"], idempotency_key=key)[1]["idempotent-replayed"], "true")
            status, headers, detail = self.call("GET", "/corrective-actions/" + action["id"], session=self.manager)
            self.assertEqual((status, headers["etag"], detail), (200, '"1"', action))
            status, _, page = self.call("GET", "/corrective-actions", session=self.manager)
            self.assertEqual((status, page), (200, {
                "data": [action], "page": {"next_cursor": None, "has_more": False}, "meta": {}}))

            self.outcome(self.follow_up(action))

            # Closing the loop is a review authority (R17): the manager who maintains its actions has none.
            self.problem((404, "not_found"), self.event(
                "close", '"2:1:0"', session=self.client.step_up(self.client.sign_in("manager"))))
            status, headers, closed = self.event("close", '"2:1:0"')
            self.assertEqual((status, headers["etag"], closed["event"], closed["decided_by_role"]),
                             (201, '"2:1:1"', "close", "ExpertApprover"), closed)
            self.problem((409, "state_conflict"), self.act(review["id"]))
            self.problem((409, "state_conflict"), self.event("close", '"2:1:1"'))
            status, headers, _ = self.event("reopen", '"2:1:1"')
            self.assertEqual((status, headers["etag"]), (201, '"2:2:2"'))
            self.assertEqual(self.assign('"2:2:0"')[0], 200)
            status, headers, _ = self.review('"2"', {"decision": "reject"})
            self.assertEqual((status, headers["etag"]), (201, '"2:2:2"'))
            status, headers, _ = self.event("close", headers["etag"], {"code": "LOOP-DRAFT-REJECTED"})
            self.assertEqual((status, headers["etag"]), (201, '"2:2:3"'))
            self.assertEqual([kind for kind, in self.query("""
                SELECT event_type FROM audit.audit_event WHERE outcome = 'succeeded'
                  AND resource_type IN ('R16', 'R17', 'R18') AND event_type <> 'access.decision'
                ORDER BY occurred_at""")],
                             ["rec.generated", "rec.evidence_linked", "review.assigned", "review.decided",
                              "action.created", "loop.closed", "loop.reopened", "review.assigned", "review.decided",
                              "loop.closed"])
        self.with_app(check)

    def test_generation_abstains_by_rule_and_tells_nothing_about_the_result(self):
        def check():
            answers = {}
            for code, changes, reason in (
                    ("A1", {}, None), ("A2", {"coverage_threshold": "50"}, "insufficient_coverage"),
                    ("A3", {"operator": "gt"}, "no_match"), ("A4", {"output_type": "abstain"}, "rule_abstain"),
                    ("A5", {"metric": "improvement_raw"}, "evidence_unavailable"),
                    ("A6", {"output_type": "evidence_request"}, "evidence_requested"),
                    ("A7", {"exceptions": ["exclude_cohort:" + self.baseline["cohort_id"]]}, "exception_applies")):
                rule = self.seed_rule(code, LOW | changes)
                status, _, body = self.generate([rule])
                answers[code] = status, {name: value for name, value in body.items() if name != "job_id"}
                self.assertEqual(self.query("SELECT reason_code FROM decision.recommendation WHERE rule_id = %s", rule),
                                 [(reason,)], code)
            self.assertEqual(len({json.dumps(answer) for answer in answers.values()}), 1, answers)
            before = self.count("decision.recommendation")
            self.assertEqual(self.generate()[0], 202)
            self.assertEqual(self.generate()[0], 202)
            self.assertEqual(self.count("decision.recommendation"), before + 1)
            self.problem((422, "validation_failed"), self.generate([UNKNOWN]))
            self.problem((422, "validation_failed"), self.generate(key="not-a-uuid"))
            self.problem((422, "validation_failed"), self.call(
                "POST", "/recommendation-generations", {}, idempotency_key=str(uuid4())))
            self.problem((404, "not_found"), self.generate(run=UNKNOWN))
            self.admin("INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale')",
                       self.client.tenant_id, self.baseline["run_id"])
            self.problem((409, "state_conflict"), self.generate())
            self.assertEqual(self.count("decision.recommendation"), before + 1)
        self.with_app(check)

    def test_a_draft_stays_unknown_until_its_metric_is_released(self):
        def check():
            self.draft()
            link = lambda: self.call(
                "POST", self.path + "/feedback-evidence", {"mode": "no_feedback_evidence"}, if_match='"1"')
            for answer in (link(), self.assign(), self.escalate(), self.review(), self.event("close", '"1:1:0"'),
                           self.read()):
                self.problem((404, "not_found"), answer)
            self.assertEqual(self.listed(), [])
            self.assertEqual(self.release()["state"], "available")
            self.assertEqual(link()[0], 200)
            self.assertEqual((self.read()[0], len(self.listed())), (200, 1))
            # A raised threshold ends the replay of that release, and the draft with it.
            snapshots.ReportPostgresTests._raise_k(SimpleNamespace(_admin=self.admin), self.baseline["run_id"])
            for answer in (self.read(), self.assign('"2:1:0"')):
                self.problem((404, "not_found"), answer)
            self.assertEqual(self.listed(), [])
        self.with_app(check, release=False)

    def test_every_operation_refuses_other_roles_scopes_and_forged_requests(self):
        def check():
            self.draft()
            unstepped = self.client.sign_in("reviewer")
            operations = {
                "generate": (self.generate, self.manager), "assign": (self.assign, self.me),
                "escalate": (self.escalate, self.me), "act": (lambda **o: self.act(UNKNOWN, **o), self.me)}
            for name, (operation, wrong) in operations.items():
                with self.subTest(name):
                    self.problem((401, "unauthenticated"), operation(session=None))
                    self.problem((403, "csrf_rejected"), operation(csrf=False))
                    self.problem((403, "forbidden"), operation(session=wrong))
            for operation in (self.review, lambda **o: self.event("close", '"1:1:0"', **o)):
                self.problem((403, "reauth_required"), operation(session=unstepped))
                self.problem((404, "not_found"), operation(session=self.me))
            # A reviewer who is not assigned to the draft learns nothing about it.
            self.problem((404, "not_found"), self.review())
            self.problem((422, "validation_failed"), self.call(
                "POST", self.path + "/feedback-evidence",
                {"mode": "theme_aggregate", "taxonomy_version_id": UNKNOWN, "theme_codes": ["x"]}, if_match='"1"'))
            self.problem((422, "validation_failed"), self.escalate(kind="other"))
            self.problem((409, "state_conflict"), self.escalate())
            self.problem((403, "forbidden"), self.assign(reviewer=self.user("trainer")))
            self.problem((403, "forbidden"), self.assign(reviewer=self.user("me")))
            self.problem((428, "precondition_required"), self.assign(idempotency_key=""))
            self.problem((400, "malformed_request"), self.call("POST", self.path + "/reviews", raw=b"{"))
            self.problem((405, "method_not_allowed"), self.call("GET", self.path + "/reviews"))
            self.problem((400, "unknown_parameter"), self.call("GET", "/corrective-actions", query="tenant=1"))
            self.problem((400, "malformed_request"), self.call("GET", "/corrective-actions", query="cursor=x"))
            denied = self.count("audit.audit_event WHERE outcome = 'denied' AND resource_type IN ('R16','R17','R18')")
            self.assertEqual(denied, 23)
            self.assertEqual(self.count("decision.review_coordination_command"), 0)
            self.admin("UPDATE core.staff_assignment SET revoked_at = clock_timestamp(), revocation_reason = "
                       "'synthetic_scope_revoked' WHERE user_id = %s", self.user("manager"))
            self.problem((404, "not_found"), self.assign())
        self.with_app(check)

    def test_review_needs_an_approved_reason_and_an_independent_person(self):
        def check():
            self.draft()
            self.assertEqual(self.assign()[0], 200)
            self.problem((422, "validation_failed"), self.review(changes={"reason": {"code": "other"}}))
            self.problem((412, "precondition_failed"), self.review(changes={"draft_sha256": "0" * 64}))
            self.problem((412, "precondition_failed"), self.review('"9"'))
            # The reviewer proves to be the requester under another account.
            with self.client.fixture.connect() as db:
                self.bind(db)
                prior, = db.execute("""
                    SELECT id FROM int001_private.identity_staff_binding_event WHERE account_id = %s
                    ORDER BY revision DESC LIMIT 1""", (self.user("reviewer"),)).fetchone()
                self.registry.change(db, UUID(self.user("reviewer")), self.persons["me"], "correct", prior)
            self.problem((403, "forbidden"), self.review())
            self.assertEqual(self.count("decision.review"), 0)
            self.assertEqual(self.query("SELECT reason_code FROM audit.audit_event WHERE outcome = 'denied' "
                                        "ORDER BY occurred_at DESC LIMIT 1"), [("separation_of_duties",)])
        self.with_app(check)

    def test_escalation_needs_an_empty_roster_and_an_administrator_reads_a_summary(self):
        def check():
            self.draft()
            self.assertEqual(self.assign()[0], 200)
            review = self.review()[2]
            action = self.act(review["id"])[2]
            proof, csrf = self.registry.proofs[self.registry.proposer]
            administrator = SimpleNamespace(identifier=proof, csrf_token=csrf)
            summary = {name: action[name] for name in ("id", "state", "overdue")}
            self.assertEqual(self.call("GET", "/corrective-actions", session=administrator)[2]["data"], [summary])
            self.assertEqual(self.call("GET", "/corrective-actions/" + action["id"], session=administrator)[::2],
                             (200, summary))
            for query, found in (("owner=me", 0), ("overdue=true", 0), ("overdue=false&limit=1", 1), ("state=done", 0)):
                self.assertEqual(len(self.call("GET", "/corrective-actions", session=self.manager,
                                               query=query)[2]["data"]), found, query)
            self.outcome(self.follow_up(action))
            self.assertEqual(self.event("close", '"1:1:0"')[0], 201)
            self.assertEqual(self.event("reopen", '"1:1:1"')[0], 201)
            self.problem((409, "state_conflict"), self.escalate('"1:2:0"'))
            self.admin("UPDATE core.staff_assignment SET revoked_at = clock_timestamp(), revocation_reason = "
                       "'synthetic_scope_revoked' WHERE duty = 'reviewer' AND tenant_id = %s", self.client.tenant_id)
            status, headers, escalation = self.escalate('"1:2:0"')
            self.assertEqual((status, headers["etag"], escalation["state"], escalation["kind"]),
                             (201, '"1:2:1"', "pending_reviewer", "no_eligible_reviewer"), escalation)
        self.with_app(check)

    def read(self, path=None, **options):
        return self.call("GET", path or self.path, **{"session": self.manager, **options})

    def listed(self, query="", **options):
        status, _, body = self.call("GET", "/recommendations", query=query, **{"session": self.manager, **options})
        self.assertEqual(status, 200, body)
        return body["data"]

    def denials(self, *resources):
        return self.query("SELECT resource_type, action, reason_code FROM audit.audit_event WHERE outcome = 'denied' "
                          "AND resource_type = ANY(%s) ORDER BY occurred_at", list(resources))

    def test_an_assigned_reviewer_decides_from_only_what_they_read(self):
        def check():
            self.draft()
            released = self.release()["metrics"]
            status, headers, _ = self.read(session=self.me)
            self.assertEqual((status, headers["etag"]), (200, '"1"'))
            self.assertEqual(self.call("POST", self.path + "/feedback-evidence", {"mode": "no_feedback_evidence"},
                                       if_match=headers["etag"])[0], 200)
            # The coordinator's tag is the one that C-05 takes.
            tag = self.read()[1]["etag"]
            self.assertEqual(tag, '"2:1:0"')
            self.assertEqual(self.listed("assigned_to=me", session=self.reviewer), [])
            self.assertEqual(self.assign(tag)[0], 200)

            item, = self.listed("assigned_to=me&state=pending_review", session=self.reviewer)
            path = "/recommendations/" + item["id"]
            status, headers, draft = self.read(path, session=self.reviewer)
            self.assertEqual(status, 200, draft)
            evidence = draft.pop("evidence")
            text = draft.pop("draft_text")
            self.assertEqual(draft, item)
            self.assertEqual(draft, {
                "id": self.path.rpartition("/")[2], "state": "pending_review", "version": 2,
                "claim_type": "descriptive", "draft_sha256": self.digest, "rule_version_id": self.rule,
                "run_id": self.baseline["run_id"], "assigned_reviewer_role": "ExpertApprover"})
            self.assertEqual(text, {"en": LOW["template_en"], "ar": LOW["template_ar"]})
            self.assertEqual(evidence["feedback_evidence"], "no_feedback_evidence")
            # Each figure is the one that M11 releases, with the population behind it.
            populations = {"improvement_pp": "K", "pair_coverage_pct": "E", "evidence_coverage_pct": "E"}
            missing = evidence["metrics"].pop("missing_or_insufficient")
            self.assertEqual(evidence["metrics"], {
                name: released[name] | ({"denominator": cell} if released[name]["state"] == "available" else {})
                for name, cell in populations.items()})
            self.assertEqual(evidence["metrics"]["improvement_pp"]["exact"], "-10")
            self.assertEqual(missing.get("exact"), str(released["missing_or_insufficient"]["n"])
                             if released["missing_or_insufficient"]["state"] == "available" else None)

            status, _, review = self.call(
                "POST", path + "/reviews", {"decision": "accept", "draft_sha256": draft["draft_sha256"],
                                            "reason": {"code": "REV-EVIDENCE-SUPPORTS"}},
                session=self.reviewer, if_match=headers["etag"])
            self.assertEqual((status, review["decision"]), (201, "accept"), review)
            # R16 covers drafts. A decision is R17, which no role may read.
            for session in (self.reviewer, self.manager, self.me):
                self.problem((404, "not_found"), self.read(session=session))
                self.assertEqual(self.listed(session=session), [])
            self.assertEqual(self.event("close", '"2:1:0"', NO_ACTION)[0], 201)
            self.assertEqual(self.event("reopen", '"2:1:1"')[0], 201)
            self.assertEqual([entry["state"] for entry in self.listed()], ["draft"])
            self.assertEqual(self.read()[1]["etag"], '"2:2:0"')
        self.with_app(check)

    def test_drafts_are_read_only_within_the_exact_scope(self):
        def check():
            self.draft()
            self.assertEqual(self.generate([self.seed_rule("R2", LOW), self.seed_rule(
                "R3", LOW | {"operator": "gt"})])[0], 202)
            abstained, = self.query("SELECT id FROM decision.recommendation WHERE state = 'abstained'")
            for session in (self.manager, self.me, self.reviewer):
                self.assertEqual(self.read(session=session)[0], 200)
                first = self.call("GET", "/recommendations", session=session, query="limit=1")[2]
                second = self.call("GET", "/recommendations", session=session,
                                   query="limit=1&cursor=" + first["page"]["next_cursor"])[2]
                self.assertEqual((first["page"]["has_more"], second["page"]),
                                 (True, {"has_more": False, "next_cursor": None}))
                self.assertEqual([entry["id"] for page in (first, second) for entry in page["data"]],
                                 sorted(entry["id"] for entry in self.listed(session=session)))
            # The stored sentence on limits is evidence; a reader gets the released completeness figures.
            self.assertNotIn("limitations", json.dumps(self.read()[2]))
            self.assertNotIn("not in it", json.dumps(self.read()[2]))
            for query, found in (("state=draft", 2), ("state=pending_review", 0), ("state=accepted", 0),
                                 ("assigned_to=me", 0), ("cohort_id=" + self.baseline["cohort_id"], 2)):
                self.assertEqual(len(self.listed(query)), found, query)
            proof, csrf = self.registry.proofs[self.registry.proposer]
            administrator = SimpleNamespace(identifier=proof, csrf_token=csrf)
            for path in ("/recommendations", self.path):
                self.problem((401, "unauthenticated"), self.read(path, session=None))
                self.problem((403, "forbidden"), self.read(path, session=administrator))
                self.problem((400, "unknown_parameter"), self.read(path, query="tenant=1"))
                self.problem((405, "method_not_allowed"), self.call("POST", path, {}))
            for query, expected in (
                    ("state=other", (422, "validation_failed")), ("cohort_id=x", (422, "validation_failed")),
                    ("cohort_id=" + UNKNOWN, (404, "not_found")), ("cursor=x", (400, "malformed_request")),
                    ("limit=201", (400, "malformed_request")), ("assigned_to=other", (400, "malformed_request"))):
                self.problem(expected, self.read("/recommendations", query=query))
            for path in ("/recommendations/" + UNKNOWN, "/recommendations/x",
                         "/recommendations/" + str(UUID(abstained[0]))):
                self.problem((404, "not_found"), self.read(path))
            self.assertEqual(len(self.denials("R16")), 15)
            self.admin("INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale')",
                       self.client.tenant_id, self.baseline["run_id"])
            self.problem((404, "not_found"), self.read())
            self.assertEqual(self.listed(), [])
            self.admin("UPDATE core.staff_assignment SET revoked_at = clock_timestamp(), revocation_reason = "
                       "'synthetic_scope_revoked' WHERE user_id = %s", self.user("manager"))
            self.problem((404, "not_found"), self.read())
            self.assertEqual(self.listed(), [])
        self.with_app(check)

    def become_delegate(self, *, granted):
        """Make the manager the assigned reviewer, with the reviewer duty in place of their own."""
        tenant, manager, grant, event = self.client.tenant_id, self.user("manager"), uuid4(), uuid4()
        scope = self.baseline["program_id"], self.baseline["cohort_id"]
        with self.client.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role = replica")
            db.execute("DELETE FROM core.staff_assignment WHERE (tenant_id, user_id) = (%s, %s)", (tenant, manager))
            db.execute("""INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
                VALUES (%s, %s, %s, %s, %s, 'reviewer', tstzrange(clock_timestamp() - interval '1 minute', NULL))""",
                       (tenant, uuid4(), manager, *scope))
            db.execute("UPDATE decision.review_coordination_command SET reviewer_id = %s WHERE tenant_id = %s",
                       (manager, tenant))
            if granted:
                db.execute("""INSERT INTO gov.scoped_grant (tenant_id, id, subject_user_id, grantee_role, grant_type,
                        resource, purpose_code, program_id, cohort_id, validity, requested_by, approved_by, reason_ref,
                        audit_ref)
                    VALUES (%s, %s, %s, 'TrainingManager', 'delegated_review', 'R17', 'REVIEW_DECISION', %s, %s,
                        tstzrange(clock_timestamp() - interval '1 minute', clock_timestamp() + interval '1 hour'),
                        %s, %s, %s, %s)""",
                           (tenant, grant, manager, *scope, self.drafter, self.approver, uuid4(), event))
                db.execute("""INSERT INTO audit.governance_authority_event
                        (tenant_id, id, authority_id, actor_id, occurred_at, event_type, version)
                    VALUES (%s, %s, %s, %s, clock_timestamp(), 'grant.approved', 1)""",
                           (tenant, event, grant, self.approver))

    def test_a_delegated_reviewer_reads_only_the_draft_assigned_to_them(self):
        def check():
            self.draft()
            self.assertEqual(self.assign()[0], 200)
            self.become_delegate(granted=False)
            self.problem((404, "not_found"), self.read())
            self.assertEqual(self.listed(), [])
            self.become_delegate(granted=True)
            status, headers, draft = self.read()
            self.assertEqual((status, headers.get("etag"), draft.get("assigned_reviewer_role")),
                             (200, '"1"', "TrainingManager"), draft)
            self.assertEqual(self.generate([self.seed_rule("R2", LOW)])[0], 202)
            self.assertEqual([entry["id"] for entry in self.listed()], [draft["id"]])
        self.with_app(check)

    def test_a_storage_guard_refusal_is_audited(self):
        def check():
            self.draft()
            self.admin("""CREATE FUNCTION decision.synthetic_guard() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic guard' USING ERRCODE = '42501'; END $$""")
            self.addCleanup(self.admin, "DROP FUNCTION IF EXISTS decision.synthetic_guard() CASCADE")
            self.admin("CREATE TRIGGER synthetic_guard BEFORE INSERT ON decision.recommendation_evidence "
                       "FOR EACH ROW EXECUTE FUNCTION decision.synthetic_guard()")
            self.problem((403, "forbidden"), self.call(
                "POST", self.path + "/feedback-evidence", {"mode": "no_feedback_evidence"}, if_match='"1"'))
            self.assertEqual(self.denials("R16"), [("R16", "C", "storage_refused")])
            self.assertEqual(self.count("decision.recommendation_evidence"), 0)
        self.with_app(check)

    def test_generation_jobs_share_the_audit_and_the_problem_form(self):
        def check():
            path = "/jobs/" + self.generate()[2]["job_id"]
            permitted = ("audit.audit_event WHERE event_type = 'access.decision' AND outcome = 'permitted' "
                         "AND resource_type = 'R16'")
            before = self.count(permitted)
            self.assertEqual(self.call("GET", path)[0], 200)
            self.assertEqual(self.count(permitted), before + 1)
            self.problem((400, "unknown_parameter"), self.call("GET", path, query="x=1"))
            self.problem((404, "not_found"), self.call("GET", path, session=self.manager))
            self.problem((404, "not_found"), self.call("GET", "/jobs/x"))
            self.problem((401, "unauthenticated"), self.call("GET", path, session=None))
            self.assertEqual([reason for _, _, reason in self.denials("R16")],
                             ["unknown_parameter", "not_found", "not_found"])
            self.admin("ALTER FUNCTION app.m08_generation_job(text, uuid) RENAME TO m08_generation_job_away")
            self.addCleanup(self.admin, "ALTER FUNCTION app.m08_generation_job_away(text, uuid) "
                                        "RENAME TO m08_generation_job")
            self.problem((503, "unavailable"), self.call("GET", path))
        self.with_app(check)

    def test_the_catalogue_holds_exactly_the_approved_codes(self):
        def check():
            rows = self.query("""SELECT operation, action, code, note_required, catalogue_id, catalogue_version,
                                        approval_ref FROM decision.review_reason_code""")
            self.assertEqual(sorted(rows), sorted(
                (operation, action, code, code == "LOOP-NO-ACTION-NEEDED", "m15.decision_loop_reason", "1.0.0",
                 "PR55-reason-codes-approval")
                for operation, codes in CATALOGUE.items() for code, actions in codes.items() for action in actions))
            for locale in ("en", "ar"):
                self.assertLessEqual({code for codes in CATALOGUE.values() for code in codes},
                                     message_catalogue(locale)["status_dictionary"].keys())
            # The migration sealed it: not even its owner adds, changes or removes a code.
            for statement in ("""INSERT INTO decision.review_reason_code
                                     (operation, action, code, catalogue_id, catalogue_version, approval_ref)
                                 VALUES ('API-C-06', 'accept', 'other', 'test', '1', 'test')""",
                              "UPDATE decision.review_reason_code SET code = 'other'",
                              "DELETE FROM decision.review_reason_code"):
                with self.subTest(statement), self.assertRaises(errors.DatabaseError):
                    with self.client.fixture.connect() as db:
                        self.bind(db)
                        db.execute(statement)
            self.assertEqual(self.count("decision.review_reason_code"), 13)
        self.with_app(check)

    def test_each_review_code_explains_only_its_own_decisions(self):
        def check():
            self.draft()
            self.link()
            self.assertEqual(self.assign('"2:1:0"')[0], 200)
            text = {"modified_text": {"en": LOW["template_en"], "ar": LOW["template_ar"]}}
            refused = 0
            for decision in ("accept", "modify", "reject"):
                changes = {"decision": decision, **(text if decision == "modify" else {})}
                for code in (*REVIEW_CODES, *LOOP_CODES, "synthetic", "rev-evidence-supports", ""):
                    if decision not in REVIEW_CODES.get(code, ()):
                        refused += 1
                        with self.subTest(decision=decision, code=code):
                            self.problem((422, "validation_failed"),
                                         self.review('"2"', {**changes, "reason": {"code": code}}))
                for reason in (None, {}, {"note": NOTE}, *({"code": USUAL[decision], "note": note} for note in (
                        "", " ", "a\nb", "a\u200bb", "x" * 1001, 1))):
                    refused += 1
                    with self.subTest(decision=decision, reason=reason):
                        self.problem((422, "validation_failed"), self.review('"2"', {**changes, "reason": reason}))
            self.assertEqual(len(self.denials("R17")), refused)
            self.assertEqual(self.count("decision.review"), 0)
            # The function that the application calls refuses the same mismatch by itself.
            with self.application(self.reviewer.identifier) as db:
                answer, = db.execute("SELECT app.m09_decide_review(%s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL)", (
                    self.reviewer.identifier, self.reviewer.csrf_token, self.path.rpartition("/")[2], '"2"', "accept",
                    self.digest, "REV-NOT-APPLICABLE", None)).fetchone()
            self.assertEqual(answer["refused"]["status"], 422)

            cycle, expected = 1, []
            for code, decisions in REVIEW_CODES.items():
                for decision in sorted(decisions):
                    with self.subTest(decision=decision, code=code):
                        if cycle == 1:
                            status, headers, body = self.review('"2"', {"decision": decision, "reason": {"code": code}})
                            self.assertEqual(status, 201, body)
                            tag = headers["etag"]
                        else:
                            tag, _ = self.decide(cycle, decision, code=code)
                    expected.append((decision, code, code, True, True))
                    closing = {"code": "LOOP-DRAFT-REJECTED"} if decision == "reject" else NO_ACTION
                    tag = self.advance("close", tag, closing)
                    self.advance("reopen", tag)
                    cycle += 1
            self.assertEqual(self.query("""
                SELECT h.decision, why.reason_code, e.reason_code, e.justification_ref = h.id,
                       'm15.decision_loop_reason:1.0.0' = ANY(e.versions)
                FROM decision.review h
                JOIN decision.review_reason why ON (why.tenant_id, why.review_id) = (h.tenant_id, h.id)
                JOIN decision.review_publication p ON (p.tenant_id, p.review_id) = (h.tenant_id, h.id)
                JOIN audit.audit_event e ON (e.tenant_id, e.id) = (p.tenant_id, p.audit_event_id)
                ORDER BY h.review_cycle"""), expected)
            self.assertEqual(len(expected), 8)
        self.with_app(check)

    def unmapped(self, event, tag):
        """No code of another event, another operation or no catalogue records this event."""
        for code in (*LOOP_CODES, *REVIEW_CODES, "synthetic", ""):
            if event not in LOOP_CODES.get(code, ()):
                with self.subTest(event=event, code=code):
                    self.problem((422, "validation_failed"), self.event(event, tag, {"code": code, "note": NOTE}))

    def conflicts(self, event, tag, *codes):
        """The code names a fact that storage does not hold, even with a justification."""
        for code in codes:
            with self.subTest(event=event, code=code):
                self.problem((409, "state_conflict"), self.event(event, tag, {"code": code, "note": NOTE}))

    def test_each_loop_code_needs_its_event_and_its_recorded_fact(self):
        def check():
            self.draft()
            self.link()
            closing = sorted(code for code, events in LOOP_CODES.items() if "close" in events)
            self.conflicts("close", '"2:1:0"', *closing)
            tag, _ = self.decide(1, "reject")
            self.unmapped("close", tag)
            self.conflicts("close", tag, "LOOP-FOLLOWUP-RECORDED", "LOOP-NO-ACTION-NEEDED")
            tag = self.advance("close", tag, {"code": "LOOP-DRAFT-REJECTED"})
            self.unmapped("reopen", tag)
            self.conflicts("reopen", tag, "LOOP-ESCALATED-REVIEW")
            self.advance("reopen", tag, {"code": "LOOP-DECISION-RECONSIDERED"})
            self.conflicts("close", '"2:2:2"', *closing)

            tag, _ = self.decide(2, "modify")
            self.conflicts("close", tag, "LOOP-DRAFT-REJECTED", "LOOP-FOLLOWUP-RECORDED")
            for note in ({}, *({"note": note} for note in ("", "   ", "\u00a0", "a\nb", "a\u200bb", "x" * 1001, None))):
                with self.subTest(note=note):
                    self.problem((422, "validation_failed"),
                                 self.event("close", tag, {"code": "LOOP-NO-ACTION-NEEDED", **note}))
            for note in (None, "", " ", "\t", "\u200b", "\u2003\u00a0", "\u200f\ufeff", "x" * 1001):
                with self.subTest(sql=note), self.application(self.reviewer.identifier) as db:
                    answer, = db.execute("SELECT app.m09_record_loop_event(%s, %s, %s, %s, 'close', %s, %s)", (
                        self.reviewer.identifier, self.reviewer.csrf_token, self.path.rpartition("/")[2], tag,
                        "LOOP-NO-ACTION-NEEDED", note)).fetchone()
                    self.assertEqual(answer.get("refused", {}).get("status"), 422, answer)
            tag = self.advance("close", tag, {**NO_ACTION, "note": "  " + NOTE + " "})
            self.assertEqual(self.query("""
                SELECT c.reason_note, e.reason_code, e.justification_ref = c.loop_event_id, e.actor_id, e.actor_role,
                       'm15.decision_loop_reason:1.0.0' = ANY(e.versions), position(c.reason_note IN to_jsonb(e)::text)
                FROM decision.decision_loop_command c
                JOIN audit.audit_event e ON (e.tenant_id, e.id) = (c.tenant_id, c.audit_event_id)
                WHERE c.reason_note IS NOT NULL"""),
                             [(NOTE, "LOOP-NO-ACTION-NEEDED", True, self.user("reviewer"), "ExpertApprover", True, 0)])
            for statement in ("UPDATE decision.decision_loop_command SET reason_note = 'other'",
                              "DELETE FROM decision.decision_loop_command"):
                with self.subTest(statement), self.assertRaises(errors.DatabaseError):
                    self.admin(statement)
            self.advance("reopen", tag)

            # Without an eligible reviewer the coordinator escalates. Later reviews may refer to that.
            self.reviewer_duty(held=False)
            self.assertEqual(self.escalate('"2:3:0"')[0], 201)
            self.reviewer_duty(held=True)
            self.conflicts("close", '"2:3:4"', *closing)
            self.assertEqual(self.assign('"2:3:1"')[0], 200)
            status, headers, _ = self.review('"2"', {"decision": "reject"})
            self.assertEqual(status, 201)
            tag = self.advance("close", headers["etag"], {"code": "LOOP-DRAFT-REJECTED"})
            self.advance("reopen", tag, {"code": "LOOP-ESCALATED-REVIEW"})
            # That escalation belongs to the cycle it asked about.
            tag, _ = self.decide(4, "reject")
            tag = self.advance("close", tag, {"code": "LOOP-DRAFT-REJECTED"})
            self.conflicts("reopen", tag, "LOOP-ESCALATED-REVIEW")
        self.with_app(check)

    def test_no_action_never_bypasses_an_action_a_follow_up_or_an_open_obligation(self):
        def check():
            self.draft()
            self.link()
            tag, review = self.decide(1)
            status, _, action = self.act(review["id"])
            self.assertEqual(status, 201, action)
            both = "LOOP-NO-ACTION-NEEDED", "LOOP-FOLLOWUP-RECORDED"
            self.conflicts("close", tag, *both)
            # The follow-up of another indicator does not stand in for the one that the action declared.
            other = self.follow_up({**action, "indicator": {**action["indicator"], "metric_code": "improvement_pp"}})
            self.conflicts("close", tag, *both)
            self.outcome(other)
            self.conflicts("close", tag, *both)
            own = self.follow_up(action)
            self.conflicts("close", tag, *both)
            # An approved absence is a recorded outcome, once the window is over.
            absence = {"absence_reason_code": "no_measurement"}
            self.outcome(own, absence)
            self.conflicts("close", tag, *CLOSING)
            self.end_window(action, days_ago=1)
            self.conflicts("close", tag, "LOOP-NO-ACTION-NEEDED", "LOOP-DRAFT-REJECTED")
            tag = self.advance("close", tag, {"code": "LOOP-FOLLOWUP-RECORDED"})
            # A closed loop takes no further follow-up, which nothing could make it wait for.
            late = {"indicator": {**action["indicator"], "metric_code": "mean_gap_pp"}, "window": self.window,
                    "baseline_run_id": self.baseline["run_id"]}
            self.problem((409, "state_conflict"), self.call(
                "POST", f"/corrective-actions/{action['id']}/follow-ups", late, idempotency_key=str(uuid4())))
            self.assertEqual(self.count("decision.follow_up"), 2)
            self.advance("reopen", tag)

            # A pending follow-up of an earlier cycle keeps the loop open for every code.
            tag, _ = self.decide(2, "reject")
            with self.client.fixture.connect() as db:
                db.execute("SET LOCAL session_replication_role = replica")
                for table in ("follow_up_outcome", "follow_up_outcome_command"):
                    db.execute(f"DELETE FROM decision.{table} WHERE follow_up_id = %s", (other["id"],))
            self.conflicts("close", tag, *both, "LOOP-DRAFT-REJECTED")
            self.outcome(other, absence)
            tag = self.advance("close", tag, {"code": "LOOP-DRAFT-REJECTED"})
            self.advance("reopen", tag)
            # An action of an earlier cycle still exists, and this decision has no follow-up of its own.
            tag, _ = self.decide(3)
            self.conflicts("close", tag, *both)

            # A draft that was reviewed without its feedback evidence, or a record that there is none.
            self.path, self.digest = self.another("R2")
            tag, _ = self.decide(1, version=1)
            self.conflicts("close", tag, "LOOP-NO-ACTION-NEEDED")

            self.path, self.digest = self.another("R3")
            self.link()
            tag, _ = self.decide(1)
            for session, expected in ((None, (401, "unauthenticated")), (self.me, (404, "not_found")),
                                      (self.client.sign_in("trainer"), (403, "forbidden")),
                                      (self.client.sign_in("reviewer"), (403, "reauth_required"))):
                self.problem(expected, self.event("close", tag, NO_ACTION, session=session))
            self.problem((403, "csrf_rejected"), self.event("close", tag, NO_ACTION, csrf=False))
            # The reviewer proves to be the requester under another account.
            with self.client.fixture.connect() as db:
                self.bind(db)
                prior, = db.execute("""
                    SELECT id FROM int001_private.identity_staff_binding_event WHERE account_id = %s
                    ORDER BY revision DESC LIMIT 1""", (self.user("reviewer"),)).fetchone()
                self.registry.change(db, UUID(self.user("reviewer")), self.persons["me"], "correct", prior)
            self.problem((403, "forbidden"), self.event("close", tag, NO_ACTION))
            self.assertEqual(self.denials("R17")[-1], ("R17", "A", "separation_of_duties"))
            self.admin("INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale')",
                       self.client.tenant_id, self.baseline["run_id"])
            self.conflicts("close", tag, "LOOP-NO-ACTION-NEEDED")
            self.assertEqual(self.count("decision.decision_loop_event"), 4)
        self.with_app(check)

    def test_an_outcome_without_a_measurement_closes_no_loop_before_its_window_ends(self):
        def check():
            early = {"no_data": {"absence_reason_code": "no_measurement"},
                     "inconclusive": {"outcome_run_id": self.baseline["run_id"]}}
            for number, (label, body) in enumerate({**early, "descriptive": None}.items()):
                with self.subTest(label):
                    if number:
                        self.path, self.digest = self.another(f"W{number}")
                    else:
                        self.draft()
                    self.link()
                    tag, review = self.decide(1)
                    status, _, action = self.act(review["id"])
                    self.assertEqual(status, 201, action)
                    follow_up = self.follow_up(action)
                    self.outcome(follow_up, body)
                    self.assertEqual(self.query("SELECT label FROM decision.follow_up_outcome WHERE follow_up_id = %s",
                                                follow_up["id"]), [(label,)])
                    if label in early:
                        # Before the window, and still on its last day.
                        self.conflicts("close", tag, *CLOSING)
                        self.end_window(action, days_ago=0)
                        self.conflicts("close", tag, *CLOSING)
                        self.end_window(action, days_ago=1)
                    self.advance("close", tag, {"code": "LOOP-FOLLOWUP-RECORDED"})
        self.with_app(check)

    def test_an_action_declares_a_window_that_starts_after_today(self):
        def check():
            self.draft()
            _, review = self.decide(1, version=1)
            today = datetime.now(UTC).date()
            window = lambda days: self.action_body(follow_up_window={
                "start": (today + timedelta(days=days)).isoformat(), "end": "2040-01-01"})
            for days in (-1, 0):
                with self.subTest(days):
                    refused = len(self.denials("R18"))
                    status, _, body = self.act(review["id"], window(days))
                    self.assertEqual((status, body["code"], body.get("errors")), (422, "validation_failed", [
                        {"pointer": "/follow_up_window/start", "code": "out_of_range"}]), body)
                    self.assertEqual(self.denials("R18")[refused:], [("R18", "C", "validation_failed")])
            self.assertEqual(self.count("decision.corrective_action"), 0)
            key = str(uuid4())
            status, _, action = self.act(review["id"], window(1), idempotency_key=key)
            self.assertEqual(status, 201, action)
            # The receipt comes first, so a replay never depends on the day.
            self.problem((409, "idempotency_key_reused"), self.act(review["id"], window(0), idempotency_key=key))
        self.with_app(check)

    def test_storage_keeps_the_reason_its_note_and_its_catalogue_together(self):
        def check():
            self.draft()
            self.link()
            _, review = self.decide(1)
            draft, code, catalogue = UUID(self.path.rpartition("/")[2]).hex, NO_ACTION["code"], CATALOGUE_REF

            def store(note=NOTE, versions=("2", "1", catalogue), justified=True, event="close", code=code):
                """Write one loop event as the schema's owner, without the function that C-10 calls."""
                with self.client.fixture.connect() as db:
                    self.bind(db)
                    made, tenant = uuid4(), self.client.tenant_id
                    happened, = db.execute("SELECT clock_timestamp()").fetchone()
                    audited, = db.execute(
                        "SELECT decision.loop_audit(%s, %s, 'ExpertApprover', 'loop.closed', 'R17', %s, 'A', "
                        "%s, %s, %s, 'clear', %s, %s::text[])",
                        (tenant, self.user("reviewer"), draft, happened, str(made), code,
                         made if justified else None, list(versions))).fetchone()
                    db.execute("""
                        INSERT INTO decision.decision_loop_command (tenant_id, loop_event_id, recommendation_id,
                            sequence, review_id, actor_role, person_id, binding_id, reason_note, audit_event_id)
                        SELECT tenant_id, %s, recommendation_id, 1, review_id, 'ExpertApprover', person_id, binding_id,
                               %s, %s
                        FROM decision.review_publication WHERE review_id = %s""", (made, note, audited, review["id"]))
                    db.execute("""
                        INSERT INTO decision.decision_loop_event (tenant_id, id, recommendation_id, review_cycle,
                            effective_version, event, reason_code, recorded_by, recorded_at)
                        VALUES (%s, %s, %s, 1, 2, %s, %s, %s, %s)""",
                               (tenant, made, draft, event, code, self.user("reviewer"), happened))
                    db.rollback()

            store()
            store(code="LOOP-DRAFT-REJECTED", note=None, justified=False)
            for changes in ({"note": None}, {"note": ""}, {"note": " "}, {"note": "\u200b"}, {"note": "\u00a0\u3000"},
                            {"justified": False}, {"versions": ("2", "1")}, {"versions": ("2", "1", "other:1.0.0")},
                            {"versions": ("2", "1", catalogue, catalogue)}, {"code": "LOOP-DECISION-RECONSIDERED"},
                            {"code": "REV-EVIDENCE-SUPPORTS"}):
                with self.subTest(changes), self.assertRaises(errors.InsufficientPrivilege):
                    store(**changes)

            def publish(versions):
                """Write the review's publication again, with these versions in its audit."""
                with self.client.fixture.connect() as db:
                    self.bind(db)
                    db.execute("RESET ROLE")
                    db.execute("SET LOCAL session_replication_role = replica")
                    db.execute("CREATE TEMP TABLE held ON COMMIT DROP AS SELECT * FROM decision.review_publication")
                    db.execute("DELETE FROM decision.review_publication")
                    db.execute("UPDATE audit.audit_event SET versions = versions[1:3] || %s::text[] "
                               "WHERE id = (SELECT audit_event_id FROM held)", (versions,))
                    db.execute("SET LOCAL session_replication_role = origin")
                    db.execute("INSERT INTO decision.review_publication SELECT * FROM held")
                    db.rollback()

            publish([catalogue])
            for versions in ([], ["other:1.0.0"], [catalogue, catalogue]):
                with self.subTest(versions), self.assertRaises(errors.InsufficientPrivilege):
                    publish(versions)
        self.with_app(check)

    def test_the_database_accepts_no_note_that_the_application_refuses(self):
        def check():
            marks = [chr(point) for point in range(1, 0x110000) if category(chr(point)) in ("Cc", "Cf", "Co")]
            spaces = [chr(point) for point in range(1, 0x110000) if chr(point).isspace()]
            with self.client.fixture.connect() as db:
                self.bind(db)
                accepted = lambda notes: [note for note, in db.execute(
                    "SELECT note FROM unnest(%s::text[]) note WHERE decision.note_permitted(note)", (notes,))]
                self.assertEqual(accepted(["a" + mark for mark in marks]), [])
                self.assertEqual(accepted([space * 3 for space in spaces] + ["", "x" * 1001]), [])
                good = [NOTE, "لا حاجة إلى إجراء.", "x", "x" * 1000, "a\u00a0b"]
                self.assertEqual(accepted(good), good)
        self.with_app(check)

    def end_window(self, action, *, days_ago):
        """Let the window that an action declared end this many days ago, by the database's UTC date."""
        with self.client.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role = replica")
            day, = db.execute("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date - %s::integer",
                              (days_ago,)).fetchone()
            window = day - timedelta(days=2), day, action["id"]
            for statement in (
                    "UPDATE decision.corrective_action SET follow_up_start = %s, follow_up_end = %s WHERE id = %s",
                    "UPDATE decision.follow_up f SET window_start = %s, window_end = %s, "
                    "declared_at = f.declared_at - interval '30 days' FROM decision.corrective_action a "
                    "WHERE a.id = %s AND (f.action_id, f.metric_code) = (a.id, a.metric_code)"):
                self.assertEqual(db.execute(statement, window).rowcount, 1)

    def another(self, code):
        """The path and digest of a further draft of the same run."""
        rule = self.seed_rule(code, LOW)
        self.assertEqual(self.generate([rule])[0], 202)
        (identifier, digest), = self.query(
            "SELECT id, draft_sha256 FROM decision.recommendation WHERE rule_id = %s", rule)
        return "/recommendations/" + str(UUID(identifier)), digest

    def report(self, **changes):
        body = {"report_type": "decision_loop", "scope": {
            name: self.baseline[name] for name in ("program_id", "cohort_id", "group_id")}, **changes}
        return self.call("POST", "/reports", body, idempotency_key=str(uuid4()))

    def test_the_loop_report_shows_released_results_and_only_provable_traces(self):
        def check():
            self.draft()
            draft = self.path.rpartition("/")[2]
            # Two current runs: without a recommendation nothing approved ranks them.
            for changes in ({}, {"recommendation_id": UNKNOWN}):
                self.assertEqual(self.report(**changes)[::2], (201, {"state": "withheld"}))
            for changes in ({"recommendation_id": "x"}, {"decision_traces": []}, {"breakdown": "cohort"},
                            {"report_type": "cohort_summary", "recommendation_id": draft}):
                self.problem((422, "validation_failed"), self.report(**changes))
            status, _, report = self.report(recommendation_id=draft)
            self.assertEqual((status, report["state"], report["report_type"]), (201, "available", "decision_loop"))
            self.assertEqual(report["decision_traces"], [{"draft_ref": draft, "review_state": "draft"}])
            self.assertEqual(report["rows"][0]["denominators"]["E"], {"state": "available", "n": 15})
            self.assertEqual(self.report(recommendation_id=draft)[2]["id"], report["id"])
            path = "/reports/" + report["id"]
            permitted = ("audit.audit_event WHERE event_type = 'access.decision' AND outcome = 'permitted' "
                         "AND resource_type = 'R16'")
            before = self.count(permitted)
            self.assertEqual(self.call("GET", path)[::2], (200, report))
            self.assertEqual(self.count(permitted), before + 1)
            # Traces hold opaque references, which API-RP-04 keeps out of the file.
            self.assertEqual(render_csv(report), render_csv(
                {name: value for name, value in report.items() if name != "decision_traces"}))
            self.assertEqual(self.assign()[0], 200)
            pending = self.report(recommendation_id=draft)[2]
            self.assertEqual(pending["decision_traces"], [{"draft_ref": draft, "review_state": "pending_review"}])
            # The earlier report no longer proves its trace, and a decision has no READ authority.
            earlier = self.call("GET", path)[2]
            self.assertEqual(earlier, {name: value for name, value in report.items() if name != "decision_traces"})
            self.assertEqual(self.review()[0], 201)
            self.assertNotIn("decision_traces", self.report(recommendation_id=draft)[2])
            self.assertNotIn("decision_traces", self.call("GET", "/reports/" + pending["id"])[2])
            self.admin("INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (%s, %s, 'stale')",
                       self.client.tenant_id, self.baseline["run_id"])
            self.assertEqual(self.report(recommendation_id=draft)[2], {"state": "withheld"})
            self.assertEqual(self.call("GET", path)[2], {"state": "withheld"})
        self.with_app(check)

    def test_the_application_login_reaches_the_loop_only_through_its_functions(self):
        def check():
            for statement in ("SELECT 1 FROM decision.recommendation", "SELECT 1 FROM decision.review_reason_code",
                              "INSERT INTO decision.review_reason_code VALUES (NULL)",
                              "SELECT decision.open_loop('x', 'x', 'API-C-01', NULL)",
                              "SELECT decision.draft_state(NULL, NULL)",
                              "SELECT m11_private.metric_released(NULL, NULL, NULL)"):
                with self.subTest(statement), self.assertRaises(errors.InsufficientPrivilege):
                    with self.application(self.me.identifier) as db:
                        db.execute(statement)
            self.assertEqual(self.query("""
                SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname IN ('decision', 'm11_private') AND (
                    has_function_privilege('qisha_app', p.oid, 'EXECUTE') OR has_function_privilege('public', p.oid, 'EXECUTE'))
                """), [])
        self.with_app(check)


if __name__ == "__main__":
    unittest.main()
