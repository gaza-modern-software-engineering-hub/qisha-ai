"""API-M-01 on migration 067: an M&E officer requests a run over committed observations."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import test_s1_bl_027_passport_postgres as passport
import test_s2_bl_014_corrections_postgres as corrections

# Its helpers only: a test class named here would run again in this module.
Corrections = SimpleNamespace(**vars(corrections.CorrectionPostgresTests))
RUNS = "/calculation-runs"


@unittest.skipUnless(corrections.ENABLED, "requires the guarded follow-up profile")
class RunRequestPostgresTests(passport.PassportFixture, unittest.TestCase):
    for name in ("admin", "seed_identities", "staff", "call", "problem", "record", "request", "decide", "next_officer",
                 "corrected", "count", "open", "only_own_jobs", "claim", "verified"):
        locals()[name] = getattr(Corrections, name)
    del name

    def with_app(self, check, *, saved=False, **options):
        """Offer the committed batch of the first group; its run is removed unless saved is true."""
        def ready():
            from qisha.composition import create_app, create_postgres_results_app, create_postgres_runs_app
            bindings = {"open_application": self.application, "session_policy": self.client.session_policy}
            runs, results = create_postgres_runs_app(**bindings), create_postgres_results_app(**bindings)
            corrected = self.app
            mounted = create_app(sessions=mock.Mock(policy=self.client.session_policy), runs_app=runs, results_app=results,
                                 allowed_origins=self.client.session_policy.allowed_origins)
            self.app = lambda env, start: (mounted if RUNS in env["PATH_INFO"] else corrected)(env, start)
            (self.batch, self.destination), = self.query("""SELECT b.id::text,b.destination FROM "import".import_batch b
                JOIN measure.calculation_run r ON (r.tenant_id,r.batch_id)=(b.tenant_id,b.id) WHERE r.id=%s""", self.run_id)
            if not saved:
                with self.fixture.connect() as db, db.transaction():
                    db.execute("SET LOCAL session_replication_role = replica")
                    db.execute("DELETE FROM measure.calculation_run WHERE id=%s", (self.run_id,))
            versions, scope = self.destination["versions"], self.destination["scope"]
            occurrences = self.destination["validation"]["occurrences"]
            self.body = {
                "kind": "cohort_skill" if "skill-maps" in versions else "cohort_indicator",
                "scope": {key: scope[key] for key in ("program_id", "cohort_id", "group_id")},
                "version_set": {
                    "roster_version_id": scope["roster_version_id"],
                    "pre_instrument_version_id": versions["instruments"]["id"],
                    "post_instrument_version_id": versions["instruments"]["id"],
                    "pre_occurrence_id": occurrences["pre"], "post_occurrence_id": occurrences["post"],
                    "attempt_policy_version_id": versions["attempt-policies"]["id"],
                    **({"map_version_id": versions["skill-maps"]["id"], "target_version_id": versions["targets"]["id"]}
                       if "skill-maps" in versions else {})}}
            check()
        Corrections.with_app(self, ready, **options)

    def jobs(self):
        return self.query("SELECT id::text,state,type FROM core.job WHERE tenant_id=%s "
                          "AND type LIKE 'calc.%%' ORDER BY run_after,id", self.tenant)

    work = Corrections.work

    def ask(self, body=None, *, session=None, key=None, **options):
        return self.call("POST", RUNS, body or self.body, session=session or self.me,
                         idempotency_key=key or str(uuid4()), **options)

    def changed(self, **versions):
        found = {**self.body["version_set"], **versions}
        return {**self.body, "version_set": {key: value for key, value in found.items() if value is not None}}

    def runs(self):
        return self.count("measure.calculation_run", f"batch_id='{self.batch}'")

    def audits(self, event):
        return self.query("SELECT outcome,reason_code FROM audit.audit_event WHERE tenant_id=%s AND action=%s "
                          "AND event_type=CASE action WHEN 'calc.run_rejected' THEN action ELSE event_type END "
                          "ORDER BY occurred_at", self.tenant, event)

    def test_a_requested_run_is_queued_computed_and_verified(self):
        def check():
            key = str(uuid4())
            status, headers, made = self.ask(key=key)
            self.assertEqual((status, made), (202, {"state": "operation_status", "id": made["id"],
                                                    "execution_state": "queued"}))
            self.assertNotIn("idempotent-replayed", headers)
            self.assertEqual((self.runs(), len(self.jobs())), (0, 1))
            status, headers, again = self.ask(key=key)
            self.assertEqual((status, again, headers.get("idempotent-replayed")), (202, made, "true"))
            self.problem((409, "idempotency_key_reused"), self.ask(self.changed(map_version_id=str(uuid4())), key=key))
            # Another request for the same inputs joins the run that is waiting.
            self.assertEqual(self.ask()[2], made)
            self.assertEqual(len(self.jobs()), 1)
            path = f"{RUNS}/{made['id']}"
            self.assertEqual(self.call("GET", path, session=self.me)[::2], (200, made))
            # The status belongs to the requester.
            self.problem((404, "not_found"), self.call("GET", path, session=self.staff("MEOfficer", "me")))
            self.work()
            self.assertEqual(self.query("SELECT id::text FROM measure.calculation_run WHERE batch_id=%s", self.batch),
                             [(made["id"],)])
            self.assertEqual(self.verified(made["id"])["K"], 6)
            self.assertEqual(self.call("GET", path, session=self.me)[::2], (200, {"state": "withheld"}))
            # Identical inputs with a current run give the existing run.
            for used in (key, str(uuid4())):
                self.assertEqual(self.ask(key=used)[::2], (200, {"state": "withheld"}))
            self.assertEqual((self.runs(), len(self.jobs())), (1, 1))
            self.assertEqual([row for row in self.audits("calc.run_requested") if row[0] == "succeeded"],
                             [("succeeded", "requested"), ("succeeded", "joined"), ("succeeded", "existing")])
            self.assertEqual(self.audits("calc.run_succeeded"), [("succeeded", "requested")])
        self.with_app(check)

    def test_raw_units_give_an_indicator_run(self):
        def check():
            self.problem((422, "validation_failed"), self.ask({**self.body, "kind": "cohort_skill"}))
            status, _, made = self.ask()
            self.assertEqual(status, 202, made)
            self.work()
            self.assertEqual(self.verified(made["id"])["status"], "RAW_UNITS_ONLY")
        self.with_app(check, raw_only=True, evidence={0: [("10", "13")] * 6, 1: [("10", "13")] * 6})

    def test_authority_and_every_gate_refuse_without_a_run(self):
        def check():
            for role, duty in (("TrainingManager", "manager"), ("Trainer", "trainer"), ("ExpertApprover", "reviewer")):
                self.problem((403, "forbidden"), self.ask(session=self.staff(
                    role, duty, group=None if duty == "reviewer" else self.body["scope"]["group_id"])))
            self.problem((401, "unauthenticated"), self.call("POST", RUNS, self.body, session=None, idempotency_key="x"))
            self.problem((403, "csrf_rejected"), self.ask(csrf=False))
            self.problem((422, "validation_failed"), self.call("POST", RUNS, self.body, session=self.me))
            # The scope is authorized before anything about the versions is compared.
            for name in ("program_id", "cohort_id", "group_id"):
                other = {**self.body, "scope": {**self.body["scope"], name: str(uuid4())}}
                self.problem((404, "not_found"), self.ask(other))
            for wrong in ({**self.body, "weights": []}, self.changed(coverage_threshold=1),
                          {**self.body, "scope": {**self.body["scope"], "items": []}}):
                self.problem((422, "unauthorized_override"), self.ask(wrong))
            for name in self.body["version_set"]:
                self.problem((422, "validation_failed"), self.ask(self.changed(**{name: str(uuid4())})))
                self.problem((422, "validation_failed"), self.ask(self.changed(**{name: None})))
            for name in ("cohort_id", "group_id"):
                scope = {key: value for key, value in self.body["scope"].items() if key != name}
                self.problem((422, "validation_failed"), self.ask({**self.body, "scope": scope}))
            self.problem((422, "validation_failed"), self.ask({**self.body, "kind": "aggregate"}))
            # A batch that is not committed is never read.
            with self.fixture.connect() as db, db.transaction():
                db.execute("SET LOCAL session_replication_role = replica")
                db.execute("""UPDATE "import".import_batch SET state='validated' WHERE id=%s""", (self.batch,))
            self.problem((422, "validation_failed"), self.ask())
            self.assertEqual((self.runs(), self.jobs()), (0, []))
            self.assertIn(("denied", "scope_denied"), self.audits("calc.run_requested"))
            self.assertIn(("denied", "committed_source_unavailable"), self.audits("calc.run_rejected"))
        self.with_app(check)

    def test_two_sources_for_one_version_set_are_ambiguous(self):
        """Both imports name the same occurrences, so the versions do not identify the observations."""
        from datetime import UTC, datetime, timedelta

        def check():
            self.problem((422, "validation_failed"), self.ask())
            self.assertIn(("denied", "ambiguous_committed_source"), self.audits("calc.run_rejected"))
        self.with_app(check, later_run=datetime.now(UTC) + timedelta(days=3))

    def test_concurrent_requests_make_one_run(self):
        def check():
            with ThreadPoolExecutor(4) as pool:
                answers = list(pool.map(lambda _: self.ask(), range(4)))
            self.assertEqual({(status, body["id"]) for status, _, body in answers}, {(202, answers[0][2]["id"])})
            self.assertEqual(len(self.jobs()), 1)
        self.with_app(check)

    def test_a_correction_during_the_calculation_is_not_missed(self):
        from qisha.modules.m06 import run

        def check():
            made = self.ask()[2]
            (record,), = self.query("""SELECT id::text FROM "import".source_record WHERE batch_id=%s
                AND cells->>'occasion'='post' ORDER BY row_locator LIMIT 1""", self.batch)
            compute, seen = run.compute_run, []

            def interrupted(inputs):
                if not seen:
                    self.corrected(record, "95")
                seen.append(inputs["revision"])
                return compute(inputs)
            with mock.patch.object(run, "compute_run", interrupted):
                self.work()
            self.assertEqual(seen, [0, 1])
            self.assertEqual((self.runs(), self.count("measure.result_status_event")), (1, 0))
            self.assertEqual(self.count("measure.run_observation_version", f"run_id='{made['id']}'"), 1)
            self.assertEqual(self.verified(made["id"])["K"], 6)
        self.with_app(check)

    def test_a_failed_calculation_is_audited_and_can_be_requested_again(self):
        from qisha.modules.m06 import run

        def check():
            made = self.ask()[2]
            with mock.patch.object(run, "compute_run", side_effect=ValueError("synthetic")):
                self.work()
            self.assertEqual([state for _, state, _ in self.jobs()], ["failed"])
            self.assertEqual(self.audits("calc.run_failed"), [("failed", "non_retryable")])
            self.assertEqual(self.call("GET", f"{RUNS}/{made['id']}", session=self.me)[::2], (200, {"state": "withheld"}))
            status, _, again = self.ask()
            self.assertEqual(status, 202)
            self.assertNotEqual(again["id"], made["id"])
            self.work()
            self.assertEqual(self.verified(again["id"])["K"], 6)
        self.with_app(check)

    def test_a_request_restarts_a_recomputation_that_has_stopped(self):
        """The way out for runs that stayed stale after the last bounded retry."""
        def check():
            self.corrected(self.record()[0], "95")
            self.assertEqual(self.ask()[2], {"state": "operation_status", "id": self.run_id, "execution_state": "queued"})
            self.assertEqual(len(self.jobs()), 1)  # The job of the correction is still waiting.
            for _ in range(3):
                job, _ = self.claim()
                self.change("UPDATE core.job SET attempts=max_attempts-1,lease_expires_at=clock_timestamp()"
                            "-interval '1 second' WHERE id=%s", job)
                with self.open("qisha_dispatcher") as db:
                    self.assertEqual(db.execute("SELECT outcome FROM app.reap_expired_job(%s,%s)", (self.tenant, job)).fetchone()[0], "dead")
            self.assertEqual([state for _, state, _ in self.jobs()], ["dead"] * 3)
            status, _, made = self.ask()
            self.assertEqual((status, made["id"], made["execution_state"]), (202, self.run_id, "queued"))
            self.work()
            self.assertEqual(self.count("measure.run_successor"), 1)
            self.assertEqual(self.ask()[::2], (200, {"state": "withheld"}))
        self.with_app(check, saved=True)

    def test_tables_and_functions_are_closed(self):
        import psycopg

        def check():
            self.ask()
            for role in ("qisha_app", "qisha_worker"):
                for statement in ("SELECT * FROM measure.run_request", "SELECT app.m06_run_inputs()"):
                    with self.subTest(role=role, statement=statement), self.open(role) as db:
                        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                            db.execute(statement)
            with self.assertRaises(psycopg.Error):
                self.change("UPDATE measure.run_request SET actor_role='x'")
        self.with_app(check)


if __name__ == "__main__":
    unittest.main()
