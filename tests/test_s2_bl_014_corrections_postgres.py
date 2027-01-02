"""Corrections of committed records as mounted by create_app (migrations 062 to 065).

Runs come from the real producer: approved definitions, leased import worker, committed run. The
recompute job runs through the dispatcher and worker logins. Staff identities and the reason
catalogue are deployment data without a route, so the tests insert them.
"""
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import mock
from uuid import UUID, uuid4

import test_s1_bl_027_aggregate_command_postgres as producer
import test_s1_bl_027_passport_postgres as passport
import test_s1_bl_027_report_export_postgres as exports
import test_s2_bl_010_decisions_http_postgres as loop

ENABLED = os.getenv("QISHA_BL010_PG") == "1" and os.getenv("QISHA_BL025_POSTGRES") == "1"
UNKNOWN = str(uuid4())
REASON = {"code": "synthetic"}
PAIRS = [("70", "90")] * 6


@unittest.skipUnless(ENABLED, "requires the guarded follow-up profile")
class CorrectionPostgresTests(passport.PassportFixture, unittest.TestCase):
    admin = loop.DecisionLoopHttpTests.admin
    seed_identities = loop.DecisionLoopHttpTests.seed_identities
    seed_rule = loop.DecisionLoopHttpTests.seed_rule
    _authority = exports.ReportExportPostgresTests._authority
    _decide, _grant = exports.ReportExportPostgresTests._decide, exports.ReportExportPostgresTests._grant

    def with_app(self, check, *, evidence=None, catalogue=True, later_run=None, raw_only=False):
        def run(client, me, application, requests):
            from qisha.composition import (
                create_app, create_postgres_corrections_app, create_postgres_decisions_app,
                create_postgres_exports_app, create_postgres_followups_app, create_postgres_reports_app)

            self.client, self.me, self.requests = client, me, requests
            self.run_id = str(requests[0]["run_id"])
            self.use(client.fixture)
            self.seed_identities()
            bindings = {"open_application": application, "session_policy": client.session_policy}
            self.origin = next(iter(client.session_policy.allowed_origins))
            self.app = create_app(
                sessions=SimpleNamespace(policy=client.session_policy),
                corrections_app=create_postgres_corrections_app(**bindings),
                decisions_app=create_postgres_decisions_app(**bindings),
                followups_app=create_postgres_followups_app(**bindings),
                reports_app=create_postgres_reports_app(**bindings),
                exports_app=create_postgres_exports_app(**bindings),
                allowed_origins=client.session_policy.allowed_origins)
            if catalogue:
                for operation in ("API-I-14", "API-I-17", "API-I-18"):
                    self.admin('INSERT INTO "import".correction_reason_code VALUES (%s,%s,%s,%s,%s,%s)',
                               self.tenant, operation, "synthetic", "test", "1", "test")
            self.trainer, self.officer = self.staff("Trainer", "trainer"), self.staff("MEOfficer", "me")
            check()

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=raw_only, after_sources=run, evidence=evidence or {0: PAIRS, 1: PAIRS}, later_run=later_run)

    def staff(self, role, duty, *, person=None, bound=True, step_up=True, group=None, cohort=True):
        """A signed-in staff account with its own duty and, unless told otherwise, its own person."""
        actor = self.session(role, program=self.program, cohort=self.client.cohort_id)
        self.change("UPDATE core.session SET step_up_expires_at=CASE WHEN %s THEN clock_timestamp()"
                    "+interval '3 minutes' END WHERE user_id=%s", step_up, actor.user)
        if cohort or group:
            self.change("""INSERT INTO core.staff_assignment
                    (tenant_id,id,user_id,program_id,cohort_id,group_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,%s,%s,tstzrange(clock_timestamp()-interval '1 minute',NULL))""",
                        self.tenant, uuid4(), actor.user, self.program, self.client.cohort_id, group, duty)
        if bound:
            with self.fixture.connect() as db:
                self.bind(db)
                self.registry.change(db, actor.user, person or uuid4(), "bind" if person else "provision")
        return actor

    def call(self, method, path, body=None, *, session, csrf=True, raw=None, query="", **headers):
        data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
        environ = {"REQUEST_METHOD": method, "PATH_INFO": "/api/v1" + path, "HTTP_ORIGIN": self.origin,
                   "QUERY_STRING": query, "HTTP_SEC_FETCH_SITE": "same-origin", "wsgi.input": io.BytesIO(data),
                   "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
                   **{"HTTP_" + name.upper(): value for name, value in headers.items()}}
        if session is not None:
            proof = getattr(session, "proof", None) or session.identifier
            environ["HTTP_COOKIE"] = "__Host-qisha_session=" + proof
            if csrf:
                environ["HTTP_X_CSRF_TOKEN"] = getattr(session, "csrf", None) or session.csrf_token
        captured = {}
        answer = b"".join(self.app(environ, lambda status, sent: captured.update(
            status=int(status[:3]), headers={name.lower(): value for name, value in sent})))
        if captured["headers"]["content-type"].startswith("text/csv"):
            return captured["status"], captured["headers"], answer.decode()
        return captured["status"], captured["headers"], json.loads(answer)

    def problem(self, expected, answer):
        status, _, body = answer
        self.assertEqual((status, body.get("code")), expected, body)
        self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})

    def record(self, position=0, member=0, occasion="post"):
        """(source record, trainee) of one member in the producer's order."""
        rows = self.query("""SELECT s.id::text, t.id FROM "import".source_record s
            JOIN measure.calculation_run r ON (r.tenant_id,r.batch_id)=(s.tenant_id,s.batch_id)
            JOIN core.trainee_in_program t ON (t.tenant_id,t.program_id,t.pseudo_id)
                =(r.tenant_id,r.program_id,s.cells->>'trainee_pseudo_id')
            WHERE r.id=%s AND s.cells->>'occasion'=%s ORDER BY s.row_locator""",
                          self.requests[position]["run_id"], occasion)
        return rows[member]

    def request(self, record, value="95", *, field="raw_score", session=None, key=None, reason=REASON, **options):
        return self.call("POST", "/corrections", {
            "source_record_id": record, "field": field, "new_value": value, "reason": reason},
            session=session or self.trainer, idempotency_key=key or str(uuid4()), **options)

    def decide(self, correction, verb="approve", *, session=None, tag='"1"', reason=REASON, **options):
        if tag is not None:
            options["if_match"] = tag
        return self.call("POST", f"/corrections/{correction}/{verb}", {"reason": reason},
                         session=session or self.officer, **options)

    def next_officer(self):
        """An officer who has approved no correction yet: an approval is not independent of the next one."""
        used = self.query('SELECT 1 FROM "import".correction_decision WHERE decided_by=%s', self.officer.user)
        return self.staff("MEOfficer", "me") if used else self.officer

    def corrected(self, record, value="95", **options):
        status, _, made = self.request(record, value, **options)
        self.assertEqual(status, 201, made)
        status, _, approved = self.decide(made["id"], session=self.next_officer())
        self.assertEqual(status, 200, approved)
        return approved

    def count(self, table, where="true"):
        return self.query(f"SELECT count(*) FROM {table} WHERE tenant_id=%s AND {where}", self.tenant)[0][0]

    # The leased job, through the real logins.

    def open(self, user):
        import psycopg
        return psycopg.connect(host="127.0.0.1", port=self.fixture.port, dbname=passport_database(),
                               user=user, autocommit=True)

    def only_own_jobs(self):
        self.change("UPDATE core.job SET run_after=clock_timestamp()+CASE WHEN tenant_id=%s THEN "
                    "interval '0' ELSE interval '1 day' END WHERE state='ready'", self.tenant)

    def jobs(self):
        return self.query("SELECT id::text,state,attempts FROM core.job WHERE tenant_id=%s "
                          "AND type='calc.recompute_stale' ORDER BY run_after,id", self.tenant)

    def work(self, until=None, timeout=40):
        """Run the composed worker process until no recomputation is waiting."""
        from qisha.composition import run_import_worker

        def refuse(*_):
            raise AssertionError("no import job belongs to this test")
        until = until or (lambda: all(state not in ("ready", "leased") for _, state, _ in self.jobs()))
        self.only_own_jobs()
        stop, failures = Event(), []

        def process():
            try:
                run_import_worker(open_dispatcher=lambda: self.open("qisha_dispatcher"),
                                  open_worker=lambda: self.open("qisha_worker"),
                                  run_worker=refuse, worker_current=refuse, stop=stop, idle_seconds=0.1)
            except BaseException as error:
                failures.append(error)
        thread = Thread(target=process, daemon=True)
        thread.start()
        deadline = monotonic() + timeout
        try:
            while not until():
                self.assertEqual(failures, [])
                self.assertLess(monotonic(), deadline, self.jobs())
                sleep(0.1)
        finally:
            stop.set()
            thread.join(20)
        self.assertEqual(failures, [])

    def claim(self):
        self.only_own_jobs()
        proof = str(uuid4())
        with self.open("qisha_dispatcher") as db:
            job, _ = db.execute("SELECT job_id::text,heartbeat_seconds FROM app.claim_next_job(%s)",
                                (sha256(proof.encode()).digest(),)).fetchone()
        return job, proof

    def shown(self, actor):
        skill, = self.read(actor)["skills"]
        return {item.pop("dimension"): item for item in skill["dimensions"]}

    def verified(self, run):
        """The canonical R13 read, which compares a run with its committed source."""
        from qisha.modules.m02.ports import read_postgres_aggregate_inputs
        from qisha.modules.m06.ports import verify_persisted_result
        scope = {key: str(value) for key, value in self.requests[0].items()}
        wanted = {**scope, "run_id": run}
        with self.application(self.me.identifier) as db:
            return verify_persisted_result(wanted, read_postgres_aggregate_inputs(db, self.me.identifier, [wanted]))

    def test_a_correction_is_recorded_marks_dependents_and_is_recomputed(self):
        def check():
            record, trainee = self.record()
            actor = self.trainee(self.session("OrgAdmin"), trainee)
            self.assertEqual(self.shown(actor)["learning_improvement"]["value"]["exact"], "20")
            before = self.query("SELECT snapshot_payload,result_payload FROM measure.calculation_run WHERE id=%s",
                                self.run_id)
            source = self.query('SELECT cells FROM "import".source_record WHERE id=%s', record)

            key = str(uuid4())
            status, headers, made = self.request(record, key=key)
            self.assertEqual((status, made), (201, {
                "id": made["id"], "source_record_id": record, "field": "raw_score", "state": "requested",
                "requested_by": str(self.trainer.user), "stale_run_ids": [], "version": 1,
                "old_value": "90", "new_value": "95", "reason": REASON}))
            self.assertNotIn("idempotent-replayed", headers)
            status, headers, again = self.request(record, key=key)
            self.assertEqual((status, headers["idempotent-replayed"], again), (201, "true", made))
            self.problem((409, "idempotency_key_reused"), self.request(record, "96", key=key))
            # A request alone changes nothing.
            self.assertEqual(self.shown(actor)["learning_improvement"]["value"]["exact"], "20")

            status, headers, approved = self.decide(made["id"])
            self.assertEqual((status, headers["etag"], approved), (200, '"2"', {
                **made, "state": "approved", "approved_by": str(self.officer.user),
                "stale_run_ids": [self.run_id], "version": 2, "decision_reason": REASON}))
            self.problem((412, "precondition_failed"), self.decide(made["id"]))
            self.problem((409, "state_conflict"), self.decide(made["id"], tag='"2"'))
            self.assertEqual(self.query('SELECT cells FROM "import".source_record WHERE id=%s', record), source)
            self.assertEqual(self.query(
                "SELECT obs_version,supersedes_id,revision,correction_id::text,cells->>'raw_score',trainee_id "
                "FROM measure.observation_version WHERE tenant_id=%s", self.tenant),
                [(2, None, 1, made["id"], "95", trainee)])
            self.assertEqual(self.query("""SELECT status,provenance FROM "import".record_status_event e
                JOIN "import".source_record s USING (tenant_id,batch_id,row_locator) WHERE s.id=%s
                ORDER BY version DESC LIMIT 1""", record), [("corrected", "correction")])
            self.assertEqual(self.query("""SELECT event_type,actor_id,outcome,reason_code FROM audit.audit_event
                WHERE tenant_id=%s AND (event_type LIKE 'correction.%%' OR event_type LIKE 'calc.%%')
                  AND outcome='succeeded' ORDER BY occurred_at""", self.tenant), [
                ("correction.requested", str(self.trainer.user), "succeeded", "synthetic"),
                ("calc.marked_stale", str(self.officer.user), "succeeded", "source_corrected"),
                ("correction.approved", str(self.officer.user), "succeeded", "synthetic")])
            events = self.query("SELECT to_jsonb(e)::text FROM audit.audit_event e WHERE tenant_id=%s "
                                "AND resource_type='R11'", self.tenant)
            self.assertFalse([text for text, in events if '"95"' in text or '"90"' in text])

            for name in passport.DIMENSIONS[2:5]:
                item = self.shown(actor)[name]
                self.assertEqual((item["reason_code"], item["needs_re_review"], "value" in item),
                                 ("stale", True, False))
            with self.assertRaises(PermissionError):
                self.verified(self.run_id)

            self.work()
            self.assertEqual([state for _, state, _ in self.jobs()], ["succeeded"])
            (successor, differs, revision), = self.query(
                "SELECT successor_id::text,metrics_differ,revision FROM measure.run_successor WHERE run_id=%s",
                self.run_id)
            self.assertEqual((differs, revision), (True, 1))
            self.assertEqual(self.count("measure.run_observation_version", f"run_id='{successor}'"), 1)
            self.assertEqual(self.query("SELECT snapshot_payload,result_payload FROM measure.calculation_run "
                                        "WHERE id=%s", self.run_id), before)
            result = self.verified(successor)
            self.assertEqual(result["sum_post"] - 5 * 90, 95)
            with self.assertRaises(PermissionError):
                self.verified(self.run_id)
            item = self.shown(actor)["learning_improvement"]
            self.assertEqual((item["value"]["exact"], item["source_ref"], item["needs_re_review"]),
                             ("25", successor, True))
            # A classmate's own result did not change, and nothing about them is flagged.
            other = self.shown(self.trainee(self.session("OrgAdmin"), self.record(member=1)[1]))
            self.assertEqual((other["learning_improvement"]["value"]["exact"],
                              other["learning_improvement"]["needs_re_review"]), ("20", False))
        self.with_app(check)

    def test_versions_chain_and_an_equal_result_is_linked_as_equal(self):
        def check():
            record, _ = self.record()
            when = (datetime.now(timezone.utc) + timedelta(minutes=9)).replace(microsecond=0).isoformat()
            first = self.request(record, when, field="assessment_timestamp")[2]
            waiting = self.request(record, "80")[2]
            self.assertEqual(self.decide(first["id"])[0], 200)
            # The waiting request saw version 1, so its approval would silently rest on another record.
            self.officer = self.staff("MEOfficer", "me")
            self.problem((409, "state_conflict"), self.decide(waiting["id"]))
            self.work()
            (middle, differs), = self.query("SELECT successor_id::text,metrics_differ FROM measure.run_successor "
                                            "WHERE run_id=%s", self.run_id)
            self.assertIs(differs, False)
            self.assertEqual(self.decide(waiting["id"], "reject")[2]["state"], "rejected")
            second = self.corrected(record, "80")
            self.assertEqual(second["stale_run_ids"], [middle])
            self.work()
            rows = self.query("SELECT id,obs_version,supersedes_id,revision,cells->>'raw_score',"
                              "cells->>'assessment_timestamp' FROM measure.observation_version "
                              "WHERE tenant_id=%s ORDER BY obs_version", self.tenant)
            self.assertEqual([row[1:] for row in rows],
                             [(2, None, 1, "90", when), (3, rows[0][0], 2, "80", when)])
            (last, differs), = self.query("SELECT successor_id::text,metrics_differ FROM measure.run_successor "
                                          "WHERE run_id=%s", middle)
            self.assertIs(differs, True)
            self.assertEqual(self.verified(last)["sum_post"], 5 * 90 + 80)
        self.with_app(check)

    def test_nobody_decides_on_a_value_that_they_entered_or_approved(self):
        """SOD-02: an approved correction makes its requester and its approver parties to the next one."""
        def check():
            record, _ = self.record()
            author, other = self.staff("MEOfficer", "me"), self.staff("MEOfficer", "me")
            rejected = self.request(record, "85", session=other)[2]
            self.assertEqual(self.decide(rejected["id"], "reject", session=author)[0], 200)
            made = self.request(record, "95", session=author)[2]
            self.assertEqual(self.decide(made["id"])[0], 200)
            back = self.request(record, "90")[2]
            same_person = self.staff("MEOfficer", "me", person=self.person_of(author))
            for session in (author, self.officer, same_person):
                for verb in ("approve", "reject"):
                    with self.subTest(verb, actor=session.user):
                        self.problem((403, "separation_of_duties"), self.decide(back["id"], verb, session=session))
            self.assertIn(("correction.rejected", "separation_of_duties"), self.denials(author, "R11"))
            # Another record stays open to them, and a request that was rejected changed no value.
            self.assertEqual(self.decide(self.request(self.record(member=1)[0])[2]["id"], session=author)[0], 200)
            self.assertEqual(self.decide(back["id"], session=other)[0], 200)
        self.with_app(check)

    def test_every_refusal_is_audited_and_changes_nothing(self):
        def check():
            record, _ = self.record()
            manager, trainee = self.staff("TrainingManager", "manager"), self.session("Trainee", program=self.program)
            outside = self.staff("MEOfficer", "me", cohort=False)
            other_group = self.staff("Trainer", "trainer", cohort=False, group=self.fixture.other_group)
            for name, expected, answer, actor, reason in (
                    ("no session", (401, "unauthenticated"), self.request(record, session=SimpleNamespace(
                        proof="x" * 43, csrf="x")), None, None),
                    ("forged", (403, "csrf_rejected"), self.request(record, csrf=False), self.trainer, "csrf_rejected"),
                    ("manager", (403, "forbidden"), self.request(record, session=manager), manager, "no_rule"),
                    ("trainee", (403, "forbidden"), self.request(record, session=trainee), trainee, "no_rule"),
                    ("no duty", (404, "not_found"), self.request(record, session=outside), outside, "scope_denied"),
                    ("other group", (404, "not_found"), self.request(record, session=other_group), other_group,
                     "scope_denied"),
                    ("unknown", (404, "not_found"), self.request(UNKNOWN), self.trainer, "scope_denied"),
                    ("reason", (422, "validation_failed"), self.request(record, reason={"code": "other"}),
                     self.trainer, "reason_catalogue")):
                with self.subTest(name):
                    self.problem(expected, answer)
                    if actor is not None:
                        self.assertIn(("correction.requested", reason), self.denials(actor, "R11"))
            for field, value in (("raw_score", "101"), ("raw_score", "-1"), ("raw_score", "9,5"), ("raw_score", "90"),
                                 ("raw_score", ""), ("raw_score", "1e1"), ("assessment_timestamp", "2030-01-01"),
                                 ("assessment_timestamp", "2030-02-30T10:00:00Z"), ("occasion", "pre"),
                                 ("trainee_pseudo_id", "L2-PSEUDO-x"), ("attempt_seq", "2"), ("salary", "1")):
                with self.subTest(field=field, value=value):
                    self.problem((422, "validation_failed"), self.request(record, value, field=field))
            self.assertEqual({row[0] for row in self.query(
                "SELECT reference FROM audit.audit_event WHERE tenant_id=%s AND actor_id=%s AND outcome='denied' "
                "AND action='correction.requested' AND reason_code IN ('reason_catalogue','validation_failed')",
                self.tenant, str(self.trainer.user))}, {record})
            self.problem((422, "validation_failed"), self.request(record, reason={"code": "synthetic", "x": 1}))
            self.problem((400, "malformed_request"), self.call(
                "POST", "/corrections", raw=b'{"field":1,"field":2}', session=self.trainer, idempotency_key="k"))
            self.assertEqual(self.count('"import".correction'), 0)

            made = self.request(record)[2]
            own = self.request(self.record(member=1)[0], session=self.officer)[2]
            alias = self.staff("MEOfficer", "me", person=self.person_of(self.trainer))
            unbound = self.staff("MEOfficer", "me", bound=False)
            plain = self.staff("MEOfficer", "me", step_up=False)
            expert = self.staff("ExpertApprover", "reviewer")
            for name, expected, correction, options, reason in (
                    ("requester", (403, "separation_of_duties"), own, {}, "separation_of_duties"),
                    ("performer", (403, "separation_of_duties"), made, {"session": self.me}, None),
                    ("same person", (403, "separation_of_duties"), made, {"session": alias}, "separation_of_duties"),
                    ("no person", (403, "forbidden"), made, {"session": unbound}, "identity_unverified"),
                    ("no step-up", (403, "reauth_required"), made, {"session": plain}, "reauth_required"),
                    ("trainer", (403, "forbidden"), made, {"session": self.trainer}, "no_rule"),
                    ("no impact", (403, "forbidden"), made, {"session": expert}, "no_rule"),
                    ("scope", (404, "not_found"), made, {"session": outside}, "scope_denied"),
                    ("forged", (403, "csrf_rejected"), made, {"csrf": False}, "csrf_rejected"),
                    ("no tag", (428, "precondition_required"), made, {"tag": None}, "precondition_required"),
                    ("old tag", (412, "precondition_failed"), made, {"tag": '"2"'}, "precondition_failed"),
                    ("reason", (422, "validation_failed"), made, {"reason": {"code": "other"}}, "reason_catalogue")):
                with self.subTest(name):
                    self.problem(expected, self.decide(correction["id"], **options))
                    if reason:
                        self.assertIn(("correction.approved", reason),
                                      self.denials(options.get("session", self.officer), "R11"))
            self.problem((404, "not_found"), self.decide(UNKNOWN))
            self.problem((404, "not_found"), self.decide("x"))
            for table in ('"import".correction_decision', "measure.observation_version", "measure.result_status_event",
                          "measure.recompute_request"):
                self.assertEqual(self.count(table), 0, table)
            # A foreign tenant sees nothing, whichever identifier it names.
            self.tenants[self.officer.proof] = self.fixture.foreign
            with self.application(self.officer.proof) as db:
                answer = db.execute("SELECT app.m05_read_correction(%s,%s)",
                                    (self.officer.proof, made["id"])).fetchone()[0]
            self.assertEqual(answer, {"refusal": "unauthenticated"})
        self.with_app(check)

    def person_of(self, actor):
        return self.query("SELECT person_id FROM int001_private.identity_staff_binding_event WHERE account_id=%s "
                          "ORDER BY revision DESC LIMIT 1", actor.user)[0][0]

    def test_reads_follow_the_role(self):
        def check():
            made = [self.request(self.record(member=n)[0])[2] for n in range(3)]
            self.decide(made[0]["id"], "reject")
            ordered = sorted(item["id"] for item in made)
            manager, other = self.staff("TrainingManager", "manager"), self.staff("Trainer", "trainer")
            expert = self.staff("ExpertApprover", "reviewer")
            listed = lambda who, query="": self.call("GET", "/corrections", session=who, query=query)
            status, _, page = listed(self.officer, "limit=2")
            self.assertEqual((status, [row["id"] for row in page["data"]], page["page"]),
                             (200, ordered[:2], {"next_cursor": ordered[1], "has_more": True}))
            status, headers, page = listed(self.officer)
            self.assertEqual(page["meta"], {"privacy_level": "L2", "synthetic": True,
                                            "request_id": headers["x-request-id"]})
            self.assertEqual([row["id"] for row in listed(self.officer, "limit=2&cursor=" + ordered[1])[2]["data"]],
                             ordered[2:])
            self.assertEqual([row["id"] for row in listed(self.officer, "state=rejected")[2]["data"]], [made[0]["id"]])
            self.assertEqual({tuple(sorted(row)) for row in listed(manager)[2]["data"]}, {("id", "state", "version")})
            self.assertEqual(len(listed(self.trainer)[2]["data"]), 3)
            self.assertEqual(listed(other)[2]["data"], [])
            self.problem((403, "forbidden"), listed(expert))
            self.problem((422, "validation_failed"), listed(self.officer, "state=x"))
            path = "/corrections/" + made[1]["id"]
            for who in (self.officer, self.trainer):
                status, headers, body = self.call("GET", path, session=who)
                self.assertEqual((status, headers["etag"], headers["cache-control"], body),
                                 (200, '"1"', "no-store", made[1]))
            self.problem((404, "not_found"), self.call("GET", path, session=other))
            self.problem((403, "forbidden"), self.call("GET", path, session=manager))
        self.with_app(check)

    def test_writes_stay_unavailable_without_an_approved_reason_catalogue(self):
        def check():
            self.problem((503, "unavailable"), self.request(self.record()[0]))
            self.assertEqual(self.count('"import".correction'), 0)
            self.assertIn(("correction.requested", "reason_catalogue"), self.denials(self.trainer, "R11"))
        self.with_app(check, catalogue=False)

    def expert_switch(self, on):
        self.admin('CREATE OR REPLACE FUNCTION "import".correction_expert_decides() RETURNS boolean LANGUAGE sql '
                   "IMMUTABLE SET search_path=pg_catalog AS 'SELECT %s'" % ("true" if on else "false"))

    def test_a_competency_decision_needs_the_expert_and_is_flagged(self):
        def check():
            record, trainee = self.record()
            decision = uuid4()
            skill, = self.query("""SELECT (b.destination#>>'{versions,skills,id}')::uuid FROM "import".import_batch b
                JOIN measure.calculation_run r ON (r.tenant_id,r.batch_id)=(b.tenant_id,b.id) WHERE r.id=%s""",
                                self.run_id)[0]
            with self.fixture.connect() as db:
                # Only the fields that these functions read are meaningful here.
                db.execute("SET LOCAL session_replication_role=replica")
                db.execute("""INSERT INTO competency.decision (tenant_id,id,program_id,cohort_id,membership_id,trainee_id,
                        skill_id,rubric_id,rubric_sha256,rubric_content,occurrence_id,decision,reason_code,outcome,
                        ratings,ratings_sha256,decided_by,decided_by_person,decided_at,synthetic)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'x','{}',%s,'reviewed_met','x','{}','[]','x',%s,%s,
                        clock_timestamp(),true)""",
                           (self.tenant, decision, self.program, self.client.cohort_id, uuid4(), trainee, skill,
                            skill, skill, uuid4(), uuid4()))

            def flagged():
                with self.fixture.connect() as db:
                    self.bind(db)
                    db.execute("SET LOCAL ROLE qisha_f05_03_owner")
                    return db.execute("SELECT competency.needs_re_review(%s,%s)", (self.tenant, decision)).fetchone()[0]
            before = self.query("SELECT to_jsonb(d) FROM competency.decision d WHERE id=%s", decision)
            made = self.request(record)[2]
            self.assertIs(flagged(), False)
            self.problem((403, "forbidden"), self.decide(made["id"]))
            self.assertIn(("correction.approved", "competency_impact"), self.denials(self.officer, "R11"))
            # No reference lets an Expert read a correction, so nobody approves this one blind.
            expert, path = self.staff("ExpertApprover", "reviewer"), "/corrections/" + made["id"]
            self.problem((403, "forbidden"), self.decide(made["id"], session=expert))
            self.assertIn(("correction.approved", "expert_read_undecided"), self.denials(expert, "R11"))
            self.problem((403, "forbidden"), self.call("GET", path, session=expert))
            self.assertEqual(self.count("measure.observation_version"), 0)

            # Prepared for that decision: an independent Expert reads and decides what awaits them.
            self.expert_switch(True)
            self.addCleanup(self.expert_switch, False)
            plain = self.request(self.record(member=1)[0])[2]
            self.problem((404, "not_found"), self.call("GET", "/corrections/" + plain["id"], session=expert))
            self.assertEqual(self.call("GET", path, session=expert)[2]["new_value"], "95")
            for duty in ("trainer", "assessor"):
                account = self.staff("Trainer", duty)
                person = self.person_of(account)
                if duty == "assessor":
                    with self.fixture.connect() as db:
                        db.execute("SET LOCAL session_replication_role=replica")
                        db.execute("""INSERT INTO competency.assessor_score SELECT (jsonb_populate_record(
                            NULL::competency.assessor_score, %s::jsonb)).*""", (json.dumps({
                                **{name: str(uuid4()) for name in ("id", "roster_id", "membership_id", "rubric_id",
                                                                   "instrument_id", "occurrence_id")},
                                "tenant_id": str(self.tenant), "program_id": str(self.program),
                                "cohort_id": str(self.client.cohort_id), "trainee_id": str(trainee),
                                "skill_id": str(skill), "rubric_sha256": "x", "indicator_code": "x", "value": "1",
                                "assessor_id": str(account.user), "person_id": str(person), "synthetic": True,
                                "recorded_at": "2026-01-01T00:00:00Z"}),))
                related = self.staff("ExpertApprover", "reviewer", person=person)
                officer = self.staff("MEOfficer", "me", person=person)
                with self.subTest(duty):
                    self.problem((403, "separation_of_duties"), self.decide(made["id"], "reject", session=officer))
                    self.problem((403, "separation_of_duties"), self.decide(made["id"], session=related))
                    self.assertIn(("correction.approved", "separation_of_duties"), self.denials(related, "R11"))
            self.assertEqual(self.count("measure.observation_version"), 0)
            status, _, approved = self.decide(made["id"], session=expert)
            self.assertEqual((status, approved["state"]), (200, "approved"), approved)
            self.problem((404, "not_found"), self.call("GET", path, session=expert))
            self.assertIs(flagged(), True)
            self.assertEqual(self.query("SELECT to_jsonb(d) FROM competency.decision d WHERE id=%s", decision), before)
            # A classmate without a decision stays with the M&E officer.
            self.corrected(self.record(member=1)[0])
        self.with_app(check)

    def test_drafts_reports_and_follow_ups_refuse_the_corrected_baseline(self):
        measured = datetime.now(timezone.utc) + timedelta(days=3)

        def check():
            from qisha.modules.m11.ports import create_result_release_service
            self.assertEqual(create_result_release_service(open_application=self.application).metrics(
                self.me.identifier, self.run_id)["state"], "available")
            generate = lambda: self.call("POST", "/recommendation-generations", {
                "run_id": self.run_id, "rule_version_ids": [rule]}, session=self.me, idempotency_key=str(uuid4()))
            rule = self.seed_rule("R1", loop.LOW)
            self.assertEqual(generate()[0], 202)
            draft = str(UUID(self.query("SELECT id FROM decision.recommendation WHERE tenant_id=%s AND state='draft'",
                                        self.tenant)[0][0]))
            read = lambda: self.call("GET", "/recommendations/" + draft, session=self.me)
            self.assertEqual(read()[0], 200)
            state = lambda run: self.query("SELECT EXISTS (SELECT FROM measure.result_status_event WHERE run_id=%s)", run)
            approved = self.corrected(self.record()[0], "61")
            self.assertEqual(approved["stale_run_ids"], [self.run_id])
            self.problem((404, "not_found"), read())
            self.problem((409, "state_conflict"), generate())
            # The later measurement comes from another batch and is not touched.
            self.assertEqual((state(self.run_id), state(self.requests[1]["run_id"])), ([(True,)], [(False,)]))
            with self.assertRaisesRegex(PermissionError, "result_unavailable"):
                create_result_release_service(open_application=self.application).metrics(
                    self.me.identifier, self.run_id)
            self.work()
            # The changed result reopens the draft without its figures or text (migration 066).
            status, _, body = read()
            self.assertEqual((status, body["state"]), (200, "needs_re_review"))
            self.assertFalse(body.keys() & {"evidence", "draft_text"}, body)
        self.with_app(check, evidence={0: loop.MIXED, 1: loop.MIXED}, later_run=measured)

    def test_only_the_live_lease_publishes_and_a_dead_job_is_retried_within_a_bound(self):
        from qisha.modules.m06.ports import perform_recompute
        import psycopg

        def expire(job):
            self.change("UPDATE core.job SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s", job)

        def reap(job):
            with self.open("qisha_dispatcher") as db:
                return db.execute("SELECT outcome FROM app.reap_expired_job(%s,%s)", (self.tenant, job)).fetchone()[0]

        def published():
            return self.count("measure.run_successor"), self.count("measure.calculation_run", f"batch_id='{batch}'")

        def outcomes():
            return self.query("SELECT event_type,outcome,reason_code FROM audit.audit_event WHERE tenant_id=%s AND "
                              "event_type IN ('calc.run_failed','calc.run_requested') ORDER BY occurred_at", self.tenant)

        def check():
            nonlocal batch
            batch, = self.query("SELECT batch_id FROM measure.calculation_run WHERE id=%s", self.run_id)[0]
            self.corrected(self.record()[0])
            job, proof = self.claim()
            with self.open("qisha_worker") as db:
                db.execute("BEGIN")
                db.execute("SELECT app.bind_worker_lease(%s)", (proof,))
                inputs = db.execute("SELECT app.m06_recompute_inputs()").fetchone()[0]
                from qisha.modules.m06.recompute import recompute
                made = recompute(inputs)
                tampered = json.loads(json.dumps(made))
                payload = tampered[0]["snapshot_payload"].replace('"S1-BL-026/3"', '"S1-BL-026/2"')
                tampered[0].update(snapshot_payload=payload, manifest_sha256=sha256(payload.encode()).hexdigest())
                for forged in ([], tampered, made * 2):
                    with self.assertRaises(psycopg.Error), db.transaction():
                        db.execute("SELECT app.m06_finish_recompute(%s,%s::jsonb)",
                                   (inputs["revision"], json.dumps(forged)))
                self.assertEqual(db.execute("SELECT app.m06_finish_recompute(%s,%s::jsonb)",
                                            (inputs["revision"], json.dumps(made))).fetchone()[0], "recomputed")
                expire_error = None
                with self.fixture.connect() as admin:
                    # The row is locked by the completing worker; let the short lease run out instead.
                    remaining, = admin.execute("SELECT extract(epoch FROM lease_expires_at-clock_timestamp())"
                                               "::float FROM core.job WHERE id=%s", (job,)).fetchone()
                sleep(max(0, remaining) + 0.3)
                try:
                    db.execute("COMMIT")
                except psycopg.Error as error:
                    expire_error = error.sqlstate
                self.assertEqual(expire_error, "42501")
            self.assertEqual(published(), (0, 1))
            self.assertEqual(reap(job), "ready")
            # Two more lost leases reach the bound.
            for outcome in ("ready", "dead"):
                self.assertEqual(self.claim()[0], job)
                expire(job)
                self.assertEqual(reap(job), outcome)
            actor = self.trainee(self.session("OrgAdmin"), self.record()[1])
            self.assertEqual(self.shown(actor)["learning_improvement"]["reason_code"], "stale")
            # The dead job stays dead; one later job replaces it, and both facts are audited.
            self.assertEqual((published(), [state for _, state, _ in self.jobs()]), ((0, 1), ["dead", "ready"]))
            self.assertEqual(self.query("SELECT run_after > clock_timestamp()+interval '10 minutes' FROM core.job "
                                        "WHERE tenant_id=%s AND state='ready'", self.tenant), [(True,)])
            self.assertEqual(outcomes(), [("calc.run_failed", "failed", "lease_expired"),
                                          ("calc.run_requested", "succeeded", "recompute_retry")])
            retry, proof = self.claim()
            self.assertNotEqual(retry, job)
            with self.open("qisha_worker") as db:
                self.assertEqual(perform_recompute(db, proof, retry), "recomputed")
            self.assertEqual(published(), (1, 2))
            self.assertEqual(self.shown(actor)["learning_improvement"]["value"]["exact"], "25")
            # A second correction that always loses its lease stops after three jobs.
            self.corrected(self.record(member=1)[0], "85")
            for number in range(3):
                job, _ = self.claim()
                expire(job)
                self.assertEqual(reap(job), "ready")
                for outcome in ("ready", "dead"):
                    self.assertEqual(self.claim()[0], job)
                    expire(job)
                    self.assertEqual(reap(job), outcome)
            self.assertEqual(sorted(state for _, state, _ in self.jobs()), ["dead"] * 4 + ["succeeded"])
            self.assertEqual((len(outcomes()), outcomes()[-1]), (7, ("calc.run_failed", "failed", "lease_expired")))
            self.assertEqual(published(), (1, 2))
        batch = None
        self.with_app(check)

    def test_a_value_that_the_engine_rejects_fails_once_and_is_audited(self):
        def check():
            self.corrected(self.record()[0])
            with mock.patch("qisha.modules.m06.recompute.recompute", side_effect=ValueError("synthetic")):
                self.work()
            self.assertEqual([state for _, state, _ in self.jobs()], ["failed"])
            self.assertEqual(self.query("SELECT outcome,reason_code FROM audit.audit_event WHERE tenant_id=%s "
                                        "AND event_type='calc.run_failed'", self.tenant), [("failed", "non_retryable")])
            self.assertEqual(self.count("measure.run_successor"), 0)
        self.with_app(check)

    def test_a_run_computed_before_a_correction_cannot_be_saved_after_it(self):
        def check():
            from qisha.modules.m06.provenance import CalculationRun, _decode
            from qisha.modules.m06.provenance_postgres import save_run
            scope = {key: str(value) for key, value in self.requests[0].items() if key != "run_id"}
            (batch, payload), = self.query("SELECT batch_id::text,snapshot_payload FROM measure.calculation_run "
                                           "WHERE id=%s", self.run_id)
            early, late = (CalculationRun.create(snapshot=_decode(json.loads(payload))) for _ in range(2))
            with self.fixture.connect() as db, db.transaction():
                save_run(db, scope, batch, early)
            self.corrected(self.record()[0])
            with self.fixture.connect() as db, self.assertRaises(PermissionError), db.transaction():
                save_run(db, scope, batch, late)
            self.assertEqual(self.count("measure.calculation_run", f"id='{late.id}'"), 0)
        self.with_app(check)

    def test_releases_around_a_correction_never_isolate_the_corrected_trainee(self):
        """What a reader kept from the first release, beside everything released later."""
        def check():
            from qisha.modules.m11.ports import create_result_release_service
            service = create_result_release_service(open_application=self.application)
            fixture = self.client.fixture
            self.org_admin = SimpleNamespace(**dict(zip(
                ("identifier", "csrf_token", "starts"), fixture.org_admin_session())))
            self.admin("""INSERT INTO gov.independent_delegation(tenant_id,id,expert_id,delegated_by,scope_ref,
                    auth_epoch,validity,approval_ref,may_approve,may_revoke,program_id,cohort_id,
                    covers_descendants,institutional_evidence)
                VALUES(%s,%s,%s,%s,%s,1,tstzrange(clock_timestamp()-interval '1 minute',
                    clock_timestamp()+interval '10 minutes'),%s,true,true,%s,%s,true,%s)""",
                       self.tenant, uuid4(), self.client.identities["reviewer"].user_id, fixture.reviewer,
                       self.client.cohort_id, uuid4(), self.program, self.client.cohort_id, b"e" * 32)
            self.expert = self.client.step_up(self.client.sign_in("reviewer"))
            scope = {key: str(self.requests[0][key]) for key in ("program_id", "cohort_id", "group_id")}
            grant, reports = str(self._grant(scope)), []

            def published(run):
                """Every released cell through the metric read, the report and its export."""
                metrics = service.metrics(self.me.identifier, run)
                status, _, report = self.call("POST", "/reports", {"report_type": "cohort_summary", "scope": scope},
                                              session=self.me, idempotency_key=str(uuid4()))
                self.assertEqual((status, report["state"], report["context"]["run_ref"]), (201, "available", run), report)
                reports.append(report["id"])
                row, = report["rows"]
                shown = {**metrics["denominators"], **metrics["metrics"]}
                self.assertEqual({**row["denominators"], **row["metrics"]}, shown)
                status, _, content = self.call("POST", f"/reports/{report['id']}/exports",
                                               {"format": "csv", "grant_id": grant}, session=self.me)
                self.assertEqual(status, 200, content)
                return shown, content.splitlines()[2].split(",")

            def current():
                return self.query("""SELECT r.id::text FROM measure.calculation_run r WHERE r.tenant_id=%s
                    AND r.group_id=%s AND NOT EXISTS (SELECT FROM measure.result_status_event e
                        WHERE e.run_id=r.id)""", self.tenant, scope["group_id"])[0][0]

            first, exported = published(self.run_id)
            private = {"improvement_pp", "mean_post_pct", "mean_gap_pp"}
            self.assertEqual({first[name]["state"] for name in private | {"A", "attainment_pct"}}, {"available"})
            rule, withheld = self.seed_rule("R1", loop.LOW), {"state": "withheld"}
            for value, lost in (("61", private), ("90", private | {"A", "attainment_pct"})):
                with self.subTest(value):
                    self.corrected(self.record()[0], value)
                    self.work()
                    later, content = published(current())
                    self.assertEqual({name for name in private | {"A", "attainment_pct"} if later[name] == withheld}, lost)
                    for name, cell in later.items():
                        self.assertIn(cell, (first.get(name), withheld), name)
                    for was, cell in zip(exported, content, strict=True):
                        self.assertIn(cell.strip('"'), (was.strip('"'), "withheld"))
                    self.assertEqual(self.call("GET", "/reports/" + reports[-2], session=self.me)[::2],
                                     (200, withheld))
                    # A draft would quote the exact value, so there is none.
                    self.assertEqual(self.call("POST", "/recommendation-generations", {
                        "run_id": current(), "rule_version_ids": [rule]}, session=self.me,
                        idempotency_key=str(uuid4()))[0], 202)
                    self.assertEqual(self.call("GET", "/recommendations", session=self.me)[2]["data"], [])
            # The value of the first release again: the same evidence repeats that release and adds no number.
            self.corrected(self.record()[0], "60")
            self.work()
            self.assertEqual(published(current())[0], first)
        self.with_app(check, evidence={0: loop.MIXED, 1: PAIRS})

    def test_a_database_fault_is_audited_and_answers_unavailable(self):
        def check():
            record, _ = self.record()
            self.admin('ALTER TABLE "import".correction ADD CONSTRAINT synthetic_fault CHECK (new_value <> \'77\') NOT VALID')
            try:
                self.problem((503, "unavailable"), self.request(record, "77"))
            finally:
                self.admin('ALTER TABLE "import".correction DROP CONSTRAINT synthetic_fault')
            self.assertEqual(self.query("SELECT event_type,action,reason_code,reference,actor_id FROM audit.audit_event "
                                        "WHERE tenant_id=%s AND resource_type='R11' AND outcome='failed'", self.tenant),
                             [("correction.requested", "correction.requested", "storage_refused", record,
                               str(self.trainer.user))])
            self.assertEqual(self.count('"import".correction'), 0)
        self.with_app(check)

    def test_other_owner_functions_do_not_see_the_corrected_records(self):
        def check():
            self.corrected(self.record()[0])
            self.admin("""CREATE FUNCTION app.synthetic_probe() RETURNS bigint[] LANGUAGE sql SECURITY DEFINER
                SET search_path=pg_catalog AS 'SELECT ARRAY[(SELECT count(*) FROM "import".source_record),
                    (SELECT count(*) FROM measurement.observation),
                    (SELECT count(*) FROM "import".record_status_event)]'""")
            try:
                self.admin("ALTER FUNCTION app.synthetic_probe() OWNER TO qisha_f05_03_owner")
                self.admin("GRANT EXECUTE ON FUNCTION app.synthetic_probe() TO qisha_app")
                with self.application(self.officer.proof) as db:
                    self.assertEqual(db.execute("SELECT app.synthetic_probe()").fetchone()[0], [0, 0, 0])
            finally:
                self.admin("DROP FUNCTION app.synthetic_probe()")
            self.assertEqual(self.query("SELECT polcmd::text FROM pg_policy WHERE polname LIKE 'correction\\_status%%' "
                                        "ORDER BY 1"), [("a",), ("r",)])
        self.with_app(check)

    def test_a_job_that_a_later_correction_overtook_publishes_nothing(self):
        def check():
            from qisha.modules.m06.recompute import recompute
            self.corrected(self.record()[0])
            job, proof = self.claim()
            with self.open("qisha_worker") as db:
                with db.transaction():
                    db.execute("SELECT app.bind_worker_lease(%s)", (proof,))
                    inputs = db.execute("SELECT app.m06_recompute_inputs()").fetchone()[0]
                self.corrected(self.record(member=1)[0], "85")
                with db.transaction():
                    db.execute("SELECT app.bind_worker_lease(%s)", (proof,))
                    self.assertEqual(db.execute("SELECT app.m06_finish_recompute(%s,%s::jsonb)", (
                        inputs["revision"], json.dumps(recompute(inputs)))).fetchone()[0], "superseded")
            self.assertEqual(self.count("measure.run_successor"), 0)
            self.work()
            (successor,), = self.query("SELECT successor_id::text FROM measure.run_successor WHERE run_id=%s", self.run_id)
            self.assertEqual(self.verified(successor)["sum_post"], 4 * 90 + 95 + 85)
            self.assertEqual([state for _, state, _ in self.jobs()], ["succeeded"] * 2)
        self.with_app(check)

    def test_a_run_saved_during_an_approval_cannot_miss_the_correction(self):
        def check():
            made = self.request(self.record()[0])[2]
            batch, = self.query("SELECT batch_id FROM measure.calculation_run WHERE id=%s", self.run_id)[0]
            with ThreadPoolExecutor(1) as pool, self.fixture.connect() as db:
                db.execute("SELECT pg_advisory_xact_lock_shared(measure.batch_lock_key(%s))", (batch,))
                waiting = pool.submit(self.decide, made["id"])
                sleep(1)
                self.assertFalse(waiting.done())
                late = str(uuid4())
                db.execute("""INSERT INTO measure.calculation_run SELECT tenant_id,program_id,cohort_id,group_id,
                    roster_version_id,%s,batch_id,input_manifest_sha256,snapshot_payload,result_payload,clock_timestamp()
                    FROM measure.calculation_run WHERE id=%s""", (late, self.run_id))
                db.commit()
                status, _, approved = waiting.result(20)
            self.assertEqual((status, set(approved["stale_run_ids"])), (200, {late, self.run_id}))
            self.work()
            self.assertEqual(self.count("measure.run_successor"), 2)
        self.with_app(check)

    def test_a_raw_unit_run_is_recomputed_in_its_own_unit(self):
        def check():
            self.assertEqual(self.corrected(self.record()[0], "15")["stale_run_ids"], [self.run_id])
            self.work()
            (successor,), = self.query("SELECT successor_id::text FROM measure.run_successor WHERE run_id=%s", self.run_id)
            self.assertEqual(self.verified(successor)["raw_unit"], "seconds")
        self.with_app(check, evidence={0: [("10", "13")] * 6, 1: [("10", "11")] * 6}, raw_only=True)

    def test_storage_is_private_append_only_and_reached_only_through_functions(self):
        import psycopg

        def check():
            self.corrected(self.record()[0])
            tables = ('"import".correction', '"import".correction_decision', '"import".correction_reason_code',
                      '"import".batch_commit', '"import".batch_commit_member', "measure.observation_version",
                      "measure.recompute_request", "measure.run_successor", "measure.run_observation_version")
            for table in tables:
                with self.subTest(table):
                    self.assertEqual(self.query(
                        "SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE oid=%s::regclass", table),
                        [(True, True)])
                    for role in ("qisha_app", "qisha_worker", "qisha_dispatcher"):
                        self.assertEqual(self.query("SELECT has_table_privilege(%s,%s::regclass,"
                                                    "'SELECT,INSERT,UPDATE,DELETE')", role, table), [(False,)])
                    if self.count(table):
                        with self.assertRaises(psycopg.Error):
                            self.change(f"DELETE FROM {table}")
                    with self.fixture.connect() as db, self.assertRaisesRegex(psycopg.Error, "append-only"):
                        db.execute("SET ROLE qisha_f05_03_owner")
                        db.execute(f"TRUNCATE {table} CASCADE")
            functions = self.query("""SELECT p.oid::regprocedure::text,prosecdef,proconfig,
                    has_function_privilege('qisha_app',p.oid,'EXECUTE'),
                    has_function_privilege('qisha_worker',p.oid,'EXECUTE'),
                    has_function_privilege('qisha_dispatcher',p.oid,'EXECUTE')
                FROM pg_proc p JOIN pg_namespace n ON n.oid=pronamespace
                WHERE nspname='import' AND (proname LIKE 'correction%%' OR proname LIKE '%%commit%%')
                   OR nspname='measure' AND proname IN ('batch_lock_key','lineage_audit','apply_correction',
                      'current_rows','leased_recompute','open_runs','pinned_inputs','recompute_closed',
                      'recompute_retry_delay','reject_truncate')
                   OR nspname='app' AND (proname LIKE '%%correction%%' OR proname LIKE '%%recompute%%')""")
            self.assertEqual(len(functions), 30, sorted(row[0] for row in functions))
            for name, definer, config, app, worker, dispatcher in functions:
                with self.subTest(name):
                    self.assertEqual(config, ["search_path=pg_catalog"])
                    self.assertEqual((app, worker, dispatcher),
                                     (name.startswith("app.m05_"), name.startswith("app.m06_"), False))
                    self.assertEqual(definer, name.startswith("app.") or "record_batch_commit" in name
                                     or "recompute_closed" in name)
            with self.application(self.me.identifier) as db:
                db.execute("SELECT set_config('qisha.import_session_proof',%s,true)", (self.me.identifier,))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute("INSERT INTO core.job (tenant_id,id,cohort_id,type) VALUES (%s,%s,%s,"
                               "'calc.recompute_stale')", (self.tenant, uuid4(), self.client.cohort_id))
            with self.open("qisha_worker") as db, self.assertRaises(psycopg.errors.InsufficientPrivilege):
                db.execute("SELECT app.m06_recompute_inputs()")
        self.with_app(check)


def passport_database():
    from test_f05_03_postgres import DATABASE
    return DATABASE


if __name__ == "__main__":
    unittest.main()
