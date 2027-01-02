"""FR-021, FR-236, BR-072 and W04-05 section 14: drafts, reviews and follow-ups after a correction."""

import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import test_s1_bl_027_passport_postgres as passport
import test_s2_bl_010_decisions_http_postgres as loop
import test_s2_bl_014_corrections_postgres as corrections

ENABLED = corrections.ENABLED
# Their helpers only: a test class named here would run again in this module.
Loop, Corrections = (SimpleNamespace(**vars(suite)) for suite in (
    loop.DecisionLoopHttpTests, corrections.CorrectionPostgresTests))
COVERAGE = loop.LOW | {"metric": "pair_coverage_pct", "threshold": "90"}


@unittest.skipUnless(ENABLED, "requires the guarded follow-up profile")
class ReReviewPostgresTests(passport.PassportFixture, unittest.TestCase):
    for name in ("admin", "seed_identities", "seed_rule", "user", "assign", "review", "event", "link", "decide",
                 "advance", "follow_up", "outcome", "action_body", "act", "end_window"):
        locals()[name] = getattr(Loop, name)
    for name in ("staff", "problem", "record", "request", "next_officer", "open", "only_own_jobs", "jobs", "work"):
        locals()[name] = getattr(Corrections, name)
    # The request route of corrections is unavailable without an approved catalogue.
    decide_correction = Corrections.decide
    del name

    def call(self, method, path, body=None, *, session=None, **options):
        return Corrections.call(self, method, path, body, session=session or self.me, **options)

    def with_app(self, check, *, rule=COVERAGE):
        measured = datetime.now(UTC) + timedelta(days=3)
        self.window = {"start": (measured - timedelta(days=1)).date().isoformat(),
                       "end": (measured + timedelta(days=1)).date().isoformat()}

        def ready():
            from qisha.modules.m11.ports import create_result_release_service
            service = create_result_release_service(open_application=self.application)
            self.release = lambda run: service.metrics(self.me.identifier, run)
            self.baseline, self.later = ({**request, "run_id": str(request["run_id"])} for request in self.requests)
            self.manager = self.client.sign_in("manager")
            self.reviewer = self.client.step_up(self.client.sign_in("reviewer"))
            self.rule = self.seed_rule("R1", rule)
            self.release(self.run_id)
            check()
        Corrections.with_app(self, ready, evidence={0: loop.MIXED, 1: loop.MIXED}, later_run=measured)

    def draft(self, run=None):
        run = run or self.run_id
        self.assertEqual(self.call("POST", "/recommendation-generations", {
            "run_id": run, "rule_version_ids": [self.rule]}, idempotency_key=str(uuid4()))[0], 202)
        (identifier, self.digest), = self.query(
            "SELECT id,draft_sha256 FROM decision.recommendation WHERE run_id=%s AND state='draft'", run)
        self.path = "/recommendations/" + str(UUID(identifier))
        return self.path

    def fix(self, value="61", member=0, occasion="post", field="raw_score"):
        """Approve a correction and recompute, and return the run that is current now."""
        made = self.request(self.record(member=member, occasion=occasion)[0], value, field=field)
        self.assertEqual(made[0], 201, made)
        done = self.decide_correction(made[2]["id"], session=self.next_officer())
        self.assertEqual(done[0], 200, done)
        self.work()
        run, = self.query("""SELECT r.id::text FROM measure.calculation_run r WHERE r.batch_id=(
            SELECT b.batch_id FROM measure.calculation_run b WHERE b.id=%s) AND NOT EXISTS (
            SELECT FROM measure.result_status_event e WHERE e.run_id=r.id)""", self.run_id)
        return run[0]

    def state(self, path=None):
        status, _, body = self.call("GET", path or self.path)
        return body["state"] if status == 200 else status

    def listed(self, query=""):
        status, _, body = self.call("GET", "/recommendations", query=query)
        self.assertEqual(status, 200, body)
        return {"/recommendations/" + item["id"]: item["state"] for item in body["data"]}

    def history(self):
        """Every stored fact of the human decisions, byte for byte."""
        return [self.query(f"SELECT to_jsonb(x)::text FROM {table} x ORDER BY 1") for table in (
            "decision.recommendation", "decision.review", "decision.review_reason", "decision.review_cycle",
            "decision.review_publication", "decision.corrective_action", "decision.decision_loop_event")]

    def conflict(self, answer):
        self.problem((409, "state_conflict"), answer)

    def test_a_changed_result_reopens_the_review_and_ends_the_old_loop(self):
        """AC-021, AC-245 and D27: no close code holds, so the loop ends through its re-review."""
        def check():
            self.draft()
            old = self.path
            self.link()
            tag, _ = self.decide(1)
            self.assertEqual(self.state(), 404)  # A decided draft is not read here, as before.
            kept = self.history()
            new = self.fix()
            self.assertEqual(self.state(), "needs_re_review")
            self.assertEqual(self.listed(), {old: "needs_re_review"})
            self.assertEqual(self.listed("state=needs_re_review"), {old: "needs_re_review"})
            self.assertEqual(self.listed("state=draft"), {})
            _, _, body = self.call("GET", old)
            self.assertFalse(body.keys() & {"evidence", "draft_text"}, body)
            self.assertEqual(self.history(), kept)
            # The stale run closes, reopens and changes nothing.
            for code in ("LOOP-NO-ACTION-NEEDED", "LOOP-FOLLOWUP-RECORDED", "LOOP-DRAFT-REJECTED"):
                self.conflict(self.event("close", tag, {"code": code, "note": "Synthetic."}))
            self.assertEqual(self.history(), kept)

            self.release(new)
            self.draft(new)
            self.assertNotEqual(self.path, old)
            self.assertEqual(self.listed(), {old: "superseded", self.path: "draft"})
            self.link()
            tag, _ = self.decide(1)
            self.advance("close", tag, {"code": "LOOP-NO-ACTION-NEEDED", "note": "Synthetic justification."})
            self.assertEqual(self.state(old), "superseded")
            self.assertEqual([row for row in kept[1] if row not in self.history()[1]], [])
        self.with_app(check)

    def not_independent(self, answer):
        """The caller learns only that it is refused; the audit names the reason."""
        self.problem((403, "forbidden"), answer)
        self.assertEqual(self.query("SELECT reason_code FROM audit.audit_event WHERE outcome='denied' "
                                    "ORDER BY occurred_at DESC LIMIT 1"), [("separation_of_duties",)])

    def caused(self, actor, outcome):
        """Record that the actor asked for the calculation of the drafted run."""
        with self.fixture.connect() as db:
            db.execute("SET LOCAL session_replication_role=replica")
            db.execute("DELETE FROM measure.run_request")
            db.execute("""INSERT INTO measure.run_request (tenant_id,batch_id,program_id,cohort_id,group_id,
                    roster_version_id,run_id,outcome,job_id,actor_id,actor_role,key_digest,request_digest,requested_at)
                SELECT tenant_id,batch_id,program_id,cohort_id,group_id,roster_version_id,id,%s,%s,%s,'MEOfficer',
                    sha256('a'),sha256('b'),clock_timestamp() FROM measure.calculation_run WHERE id=%s""",
                       (outcome, None if outcome == "existing" else uuid4(), actor.user, self.run_id))

    def test_whoever_requested_the_calculation_does_not_review_its_draft(self):
        """SOD-04, for the person and not only the account."""
        def check():
            self.draft()
            self.link()
            officer = self.staff("MEOfficer", "me", person=self.persons["reviewer"])
            for outcome in ("requested", "joined", "recompute"):
                with self.subTest(outcome):
                    self.caused(officer, outcome)
                    self.not_independent(self.assign('"2:1:0"'))
            # Asking for a run that already exists calculated nothing.
            self.caused(officer, "existing")
            self.assertEqual(self.assign('"2:1:0"')[0], 200)
            self.caused(officer, "requested")
            self.not_independent(self.review('"2"'))
            self.assertEqual(self.query("SELECT count(*) FROM decision.review"), [(0,)])
        self.with_app(check)

    def corrected_by_the_reviewer(self, helper):
        """The helper is the session that requests ('trainer') or approves ('officer') the correction."""
        def check():
            setattr(self, helper, self.staff("MEOfficer", "me", person=self.persons["reviewer"]))
            run = self.fix()
            self.release(run)
            self.draft(run)
            self.link()
            self.not_independent(self.assign('"2:1:0"'))
        self.with_app(check)

    def test_whoever_requested_a_correction_does_not_review_the_new_draft(self):
        self.corrected_by_the_reviewer("trainer")

    def test_whoever_approved_a_correction_does_not_review_the_new_draft(self):
        self.corrected_by_the_reviewer("officer")

    def test_an_outstanding_recomputation_ends_nothing(self):
        def check():
            self.draft()
            self.link()
            tag, _ = self.decide(1)
            made = self.request(self.record()[0], "61")
            self.assertEqual(self.decide_correction(made[2]["id"])[0], 200)
            self.assertEqual((self.state(), self.listed()), (404, {}))
            self.conflict(self.event("close", tag, {"code": "LOOP-NO-ACTION-NEEDED", "note": "Synthetic."}))
        self.with_app(check)

    def test_an_equal_result_is_linked_to_the_new_run_without_a_state_change(self):
        """W04-05 section 14.4: a corrected time leaves every exact metric unchanged."""
        def check():
            self.draft()
            when = (datetime.now(UTC) + timedelta(minutes=9)).replace(microsecond=0).isoformat()
            first = self.fix(when, field="assessment_timestamp")
            self.assertNotEqual(first, self.run_id)
            self.assertEqual(self.query("SELECT metrics_differ FROM measure.run_successor"), [(False,)])
            self.assertEqual((self.state(), self.listed()), ("draft", {self.path: "draft"}))
            self.link()
            tag, review = self.decide(1)
            status, _, action = self.act(review["id"])
            self.assertEqual(status, 201, action)
            # A later difference still reaches the draft through the link.
            self.fix("61")
            self.assertEqual(self.state(), "needs_re_review")
            self.assertEqual(self.act(review["id"])[0], 409)
        self.with_app(check)

    def test_a_follow_up_is_compared_with_the_recomputed_baseline(self):
        """W04-05 section 14.5, and BR-075 for what no longer compares."""
        def check():
            self.draft()
            self.link()
            _, review = self.decide(1)
            status, _, action = self.act(review["id"])
            self.assertEqual(status, 201, action)
            declared = self.follow_up(action)
            made = self.request(self.record()[0], "61")
            self.assertEqual(self.decide_correction(made[2]["id"])[0], 200)
            path = f"/follow-ups/{declared['id']}/outcome"
            # No run stands for the baseline until it is recomputed.
            self.conflict(self.call("POST", path, {"outcome_run_id": self.later["run_id"]}, if_match='"1"'))
            self.conflict(self.call("POST", path, {"outcome_run_id": self.run_id}, if_match='"1"'))
            self.work()
            self.outcome(declared)
            self.assertEqual(self.query("SELECT label FROM decision.follow_up_outcome"), [("descriptive",)])
            self.assertEqual(self.query("SELECT decision.outcome_holds(tenant_id,id) FROM decision.follow_up"), [(True,)])
        self.with_app(check)

    def test_a_measurement_dated_after_the_clock_closes_no_loop(self):
        """D36: the later run says that it was measured in three days."""
        def check():
            self.draft()
            self.link()
            tag, review = self.decide(1)
            status, _, action = self.act(review["id"])
            self.assertEqual(status, 201, action)
            declared = self.follow_up(action)
            self.outcome(declared, measured=False)
            self.assertEqual(self.query("SELECT label FROM decision.follow_up_outcome"), [("descriptive",)])
            self.conflict(self.event("close", tag, {"code": "LOOP-FOLLOWUP-RECORDED"}))
            self.assertEqual(self.query("SELECT count(*) FROM decision.decision_loop_event"), [(0,)])
        self.with_app(check)

    def test_a_filter_without_matches_examines_a_bounded_number_of_drafts(self):
        """D25."""
        def check():
            paths = [self.draft()]
            for number in range(2, 6):
                self.rule = self.seed_rule(f"R{number}", COVERAGE)
                self.call("POST", "/recommendation-generations", {"run_id": self.run_id, "rule_version_ids": [self.rule]},
                          idempotency_key=str(uuid4()))
            paths = sorted(self.listed())
            self.assertEqual(len(paths), 5)
            with self.fixture.connect() as db:
                limit, = db.execute("SELECT pg_get_functiondef('decision.draft_scan_limit()'::regprocedure)").fetchone()
            self.addCleanup(self.admin, limit)
            self.admin(limit.replace("500", "2"))
            seen, pages, query = [], 0, ""
            while True:
                _, _, body = self.call("GET", "/recommendations", query=query)
                seen += ["/recommendations/" + item["id"] for item in body["data"]]
                pages += 1
                self.assertLessEqual(len(body["data"]), 2)
                if not body["page"]["has_more"]:
                    break
                query = "cursor=" + body["page"]["next_cursor"]
            self.assertEqual((seen, pages), (paths, 3))
            _, _, body = self.call("GET", "/recommendations", query="state=pending_reviewer")
            self.assertEqual((body["data"], body["page"]["has_more"]), ([], True))
            # A state that this list never shows needs no scan.
            _, _, body = self.call("GET", "/recommendations", query="state=accepted")
            self.assertEqual((body["data"], body["page"]["has_more"]), ([], False))
        self.with_app(check)

    def test_a_missing_grant_is_reported_as_a_fault_and_a_guard_is_not(self):
        """D24: both answer 403 and are audited, but only the fault raises an alert."""
        def check():
            self.draft()
            body = {"mode": "no_feedback_evidence"}

            def link():
                self.problem((403, "forbidden"), self.call("POST", self.path + "/feedback-evidence", body, if_match='"1"'))
            self.admin("""CREATE FUNCTION decision.synthetic_guard() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic guard' USING ERRCODE = '42501'; END $$""")
            self.addCleanup(self.admin, "DROP FUNCTION IF EXISTS decision.synthetic_guard() CASCADE")
            self.admin("CREATE TRIGGER synthetic_guard BEFORE INSERT ON decision.recommendation_evidence "
                       "FOR EACH ROW EXECUTE FUNCTION decision.synthetic_guard()")
            with self.assertNoLogs("qisha.modules.m02.refusal", "ERROR"):
                link()
            self.admin("DROP FUNCTION decision.synthetic_guard() CASCADE")
            grant = "EXECUTE ON FUNCTION app.m08_link_no_feedback(text,text,uuid,text)"
            self.addCleanup(self.admin, f"GRANT {grant} TO qisha_app")
            self.admin(f"REVOKE {grant} FROM qisha_app")
            with self.assertLogs("qisha.modules.m02.refusal", "ERROR") as fault:
                link()
            self.assertEqual(fault.output, ["ERROR:qisha.modules.m02.refusal:"
                                            "qisha.storage.permission_fault resource=R16 action=C"])
            self.admin(f"GRANT {grant} TO qisha_app")
            # A row that a policy refuses is a fault as well.
            self.admin("CREATE POLICY synthetic_refusal ON decision.recommendation_evidence AS RESTRICTIVE FOR INSERT "
                       "TO qisha_f05_03_owner WITH CHECK (false)")
            self.addCleanup(self.admin, "DROP POLICY IF EXISTS synthetic_refusal ON decision.recommendation_evidence")
            with self.assertLogs("qisha.modules.m02.refusal", "ERROR"):
                link()
            self.admin("DROP POLICY synthetic_refusal ON decision.recommendation_evidence")
            self.link()
        self.with_app(check)


if __name__ == "__main__":
    unittest.main()
