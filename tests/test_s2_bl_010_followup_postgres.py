"""C-16, C-17 and C-18 with canonical R19 authority and persisted receipts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Timer
from datetime import UTC, datetime
import os
import unittest
from unittest.mock import patch
from uuid import NAMESPACE_OID, uuid4, uuid5

from psycopg import errors
from psycopg.types.json import Jsonb

from qisha.modules.m02.ports import create_postgres_followup_authority
from qisha.modules.m03.ports import create_postgres_staff_reader
from qisha.modules.m06.ports import measured_run_evidence
from qisha.modules.m06.provenance import CalculationRun
from qisha.modules.m06.provenance_postgres import load_run, save_run
from qisha.modules.m09.followup_postgres import FollowUpPostgres
from qisha.modules.m09.review import ReviewError
from qisha.modules.m12.ports import append_postgres_event

import test_s2_bl_006_postgres as baseline
import test_s2_bl_010_action_creation_postgres as actions
from test_s1_bl_027_provenance import snapshot


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1", "requires guarded follow-up PostgreSQL")
class FollowUpPostgresTests(unittest.TestCase):
    def setUp(self):
        self.actions = actions.CorrectiveActionCreationTests(
            methodName="test_concurrent_replay_binds_exact_current_publication_and_one_audit")
        self.actions.setUp()
        self.fixture = self.actions.fixture
        self.tenant = str(self.fixture.tenant)
        self.scope = self.fixture.link_scope
        self.action = self.actions._create()
        self.officer = self.officer_session()
        self.source_batch()
        self.fixture.add_proof(self.fixture.tenant, "qisha_app")
        self.command = FollowUpPostgres(
            self.application, read_run=self.stored_run, authorize=create_postgres_followup_authority(
                reader_factory=create_postgres_staff_reader, record_event=append_postgres_event))
        self.body = {"indicator": self.actions.body["indicator"], "window": self.actions.body["follow_up_window"],
                     "baseline_run_id": self.fixture.link_run}

    @contextmanager
    def application(self, _proof):
        with baseline.connect("qisha_app") as db:
            self.fixture.bind(db, role="qisha_app")
            yield db

    @staticmethod
    def stored_run(_sql, _proof, request):
        """This fixture has no canonical import source; the HTTP suite verifies one."""
        scope = {name: value for name, value in request.items() if name != "run_id"}
        with baseline.connect() as db:
            return measured_run_evidence(load_run(db, scope, request["run_id"]))

    def officer_session(self):
        officer = self.fixture.seed_link_actor(self.scope["cohort_id"])
        self.assign_group(officer["user_id"])
        return officer

    def assign_group(self, user_id):
        with baseline.connect() as db:
            db.execute("UPDATE core.staff_assignment SET group_id = %s WHERE (tenant_id, user_id) = (%s, %s)",
                       (self.scope["group_id"], self.tenant, user_id))

    def declare(self, body=None, key="declare", credentials=None, action=None):
        return self.command.declare(credentials or self.officer, action or self.action["id"], body or self.body,
                                    idempotency_key=str(uuid5(NAMESPACE_OID, key)))[:2]

    def refused(self, code, call, *arguments, **options):
        with self.assertRaises(ReviewError) as caught:
            call(*arguments, **options)
        self.assertEqual(caught.exception.reason, code)

    def query(self, statement, *values):
        with baseline.connect() as db:
            self.fixture.bind(db)
            return db.execute(statement, values).fetchall()

    def denials(self):
        return self.query("""
            SELECT actor_id, resource_type, resource_id, reference, action, reason_code
            FROM audit.audit_event WHERE outcome = 'denied' ORDER BY occurred_at
        """)

    def test_declaration_is_single_replayable_and_audited(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = [call.result(timeout=20) for call in [workers.submit(self.declare) for _ in range(2)]]
        self.assertEqual(first, second)
        response = first[0]
        self.assertEqual((response["action_id"], response["version"]), (self.action["id"], 1))
        self.assertNotIn("label", response)
        self.refused("idempotency_key_reused", self.declare, self.body | {"baseline_run_id": str(uuid4())})
        self.refused("state_conflict", self.declare, key="another")
        self.assertEqual(self.query("""
            SELECT actor_id, actor_role, resource_type, action, reference FROM audit.audit_event
            WHERE event_type = 'followup.declared'
        """), [(self.officer["user_id"], "MEOfficer", "R19", "C", self.action["id"])])
        self.assertEqual([row[1:] for row in self.denials()], [
            ("R19", None, self.action["id"], "C", "idempotency_key_reused"),
            ("R19", None, self.action["id"], "C", "state_conflict")])
        for table in ("follow_up_command", "follow_up"):
            with self.subTest(table), self.assertRaises(errors.InsufficientPrivilege):
                self.query(f"DELETE FROM decision.{table}")

    def test_each_indicator_of_an_action_has_its_own_single_follow_up(self):
        first, _ = self.declare()
        indicator = self.body["indicator"] | {"metric_code": "mean_post_pct"}
        window = {"start": "2031-04-01", "end": "2031-05-01"}
        second, tag = self.declare(self.body | {"indicator": indicator, "window": window}, key="second")
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual((second["action_id"], second["window"]), (self.action["id"], window))
        # Leaving out a version, or moving the window, does not make another indicator.
        for number, repeated in enumerate((indicator, {name: indicator[name] for name in (
                "metric_code", "instrument_version_id")})):
            self.refused("state_conflict", self.declare, self.body | {
                "indicator": repeated, "window": {"start": "2032-01-01", "end": "2032-02-01"}}, key=f"again-{number}")
        # Another action of the same decision has its own follow-ups.
        other = self.actions._create(key="second-action")["id"]
        self.assertEqual(self.declare(key="other-action", action=other)[0]["action_id"], other)
        self.assertEqual(self.query("""
            SELECT action_id::text, metric_code, skill_version FROM decision.follow_up ORDER BY declared_at
        """), [(self.action["id"], "improvement_pp", self.body["indicator"]["skill_version_id"]),
               (self.action["id"], "mean_post_pct", self.body["indicator"]["skill_version_id"]),
               (other, "improvement_pp", self.body["indicator"]["skill_version_id"])])
        # Each outcome stands alone, also after the decision moved to a later review cycle.
        with baseline.connect() as db:
            db.execute("SET session_replication_role = replica")
            db.execute("""
                INSERT INTO decision.review_cycle (tenant_id, recommendation_id, cycle, draft_sha256, effective_version)
                SELECT tenant_id, recommendation_id, cycle + 1, draft_sha256, effective_version
                FROM decision.review_cycle WHERE tenant_id = %s""", (self.tenant,))
        self.command.record(self.officer, second["id"], {"absence_reason_code": "no_measurement"}, if_match=tag)
        self.assertEqual(self.query("SELECT follow_up_id::text FROM decision.follow_up_outcome"), [(second["id"],)])
        self.refused("state_conflict", self.declare, self.body | {
            "indicator": indicator | {"metric_code": "mean_gap_pp"}, "window": window}, key="late")

    def test_a_closed_loop_takes_no_new_follow_up(self):
        with baseline.connect() as db:
            db.execute("SET session_replication_role = replica")
            db.execute("""
                INSERT INTO decision.decision_loop_event
                    (tenant_id, recommendation_id, review_cycle, effective_version, event, reason_code, recorded_by)
                SELECT tenant_id, recommendation_id, review_cycle, effective_version, 'close', 'fixture', owner_id
                FROM decision.corrective_action WHERE id = %s""", (self.action["id"],))
        self.refused("state_conflict", self.declare)
        # The storage guard refuses it as well, whatever the application was told.
        opened = self.command._opened
        with patch.object(self.command, "_opened", lambda *arguments: {**opened(*arguments), "open_cycle": True}):
            self.refused("storage_refused", self.declare)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up"), [(0,)])

    def test_concurrent_declarations_of_one_indicator_leave_one(self):
        def attempt(key):
            try:
                return self.declare(key=key)[0]["id"]
            except ReviewError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(workers.map(attempt, ("left", "right"), timeout=20))
        self.assertEqual(outcomes.count("state_conflict"), 1)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up"), [(1,)])

    def test_declaration_requires_exact_versions_a_later_window_and_a_current_baseline(self):
        for changes in ({"metric_code": "status"}, {"metric_code": "mean_gap_pp", "note": "x"}):
            self.refused("validation_failed", self.declare, self.body | {"indicator": self.body["indicator"] | changes})
        for metric in ("mean_gap_pp", "improvement_pp"):
            self.refused("indicator_version_mismatch", self.declare, self.body | {
                "indicator": self.body["indicator"] | {"metric_code": metric, "skill_version_id": str(uuid4())}})
        self.refused("validation_failed", self.declare, self.body | {
            "indicator": self.body["indicator"] | {"metric_code": "mean_gap_pp"},
            "window": {"start": "2020-01-01", "end": "2031-04-01"}})
        self.refused("validation_failed", self.declare, self.body | {"window": {"start": "2031-04-01", "end": "2031-03-01"}})
        # The action already fixed the window of its own indicator.
        self.refused("validation_failed", self.declare,
                     self.body | {"window": self.body["window"] | {"end": "2031-04-01"}})
        self.refused("not_found", self.declare, self.body | {"baseline_run_id": str(uuid4())})
        self.actions._mark_stale()
        self.refused("state_conflict", self.declare)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up"), [(0,)])

    def test_only_a_currently_assigned_officer_writes(self):
        manager = self.actions.credentials
        self.refused("forbidden", self.declare, credentials=manager)
        self.refused("csrf_rejected", self.declare, credentials=self.officer | {"csrf_proof": "wrong"})
        response, tag = self.declare()
        self.refused("forbidden", self.command.record, manager, response["id"],
                     {"absence_reason_code": "no_measurement"}, if_match=tag)
        with baseline.connect() as db:
            db.execute("UPDATE core.staff_assignment SET validity = tstzrange(now() - interval '2 days', "
                       "now() - interval '1 day') WHERE (tenant_id, user_id) = (%s, %s)",
                       (self.tenant, self.officer["user_id"]))
        self.refused("not_found", self.declare)
        self.refused("not_found", self.command.record, self.officer, response["id"],
                     {"absence_reason_code": "no_measurement"}, if_match=tag)
        self.assertEqual([(row[0], row[2], row[3], row[5]) for row in self.denials()], [
            (manager["user_id"], None, None, "forbidden"),
            (self.officer["user_id"], None, None, "csrf_rejected"),
            (manager["user_id"], None, None, "forbidden"),
            (self.officer["user_id"], None, None, "not_found"), (self.officer["user_id"], None, None, "not_found")])

    def test_coded_absence_persists_its_catalogue_with_the_audit(self):
        declared, tag = self.declare()
        absence = {"absence_reason_code": "cohort_unavailable"}
        self.refused("precondition_failed", self.command.record, self.officer, declared["id"], absence, if_match='"2"')
        recorded, _ = self.command.record(self.officer, declared["id"], absence, if_match=tag)
        self.assertEqual((recorded["label"], recorded["label_reason_code"], recorded["version"]),
                         ("no_data", "cohort_unavailable", 2))
        self.refused("precondition_failed", self.command.record, self.officer, declared["id"], absence, if_match=tag)
        provenance = ("PR43-PO-functional-approval", "M15 1.1.0",
                      "9d28a4d04f6ce5cdaa9734fa00d29548291e15dcf66340591de53946a5f08cf7")
        self.assertEqual(self.query("""
            SELECT o.label, o.absence_reason_code, c.catalogue_id, c.catalogue_version, c.catalogue_decision,
                   c.catalogue_baseline, c.catalogue_sha256, e.reason_code, e.versions
            FROM decision.follow_up_outcome o
            JOIN decision.follow_up_outcome_command c USING (tenant_id, follow_up_id)
            JOIN audit.audit_event e ON (e.tenant_id, e.id) = (c.tenant_id, c.audit_event_id)
        """), [("no_data", "cohort_unavailable", "m15.followup_absence", "1.2.0", *provenance,
                "cohort_unavailable", ["m15.followup_absence:1.2.0", provenance[0], provenance[2]])])

    def source_batch(self, skill=None):
        """Give the run's import batch the definition versions that a canonical import pins.

        With skill, copy the batch and pin that other skill version instead.
        """
        scope = {name: value for name, value in self.scope.items() if name != "id"}
        with baseline.connect() as db, db.transaction():
            run = load_run(db, scope, self.fixture.link_run)
            batch, versions = run.source["batch"], run.versions["definitions"]
            db.execute("SET LOCAL session_replication_role = replica")
            if skill:
                source, batch = batch, str(uuid4())
                versions["skills"] = {"id": skill, "sha256": "a" * 64}
                db.execute("""
                    INSERT INTO "import".import_batch
                        (tenant_id, id, program_id, cohort_id, template_id, template_digest, creator, replay_key,
                         request_digest, state, destination, destination_digest, validation)
                    SELECT tenant_id, %s, program_id, cohort_id, template_id, template_digest, creator, %s,
                           request_digest, state, destination, destination_digest, validation
                    FROM "import".import_batch WHERE (tenant_id, id) = (%s, %s)
                """, (batch, batch, self.tenant, source))
            db.execute("""UPDATE "import".import_batch SET destination = destination || %s
                          WHERE (tenant_id, id) = (%s, %s)""", (Jsonb({"versions": versions}), self.tenant, batch))
        return batch

    def measured_run(self, *days, skill=None):
        """Store a later run of the same group with its own measurement times."""
        scope = {name: value for name, value in self.scope.items() if name != "id"}
        copied = self.source_batch(skill) if skill else None
        with baseline.connect() as db, db.transaction():
            source = load_run(db, scope, self.fixture.link_run).source
            source["batch"] = copied or source["batch"]
            data = snapshot() | {"scope": scope, "source": source}
            data["versions"]["roster"] = scope["roster_version_id"]
            if skill:
                data["versions"]["definitions"]["skills"] = {"id": skill, "sha256": "a" * 64}
            for row, day in zip(data["observations"], days):
                row["assessed_at"] = day
            return save_run(db, scope, source["batch"], CalculationRun.create(snapshot=data)).id

    def test_measured_outcomes_are_labelled_from_their_measurement_times_and_withheld(self):
        inside, after = datetime(2031, 2, 10, tzinfo=UTC), datetime(2031, 3, 2, tzinfo=UTC)
        cases = {
            "descriptive": (self.measured_run(inside, inside, inside), "descriptive", (inside, inside)),
            "one late result": (self.measured_run(inside, inside, after), "inconclusive", (inside, after)),
            "other version": (self.measured_run(inside, inside, inside, skill=str(uuid4())), "inconclusive",
                              (inside, inside)),
            "unknown time": (self.measured_run(inside, inside), "inconclusive", (None, None)),
            "baseline itself": (self.fixture.link_run, "inconclusive", (None, None)),
        }
        for number, (name, (run, label, measured)) in enumerate(cases.items()):
            with self.subTest(name):
                action = self.actions._create(key=f"measured-{number}")["id"]
                declared, tag = self.declare(key=f"measured-{number}", action=action)
                self.refused("not_found", self.command.record, self.officer, declared["id"],
                             {"outcome_run_id": str(uuid4())}, if_match=tag)
                recorded, _ = self.command.record(self.officer, declared["id"], {"outcome_run_id": run}, if_match=tag)
                self.assertEqual(recorded, declared | {"version": 2})
                self.assertEqual(self.query("""
                    SELECT o.label, o.outcome_run_id::text, o.absence_reason_code, c.measured_from, c.measured_to
                    FROM decision.follow_up_outcome o JOIN decision.follow_up_outcome_command c
                    USING (tenant_id, follow_up_id) WHERE o.follow_up_id = %s
                """, declared["id"]), [(label, run, None, *measured)])

    def test_the_database_refuses_a_descriptive_label_without_its_evidence(self):
        inside, after = datetime(2031, 2, 10, tzinfo=UTC), datetime(2031, 3, 2, tzinfo=UTC)
        declared, tag = self.declare()
        for name, run in (("late", self.measured_run(inside, inside, after)),
                          ("version", self.measured_run(inside, inside, inside, skill=str(uuid4())))):
            with self.subTest(name), patch("qisha.modules.m09.followup_postgres.measured_label",
                                           return_value="descriptive"):
                self.refused("storage_refused", self.command.record, self.officer, declared["id"],
                             {"outcome_run_id": run}, if_match=tag)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up_outcome"), [(0,)])

    def supplying(self, change):
        """Let the application claim other evidence than the stored run holds."""
        def read_run(sql, proof, request):
            return change(*self.stored_run(sql, proof, request))
        return patch.object(self.command, "_read_run", read_run)

    def test_the_database_checks_supplied_evidence_against_the_stored_run(self):
        inside, after = datetime(2031, 2, 10, tzinfo=UTC), datetime(2031, 3, 2, tzinfo=UTC)
        with self.supplying(lambda definitions, result, measured: (
                definitions | {"instruments": definitions["instruments"] | {"sha256": "c" * 64}}, result, measured)):
            # The command compares the action's own indicator; the storage guard compares any other.
            self.refused("indicator_version_mismatch", self.declare)
            self.refused("storage_refused", self.declare, self.body | {
                "indicator": self.body["indicator"] | {"metric_code": "mean_post_pct"}}, key="other")
        declared, tag = self.declare()
        own = self.stored_run(None, None, {
            **{name: value for name, value in self.scope.items() if name != "id"}, "run_id": self.fixture.link_run})[0]
        late, other = self.measured_run(inside, inside, after), self.measured_run(inside, inside, inside,
                                                                                skill=str(uuid4()))
        unknown = self.measured_run(inside, inside)
        for name, run, change in (
                ("times", late, lambda definitions, result, _: (definitions, result, (inside, inside))),
                ("unknown times", unknown, lambda definitions, result, _: (definitions, result, (inside, inside))),
                ("versions", other, lambda _, result, measured: (own, result, measured))):
            with self.subTest(name), self.supplying(change):
                self.refused("storage_refused", self.command.record, self.officer, declared["id"],
                             {"outcome_run_id": run}, if_match=tag)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up_outcome"), [(0,)])

    def test_an_outcome_run_that_turns_stale_while_it_is_recorded_is_refused(self):
        inside = datetime(2031, 2, 10, tzinfo=UTC)
        declared, tag = self.declare()
        run = self.measured_run(inside, inside, inside)
        marker = baseline.connect()
        self.addCleanup(marker.close)

        def mark(*evidence):
            # The marker holds the run lock until it commits, after the command reached the run.
            marker.autocommit = False
            marker.execute("INSERT INTO measure.result_status_event (tenant_id, run_id, state) "
                           "VALUES (%s, %s, 'stale')", (self.tenant, run))
            commit = Timer(1, marker.commit)
            commit.start()
            self.addCleanup(commit.join)
            return evidence

        with self.supplying(mark):
            self.refused("storage_refused", self.command.record, self.officer, declared["id"],
                         {"outcome_run_id": run}, if_match=tag)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up_outcome"), [(0,)])

    def test_a_version_the_action_left_out_cannot_open_a_second_follow_up(self):
        inside = datetime(2031, 2, 10, tzinfo=UTC)
        stated = {name: self.body["indicator"][name] for name in ("metric_code", "instrument_version_id")}
        action = self.actions._create({**self.actions.body, "indicator": stated}, key="partial")["id"]
        skill = str(uuid4())
        other = self.measured_run(inside, inside, inside, skill=skill)
        # The action's own run settles the version, whichever follow-up comes first.
        for indicator in (stated, stated | {"skill_version_id": skill}):
            self.refused("indicator_version_mismatch", self.declare, self.body | {
                "indicator": indicator, "baseline_run_id": other}, key="other", action=action)
        self.declare(self.body | {"indicator": stated}, key="own", action=action)
        self.refused("indicator_version_mismatch", self.declare, self.body | {
            "indicator": stated, "baseline_run_id": other}, key="again", action=action)
        # The same holds for another metric of the action: only a stated version names another indicator.
        second = {"indicator": stated | {"metric_code": "mean_post_pct"}}
        self.declare(self.body | second, key="second", action=action)
        self.refused("state_conflict", self.declare, self.body | second | {"baseline_run_id": other},
                     key="omitted", action=action)
        self.declare(self.body | {"indicator": second["indicator"] | {"skill_version_id": skill},
                                  "baseline_run_id": other}, key="stated", action=action)
        self.assertEqual(self.query("SELECT count(*) FROM decision.follow_up"), [(3,)])

    def test_a_baseline_without_a_value_is_not_disclosed_and_never_descriptive(self):
        inside = datetime(2031, 2, 10, tzinfo=UTC)
        body = self.body | {"indicator": self.body["indicator"] | {"metric_code": "improvement_raw"}}
        self.assertIsNone(self.stored_run(None, None, {
            **{name: value for name, value in self.scope.items() if name != "id"},
            "run_id": self.fixture.link_run})[1]["improvement_raw"])
        declared, tag = self.declare(body)
        self.assertEqual(set(declared), set(self.declare(key="valued")[0]))
        run = self.measured_run(inside, inside, inside)
        self.command.record(self.officer, declared["id"], {"outcome_run_id": run}, if_match=tag)
        self.assertEqual(self.query("SELECT label FROM decision.follow_up_outcome"), [("inconclusive",)])

    def expert(self, *, duty=True, group=None):
        """An ExpertApprover session, with the cohort reviewer duty that M03 provisions."""
        expert = self.fixture.seed_link_actor(self.scope["cohort_id"]) | {"role": "ExpertApprover"}
        with baseline.connect() as db:
            db.execute("UPDATE gov.role_assignment SET role = 'ExpertApprover', group_id = %s "
                       "WHERE (tenant_id, user_id) = (%s, %s)", (group, self.tenant, expert["user_id"]))
            db.execute("UPDATE core.staff_assignment SET duty = %s WHERE (tenant_id, user_id) = (%s, %s)",
                       ("reviewer" if duty else "assessor", self.tenant, expert["user_id"]))
        return expert

    def test_an_assigned_expert_approver_reads_and_never_writes(self):
        declared, tag = self.declare()
        for group in (None, self.scope["group_id"]):
            expert = self.expert(group=group)
            self.assertEqual(self.command.read(expert, declared["id"]), (declared, tag))
        self.assertEqual(self.query("""
            SELECT actor_role, action, outcome FROM audit.audit_event
            WHERE event_type = 'access.decision' AND actor_id = %s""", expert["user_id"]),
            [("ExpertApprover", "R", "permitted")])
        self.refused("forbidden", self.declare, credentials=expert)
        self.refused("forbidden", self.command.record, expert, declared["id"],
                     {"absence_reason_code": "no_measurement"}, if_match=tag)
        self.refused("not_found", self.command.read, self.expert(duty=False), declared["id"])
        with baseline.connect() as db:
            other = str(uuid4())
            db.execute("INSERT INTO core.cohort_group (tenant_id, program_id, cohort_id, id) VALUES (%s, %s, %s, %s)",
                       (self.tenant, self.scope["program_id"], self.scope["cohort_id"], other))
        self.refused("not_found", self.command.read, self.expert(group=other), declared["id"])
        with baseline.connect() as db:
            db.execute("UPDATE core.staff_assignment SET revoked_at = now(), revocation_reason = 'admin_revoke' "
                       "WHERE (tenant_id, user_id) = (%s, %s)", (self.tenant, expert["user_id"]))
        self.refused("not_found", self.command.read, expert, declared["id"])

    def test_read_is_uniform_scoped_audited_and_withheld(self):
        declared, tag = self.declare()
        # A cohort-level assignment is not a wildcard for the action's group.
        self.refused("not_found", self.command.read, self.actions.credentials, declared["id"])
        self.assign_group(self.actions.actor)
        for reader in (self.officer, self.actions.credentials):
            self.assertEqual(self.command.read(reader, declared["id"]), (declared, tag))
        permitted = self.query("""
            SELECT actor_id FROM audit.audit_event
            WHERE event_type = 'access.decision' AND action = 'R' AND resource_type = 'R19' AND resource_id = %s
            ORDER BY occurred_at
        """, declared["id"])
        self.assertEqual(permitted, [(self.officer["user_id"],), (self.actions.actor,)])
        self.command.record(self.officer, declared["id"], {"absence_reason_code": "no_measurement"}, if_match=tag)
        after, changed = self.command.read(self.actions.credentials, declared["id"])
        self.assertEqual(after, declared | {"version": 2})
        self.assertNotEqual(changed, tag)
        self.refused("not_found", self.command.read, self.officer, str(uuid4()))
        self.refused("not_found", self.command.read, self.officer, "not-an-identifier")
        self.refused("unauthenticated", self.command.read, self.officer | {"session_proof": "unknown"}, declared["id"])
        with baseline.connect() as db:
            db.execute("UPDATE core.staff_assignment SET revoked_at = now(), revocation_reason = 'admin_revoke' "
                       "WHERE (tenant_id, user_id) = (%s, %s)", (self.tenant, self.officer["user_id"]))
        self.refused("not_found", self.command.read, self.officer, declared["id"])
        self.assertEqual([row[2:] for row in self.denials()], [
            (None, None, "R", reason) for reason in (*["not_found"] * 3, "unauthenticated", "not_found")])

    def test_direct_and_application_writes_are_refused(self):
        with self.assertRaises(errors.InsufficientPrivilege):
            self.query("INSERT INTO decision.follow_up (tenant_id, action_id, baseline_run_id, declared_by) "
                       "VALUES (%s, %s, %s, %s)", self.tenant, self.action["id"], self.fixture.link_run,
                       self.officer["user_id"])
        with self.application(None) as db:
            for table in ("follow_up_command", "follow_up_outcome_command", "recommendation_generation",
                          "decision_loop_command", "review_cycle_opening"):
                with self.subTest(table):
                    self.assertEqual(db.execute(
                        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s", (table,),
                    ).fetchall(), [(True, True)])
                    with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                        db.execute(f"SELECT 1 FROM decision.{table}")
