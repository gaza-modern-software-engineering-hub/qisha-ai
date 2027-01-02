"""Appeals on an item of the trainee's own Passport, and corrected assessor scores (migration 068).

The routes are mounted by create_app. Runs, corrections and recomputation come from the real producer
of the correction suite. The reason catalogue, staff identities and grants are deployment data without
an open route, so the tests insert them.
"""
import json
import unittest
from types import SimpleNamespace
from uuid import uuid4

import test_s1_bl_027_passport_postgres as passport
import test_s2_bl_013_passport_postgres as reviewed
import test_s2_bl_014_corrections_postgres as corrections

ENABLED = corrections.ENABLED
REASON = {"code": "synthetic"}
DIMENSION = "learning_improvement"

# The correction suite's arrangement and request helpers, without its tests.
Arrangement = type("Arrangement", (passport.PassportFixture, unittest.TestCase), {
    name: value for name, value in vars(corrections.CorrectionPostgresTests).items()
    if not name.startswith(("test_", "__"))})


@unittest.skipUnless(ENABLED, "requires the guarded follow-up profile")
class AppealPostgresTests(Arrangement):
    def with_appeals(self, check, *, appeal_codes=True):
        def run():
            from qisha.composition import (
                create_app, create_postgres_appeals_app, create_postgres_corrections_app)
            policy = self.client.session_policy
            bindings = {"open_application": self.application, "session_policy": policy}
            self.app = create_app(
                sessions=SimpleNamespace(policy=policy), allowed_origins=policy.allowed_origins,
                corrections_app=create_postgres_corrections_app(**bindings),
                appeals_app=create_postgres_appeals_app(**bindings))
            if appeal_codes:
                for operation, outcome in (("API-PP-05", "submitted"), ("API-PP-09", "accepted"),
                                           ("API-PP-09", "rejected"), ("API-PP-10", "escalated")):
                    self.admin("INSERT INTO passport.appeal_reason_code VALUES (%s,%s,%s,%s,%s,%s,%s)",
                               self.tenant, operation, outcome, "synthetic", "test", "1", "test")
            self.record_id, self.trainee_id = self.record()
            self.owner = self.trainee(self.session("OrgAdmin"), self.trainee_id)
            self.skill = str(self.query("""SELECT b.destination#>>'{versions,skills,id}' FROM "import".import_batch b
                JOIN measure.calculation_run r ON (r.tenant_id,r.batch_id)=(b.tenant_id,b.id) WHERE r.id=%s""",
                                        self.run_id)[0][0])
            self.item = {"dimension": DIMENSION, "skill_version_id": self.skill, "source_ref": self.run_id}
            check()
        self.with_app(run)

    def grant(self, actor, role="MEOfficer"):
        kind, purpose = {"MEOfficer": ("individual_quality", "QUALITY_ASSURANCE"),
                         "ExpertApprover": ("approval_review", "REVIEW_DECISION")}[role]
        grant, audit = uuid4(), uuid4()
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            db.execute("""INSERT INTO gov.scoped_grant (tenant_id,id,subject_user_id,grant_type,program_id,cohort_id,
                    resource,purpose_code,validity,requested_by,approved_by,reason_ref,audit_ref,grantee_role)
                VALUES (%s,%s,%s,%s,%s,%s,'R12',%s,tstzrange(clock_timestamp()-interval '1 minute',
                    clock_timestamp()+interval '1 hour'),%s,%s,%s,%s,%s)""",
                       (self.tenant, grant, actor.user, kind, self.program, self.client.cohort_id, purpose,
                        self.fixture.user, self.fixture.reviewer, uuid4(), audit, role))
            db.execute("""INSERT INTO audit.governance_authority_event
                    (tenant_id,id,authority_id,actor_id,occurred_at,event_type,version)
                VALUES (%s,%s,%s,%s,clock_timestamp(),'grant.approved',1)""",
                       (self.tenant, audit, grant, self.fixture.reviewer))
        return actor

    def handler(self, role="MEOfficer", **options):
        return self.grant(self.staff(role, "me" if role == "MEOfficer" else "reviewer", **options), role)

    def submit(self, item=None, *, session=None, key=None, reason=REASON, **options):
        return self.call("POST", "/me/appeals", {"evidence_item_ref": item or self.item, "reason": reason},
                         session=session or self.owner, idempotency_key=key or str(uuid4()), **options)

    def submitted(self, item=None, **options):
        status, _, made = self.submit(item, **options)
        self.assertEqual(status, 201, made)
        return made

    def answer(self, appeal, session, decision="reject", *, tag='"1"', reason=REASON, **options):
        """PP-09, or PP-10 for the decision 'escalate'."""
        if tag is not None:
            options["if_match"] = tag
        verb = "escalate" if decision == "escalate" else "decision"
        body = {"reason": reason} | ({} if verb == "escalate" else {"decision": decision})
        return self.call("POST", f"/appeals/{appeal['id']}/{verb}", body, session=session, **options)

    def own(self):
        status, _, body = self.call("GET", "/me/appeals", session=self.owner)
        self.assertEqual((status, body["page"]), (200, {"next_cursor": None, "has_more": False}), body)
        return body["data"]

    def judged(self, decider, assessor):
        """A standing competency decision and one of its ratings: only the fields that these functions read
        are meaningful, and nothing is marked synthetic, so the Passport shows it."""
        decision = uuid4()
        shared = {"tenant_id": str(self.tenant), "program_id": str(self.program),
                  "cohort_id": str(self.client.cohort_id), "trainee_id": str(self.trainee_id),
                  "skill_id": self.skill, "rubric_id": self.skill, "rubric_sha256": "x",
                  "occurrence_id": str(uuid4()), "membership_id": str(uuid4()), "synthetic": False}
        rows = {"competency.decision": shared | {
                    "id": str(decision), "rubric_content": {}, "decision": "reviewed_met", "reason_code": "x",
                    "outcome": {}, "ratings": [], "ratings_sha256": "x", "decided_by": str(decider.user),
                    "decided_by_person": str(uuid4()), "decided_at": "2026-01-02T00:00:00Z"},
                "competency.assessor_score": shared | {
                    "id": str(uuid4()), "roster_id": str(uuid4()), "instrument_id": str(uuid4()),
                    "indicator_code": "x", "value": "1", "assessor_id": str(assessor.user),
                    "person_id": str(uuid4()), "recorded_at": "2026-01-01T00:00:00Z"}}
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            for table, row in rows.items():
                db.execute(f"INSERT INTO {table} SELECT (jsonb_populate_record(NULL::{table}, %s::jsonb)).*",
                           (json.dumps(row),))
        return str(decision)

    def test_a_trainee_appeals_on_an_own_item_and_follows_its_state(self):
        def check():
            self.handler()
            key = str(uuid4())
            status, headers, made = self.submit(key=key, reason={"code": "synthetic", "note": "Please check."})
            meta = made.pop("meta")
            self.assertEqual((meta["privacy_level"], meta["synthetic"]), ("L2", True))
            self.assertEqual((status, made), (201, {
                "id": made["id"], "state": "submitted", "version": 1, "handler_role": "MEOfficer",
                "evidence_item_ref": self.item, "reason": {"code": "synthetic", "note": "Please check."},
                "history": [{"state": "submitted", "actor_role": "Trainee", "at": made["history"][0]["at"]}]}))
            self.assertNotIn("idempotent-replayed", headers)
            status, headers, again = self.submit(key=key, reason={"code": "synthetic", "note": "Please check."})
            again.pop("meta")
            self.assertEqual((status, headers["idempotent-replayed"], again), (201, "true", made))
            self.activate()
            for path in ("/me/appeals", "/appeals/" + made["id"]):
                self.assertIs(self.call("GET", path, session=self.owner)[2]["meta"]["synthetic"], False)
            self.problem((409, "idempotency_key_reused"), self.submit(key=key))
            self.assertEqual(self.own(), [made])
            status, headers, one = self.call("GET", "/appeals/" + made["id"], session=self.owner)
            self.assertEqual((status, headers["etag"], one["state"]), (200, '"1"', "submitted"))
            self.assertEqual(self.query("SELECT event_type,actor_id,reason_code FROM audit.audit_event "
                                        "WHERE tenant_id=%s AND resource_type='R21' AND outcome='succeeded'", self.tenant),
                             [("appeal.submitted", str(self.owner.user), "synthetic")])
            # An appeal alone changes no evidence.
            self.assertEqual(self.shown(self.owner)[DIMENSION]["value"]["exact"], "20")
        self.with_appeals(check)

    def test_only_an_item_of_the_own_passport_can_be_appealed(self):
        def check():
            other = self.trainee(self.session("OrgAdmin"), self.record(member=1)[1])
            for name, expected, answer in (
                    ("another run", (404, "not_found"), self.submit(self.item | {"source_ref": str(self.requests[1]["run_id"])})),
                    ("not an identifier", (404, "not_found"), self.submit(self.item | {"source_ref": "x"})),
                    ("another skill", (404, "not_found"), self.submit({"dimension": DIMENSION, "skill_version_id": str(uuid4())})),
                    ("no such dimension", (404, "not_found"), self.submit({"dimension": "readiness"})),
                    ("unknown field", (422, "validation_failed"), self.submit(self.item | {"trainee_id": str(self.trainee_id)})),
                    ("long note", (422, "validation_failed"), self.submit(reason={"code": "synthetic", "note": "x" * 501})),
                    ("unknown code", (422, "validation_failed"), self.submit(reason={"code": "other"})),
                    ("no reason", (422, "validation_failed"), self.call(
                        "POST", "/me/appeals", {"evidence_item_ref": self.item}, session=self.owner,
                        idempotency_key=str(uuid4()))),
                    ("forged", (403, "csrf_rejected"), self.submit(csrf=False)),
                    ("staff", (403, "forbidden"), self.submit(session=self.officer)),
                    ("unbound trainee", (403, "forbidden"), self.submit(
                        session=self.session("Trainee", program=self.program)))):
                with self.subTest(name):
                    self.problem(expected, answer)
            self.assertEqual(self.count("passport.correction_appeal"), 0)
            self.assertIn(("appeal.submitted", "no_rule"), self.denials(self.officer, "R21"))
            self.assertIn(("appeal.submitted", "not_an_own_item"), self.denials(self.owner, "R21"))
            made = self.submitted()
            self.problem((404, "not_found"), self.call("GET", "/appeals/" + made["id"], session=other))
            self.assertEqual(self.call("GET", "/me/appeals", session=other)[2]["data"], [])
            self.problem((403, "forbidden"), self.call("GET", "/appeals", session=self.owner))
        self.with_appeals(check)

    def test_without_an_approved_catalogue_every_write_is_unavailable(self):
        def check():
            self.problem((503, "unavailable"), self.submit())
            self.assertIn(("appeal.submitted", "reason_catalogue"), self.denials(self.owner, "R21"))
            self.assertEqual(self.count("passport.correction_appeal"), 0)
            officer = self.handler()
            add = lambda: self.admin("INSERT INTO passport.appeal_reason_code VALUES (%s,'API-PP-05','submitted',"
                                     "'synthetic','test','1','test')", self.tenant)
            add()
            made = self.submitted()
            for decision in ("accept", "reject", "escalate"):
                self.problem((503, "unavailable"), self.answer(made, officer, decision))
            self.assertEqual(self.own()[0]["version"], 1)
        self.with_appeals(check, appeal_codes=False)

    def test_without_an_independent_handler_the_appeal_waits_and_nothing_expires(self):
        def check():
            # An officer without the grant, and the importer with it, cannot handle it.
            importer = self.handler(person=self.persons["me"])
            made = self.submitted()
            self.assertEqual((made["state"], made["handler_role"], made["version"]), ("pending_reviewer", None, 2))
            self.assertEqual([(step["state"], step.get("actor_role")) for step in made["history"]],
                             [("submitted", "Trainee"), ("pending_reviewer", None)])
            self.problem((403, "separation_of_duties"), self.answer(made, importer, tag='"2"'))
            self.problem((404, "not_found"), self.answer(made, self.officer, tag='"2"'))
            self.assertEqual(self.own()[0]["state"], "pending_reviewer")
            mine = lambda actor: [row["id"] for row in self.call(
                "GET", "/appeals", session=actor, query="assigned_to=me&state=pending_reviewer")[2]["data"]]
            self.assertEqual(mine(importer), [])
            self.grant(self.officer)
            self.assertEqual(mine(self.officer), [made["id"]])
            self.assertEqual(self.answer(made, self.officer, tag='"2"')[0], 200)
        self.with_appeals(check)

    def test_a_rejection_tells_the_trainee_the_reason_and_the_role_only(self):
        def check():
            officer = self.handler()
            made = self.submitted()
            self.problem((428, "precondition_required"), self.answer(made, officer, tag=None))
            self.problem((412, "precondition_failed"), self.answer(made, officer, tag='"9"'))
            self.problem((403, "csrf_rejected"), self.answer(made, officer, csrf=False))
            self.problem((422, "validation_failed"), self.answer(made, officer, reason={"code": "other"}))
            self.problem((403, "reauth_required"), self.answer(made, self.handler(step_up=False)))
            self.problem((403, "forbidden"), self.answer(made, self.trainer))
            status, headers, body = self.answer(made, officer, reason={"code": "synthetic", "note": "Checked."})
            self.assertEqual((status, headers["etag"], body["state"], body["handler_role"]),
                             (200, '"2"', "rejected", "MEOfficer"), body)
            self.assertEqual(body["decision_reason"], {"code": "synthetic", "note": "Checked."})
            self.assertEqual(body["trainee_pseudo_id"], self.query(
                "SELECT pseudo_id FROM core.trainee_in_program WHERE id=%s", self.trainee_id)[0][0])
            shown, = self.own()
            self.assertEqual((shown["state"], shown["handler_role"], shown["decision_reason"]),
                             ("rejected", "MEOfficer", {"code": "synthetic"}))
            self.assertEqual([step["actor_role"] for step in shown["history"]], ["Trainee", "MEOfficer"])
            self.assertNotIn(str(officer.user), json.dumps(shown))
            self.assertNotIn("Checked.", json.dumps(shown))
            self.problem((409, "state_conflict"), self.answer(made, officer, "accept", tag='"2"'))
            self.assertEqual(self.query(
                "SELECT event_type,actor_id,coi_result FROM audit.audit_event WHERE tenant_id=%s "
                "AND event_type='appeal.decided' AND outcome='succeeded'", self.tenant),
                [("appeal.decided", str(officer.user), "clear")])
            with self.assertRaisesRegex(Exception, "append-only"):
                self.admin("DELETE FROM passport.correction_appeal WHERE id=%s", made["id"])
            with self.assertRaisesRegex(Exception, "append-only"):
                self.admin("UPDATE passport.appeal_event SET state='accepted' WHERE appeal_id=%s", made["id"])
        self.with_appeals(check)

    def test_an_acceptance_rests_on_a_correction_made_after_the_appeal(self):
        def check():
            # AC-244: who approved the value that is appealed cannot answer the appeal.
            self.corrected(self.record_id, "80")
            self.work()
            self.grant(self.officer)
            second = self.handler()
            item = self.shown(self.owner)[DIMENSION]
            made = self.submitted(self.item | {"source_ref": item["source_ref"]})
            self.problem((403, "separation_of_duties"), self.answer(made, self.officer))
            self.problem((409, "state_conflict"), self.answer(made, second, "accept"))
            self.assertIn(("appeal.decided", "no_approved_correction"), self.denials(second, "R21"))
            # A correction of a classmate answers nothing.
            self.corrected(self.record(member=1)[0], "61")
            self.problem((409, "state_conflict"), self.answer(made, second, "accept"))
            approved = self.corrected(self.record_id, "95")
            status, _, body = self.answer(made, second, "accept")
            self.assertEqual((status, body["state"]), (200, "accepted"), body)
            self.assertEqual(self.query("SELECT correction_id::text FROM passport.appeal_event WHERE tenant_id=%s "
                                        "AND state='accepted'", self.tenant), [(approved["id"],)])
            self.assertEqual(self.own()[0]["state"], "accepted")
            self.work()
            renewed = self.shown(self.owner)[DIMENSION]
            self.assertEqual((renewed["value"]["exact"], renewed["needs_re_review"]), ("25", True))
            self.assertNotEqual(renewed["source_ref"], item["source_ref"])
            self.assertEqual(self.query('SELECT cells->>\'raw_score\' FROM "import".source_record WHERE id=%s',
                                        self.record_id), [("90",)])
        self.with_appeals(check)

    def test_a_competency_decision_goes_to_an_independent_expert(self):
        def check():
            officer, decider = self.handler(), self.handler("ExpertApprover")
            expert, assessor = self.handler("ExpertApprover"), self.staff("Trainer", "assessor")
            decision = self.judged(decider, assessor)
            before = self.query("SELECT to_jsonb(d) FROM competency.decision d WHERE id=%s", decision)
            competency = {"dimension": "reviewed_practical_competency", "source_ref": decision}
            made, measured = self.submitted(competency), self.submitted()
            row = lambda: self.shown(self.owner)["reviewed_practical_competency"]
            self.assertEqual((row()["status"], row()["needs_re_review"]), ("reviewed_met", False))
            for appeal in (made, measured):
                for answer in ("accept", "reject"):
                    self.problem((409, "escalation_required"), self.answer(appeal, officer, answer))
            # An Expert knows only of what was escalated.
            self.problem((404, "not_found"), self.answer(made, expert))
            self.problem((404, "not_found"), self.call("GET", "/appeals/" + made["id"], session=expert))
            self.problem((403, "forbidden"), self.answer(made, expert, "escalate"))
            status, _, body = self.answer(made, officer, "escalate")
            self.assertEqual((status, body["state"], body["handler_role"], body["version"]),
                             (200, "escalated", "ExpertApprover", 2), body)
            self.problem((409, "state_conflict"), self.answer(made, officer, "escalate", tag='"2"'))
            self.problem((409, "escalation_required"), self.answer(made, officer, tag='"2"'))
            self.problem((403, "separation_of_duties"), self.answer(made, decider, "accept", tag='"2"'))
            queue = lambda actor: [entry["id"] for entry in self.call(
                "GET", "/appeals", session=actor, query="assigned_to=me")[2]["data"]]
            self.assertEqual((queue(expert), queue(decider), queue(officer)), ([made["id"]], [], []))
            status, _, body = self.answer(made, expert, "accept", tag='"2"')
            self.assertEqual((status, body["state"], body["handler_role"]), (200, "accepted", "ExpertApprover"), body)
            self.assertEqual((row()["status"], row()["needs_re_review"]), ("reviewed_met", True))
            self.assertEqual(self.query("SELECT to_jsonb(d) FROM competency.decision d WHERE id=%s", decision), before)
        self.with_appeals(check)

    def test_the_queue_is_scoped_and_a_manager_sees_the_status_only(self):
        def check():
            officer, manager = self.handler(), self.staff("TrainingManager", "manager")
            outside = self.grant(self.staff("MEOfficer", "me", cohort=False))
            made = [self.submitted(reason={"code": "synthetic", "note": "Private."}) for _ in range(3)]
            listed = lambda actor, query="": self.call("GET", "/appeals", session=actor, query=query)
            first = listed(officer, "limit=2")[2]
            self.assertEqual((len(first["data"]), first["page"]["has_more"]), (2, True))
            second = listed(officer, "limit=2&cursor=" + first["page"]["next_cursor"])[2]
            self.assertEqual({row["id"] for row in first["data"] + second["data"]}, {row["id"] for row in made})
            self.assertEqual(second["page"], {"next_cursor": None, "has_more": False})
            self.assertEqual(listed(officer, "state=rejected")[2]["data"], [])
            # The queue proves independence for each appeal, so one page examines a bounded number of them.
            limit, = self.query("SELECT pg_get_functiondef('passport.appeal_scan_limit()'::regprocedure)")[0]
            self.addCleanup(self.change, limit)
            self.change(limit.replace("200", "2"))
            seen, pages, query = [], [], "assigned_to=me"
            while query:
                page = listed(officer, query)[2]
                seen += [row["id"] for row in page["data"]]
                pages.append(len(page["data"]))
                query = page["page"]["has_more"] and "assigned_to=me&cursor=" + page["page"]["next_cursor"]
            self.assertEqual((seen, pages), ([row["id"] for row in first["data"] + second["data"]], [2, 1]))
            self.assertEqual(self.query("SELECT count(*) FROM passport.correction_appeal WHERE tenant_id=%s", self.tenant),
                             [(3,)])
            for query in ("state=other", "assigned_to=" + str(officer.user), "limit=0", "trainee=x"):
                self.problem((422, "validation_failed"), listed(officer, query))
            self.assertEqual(listed(outside)[2]["data"], [])
            self.assertEqual(listed(self.officer)[2]["data"], [])  # No QUALITY grant.
            self.problem((403, "forbidden"), listed(self.trainer))
            for row in (*listed(manager)[2]["data"], self.call("GET", "/appeals/" + made[0]["id"], session=manager)[2]):
                row.pop("meta", None)
                self.assertEqual(set(row), {"id", "state", "version", "handler_role", "evidence_item_ref", "history"})
                self.assertEqual(row["evidence_item_ref"], {"dimension": DIMENSION})
            self.assertGreaterEqual(self.count("audit.audit_event", "resource_type='R21' AND outcome='permitted' "
                                               f"AND actor_id='{officer.user}'"), 2)
        self.with_appeals(check)

    def test_the_application_reaches_appeals_only_through_its_commands(self):
        import psycopg

        def check():
            self.handler()
            self.submitted()
            for table in ("passport.correction_appeal", "passport.appeal_event", "passport.appeal_reason_code",
                          "competency.score_successor"):
                with self.subTest(table), self.application(self.owner.proof) as db:
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        db.execute(f"SELECT * FROM {table}")
            self.assertEqual(self.query("""SELECT p.oid::regprocedure::text FROM pg_proc p
                JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE has_function_privilege('qisha_app',p.oid,'EXECUTE')
                  AND (n.nspname='passport' OR n.nspname='competency'
                       AND p.proname IN ('append_score_successor','standing_value','corrected_since'))"""), [])
            self.assertEqual(self.query("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='passport' AND c.relkind='r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"""),
                [(0,)])
        self.with_appeals(check)


@unittest.skipUnless(ENABLED, "requires the guarded follow-up profile")
class CorrectedScorePostgresTests(reviewed.Arrangement):
    """D12. No route is contracted for the corrected value, so the function is called directly."""

    def test_a_corrected_score_is_a_successor_and_reopens_the_same_occurrence(self):
        self.both_meet()
        status, _, first = self.decide()
        self.assertEqual(status, 201, first)
        tenant, appeal, handler = self.h.tenant_id, str(uuid4()), self.h.identities["me"].user_id
        score = self.admin("""SELECT x.id::text FROM competency.assessor_score x WHERE x.tenant_id=%s
            AND x.indicator_code='problem_solving' AND x.assessor_id=%s""",
                           (tenant, self.h.identities["assessor-1"].user_id))[0]
        rows = lambda: self.admin("""SELECT (SELECT to_jsonb(x) FROM competency.assessor_score x WHERE x.id=%s),
            (SELECT to_jsonb(d) FROM competency.decision d WHERE d.id=%s)""", (score, first["id"]))
        append = lambda value: self.admin("SELECT competency.append_score_successor(%s,%s,%s,%s)",
                                          (tenant, appeal, score, value))[0]
        before = rows()
        conflict = self.decide()
        self.assertEqual((conflict[0], conflict[2]["code"]), (409, "state_conflict"), conflict)
        self.admin("""INSERT INTO passport.correction_appeal (tenant_id,id,program_id,cohort_id,group_id,trainee_id,
                skill_id,dimension,source_ref,decision_id,original_decided_by,reason_code,submitted_by,submitted_at,
                key_digest,request_digest)
            SELECT d.tenant_id,%s,d.program_id,d.cohort_id,%s,d.trainee_id,d.skill_id,'reviewed_practical_competency',
                d.id,d.id,d.decided_by,'x',%s,clock_timestamp(),'','' FROM competency.decision d WHERE d.id=%s""",
                   (appeal, self.h.fixture.group, handler, first["id"]))
        with self.assertRaisesRegex(Exception, "Score correction refused"):
            append("4")  # The appeal is not accepted.
        self.admin("""INSERT INTO passport.appeal_event (tenant_id,appeal_id,version,state,actor_id,actor_role,
                original_decided_by,reason_code,recorded_at)
            SELECT tenant_id,id,1,'accepted',%s,'ExpertApprover',original_decided_by,'x',clock_timestamp()
            FROM passport.correction_appeal WHERE id=%s""", (handler, appeal))
        read = lambda decision: self.call("GET", reviewed.decisions.DECISIONS + "/" + decision, self.reviewer)[2]
        self.assertTrue(read(first["id"])["needs_re_review"])
        for value in ("3", "9", "x", None):  # The standing value, then values outside the scale.
            with self.subTest(value), self.assertRaisesRegex(Exception, "Score correction refused"):
                append(value)
        self.assertEqual(append("4"), 1)
        self.assertEqual(rows(), before)
        self.assertEqual([row["score"]["exact"] for row in self.evidence()[2]["data"] if row["id"] == score], ["4"])
        status, _, second = self.decide()
        self.assertEqual(status, 201, second)
        self.assertEqual((read(first["id"])["needs_re_review"], read(second["id"])["needs_re_review"]), (True, False))
        self.assertEqual(self.admin("SELECT supersedes_id::text FROM competency.decision WHERE id=%s",
                                    (second["id"],))[0], first["id"])
        ratings = self.admin("SELECT ratings FROM competency.decision WHERE id=%s", (second["id"],))[0]
        self.assertEqual(sorted(entry["values"]["problem_solving"] for entry in ratings), ["3", "4"])
        self.assertEqual(rows(), before)
        with self.assertRaisesRegex(Exception, "Score correction refused"):
            append("2")  # The decision that the appeal was about no longer stands.


if __name__ == "__main__":
    unittest.main()
