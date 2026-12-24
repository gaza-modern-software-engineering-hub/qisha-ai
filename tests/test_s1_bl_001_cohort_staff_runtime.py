"""Runtime verification of the local Batch 3 transaction and authority boundaries."""

from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError, ThreadPoolExecutor
from datetime import timedelta
from json import dumps
from sqlite3 import Connection, OperationalError, connect
from threading import Barrier, Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from test_s1_bl_001_cohort_staff import (
    ASSIGNMENT, COHORT, GROUP, LOCAL_PROGRAM, MANAGER, SIBLING, SYNTHETIC_PASSWORD, TRAINER,
    CohortStaffFixture, groups, staff,
)
from test_s1_bl_001_program_create import NOW, ORIGIN, TENANT_A, TENANT_B, fixture_id

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02 import policy
from qisha.modules.m02.authority import AuthorityScope, IndependentAuthority
from qisha.modules.m02.cohort_staff_access import LocalCohortStaffAccess
from qisha.modules.m02.grants_http import create_grants_handler
from qisha.modules.m03.cohort_staff_sqlite import CohortStaffRows, CohortStaffStore
from qisha.modules.m03.program_read_http import create_program_read_handler
from qisha.modules.m12.atomic import run_audited
from qisha.modules.m12.audit_chain import verify_chain


_REASON = {"reason": {"code": "admin_revoke", "note": "Synthetic justification"}}


class CohortStaffRuntime(CohortStaffFixture, TestCase):
    def counts(self):
        with self.program_store.connection() as sql:
            resources = dict(sql.execute("SELECT kind, count(*) FROM cohort_staff_resource GROUP BY kind"))
            receipts = sql.execute("SELECT count(*) FROM replay WHERE operation IN ('P-11', 'P-13')").fetchone()[0]
            events = sql.execute("SELECT count(*) FROM audit_event WHERE tenant_id = ?", (TENANT_A,)).fetchone()[0]
        return resources.get("group", 0), resources.get("assignment", 0), receipts, events

    def sql(self, statement, parameters=(), *, path=None):
        with self.program_store.connection(path) as sql:
            return sql.execute(statement, parameters).fetchall()

    def revoke(self, row, etag, *, handler=None, actor=None):
        path = f"/api/v1/staff-assignments/{row['id']}/revoke"
        return self.request("POST", path, actor or self.manager, _REASON,
                            if_match=etag, handler=handler)

    def peer(self):
        service = self.session_service()
        actor = self.sign_in("manager", factor="L2-batch-3-factor", service=service)
        store = CohortStaffStore(self.program_store, duties=self.access.duties)
        return actor, self.new_handler(access=LocalCohortStaffAccess(service), store=store)

    def concurrently(self, first, second):
        rendezvous = Barrier(2, timeout=10)
        run = self.program_store.run_audited

        def synchronized_run(**parameters):
            rendezvous.wait()
            return run(**parameters)

        with patch.object(self.program_store, "run_audited", synchronized_run):
            with ThreadPoolExecutor(max_workers=2) as executor:
                pending = [executor.submit(send) for send in (first, second)]
                return [task.result(timeout=15) for task in pending]

    def test_group_insert_and_partial_receipt_failure_roll_back_and_retry(self):
        key = str(uuid4())
        for table in ("cohort_staff_resource", "replay", "audit_event", "program_audit_detail"):
            with self.subTest(table=table):
                self.sql(f"CREATE TRIGGER test_abort BEFORE INSERT ON {table} "
                         "BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
                try:
                    self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP, key=key),
                                        503, "unavailable")
                    self.assertEqual(self.counts(), (0, 2, 0, 0))
                finally:
                    self.sql("DROP TRIGGER test_abort")
        self.assert_record(self.request("POST", groups(COHORT), self.manager, GROUP, key=key), 201, GROUP)
        self.assertEqual(self.counts(), (1, 2, 1, 1))

    def test_assignment_partial_write_and_audit_failure_never_grant_scope(self):
        key = str(uuid4())
        self.sql("CREATE TRIGGER test_abort BEFORE INSERT ON program_audit_detail "
                 "BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
        self.assert_problem(self.request("POST", staff(COHORT), self.manager, ASSIGNMENT, key=key),
                            503, "unavailable")
        self.assertEqual(self.counts(), (0, 2, 0, 0))
        self.assert_problem(self.request("GET", groups(COHORT), self.trainer), 404, "not_found")
        self.sql("DROP TRIGGER test_abort")
        self.assert_record(self.request("POST", staff(COHORT), self.manager, ASSIGNMENT, key=key),
                           201, ASSIGNMENT)
        self.assertEqual(self.counts(), (0, 3, 1, 1))

    def test_revoke_audit_update_and_publication_failures_preserve_old_version(self):
        self.create_group(COHORT)
        row, headers = self.create_assignment()
        failures = (
            "BEFORE UPDATE ON cohort_staff_resource BEGIN SELECT RAISE(ABORT, 'fixture failure'); END",
            "BEFORE INSERT ON program_audit_detail BEGIN SELECT RAISE(ABORT, 'fixture failure'); END",
            "AFTER UPDATE ON cohort_staff_resource BEGIN DELETE FROM cohort_staff_resource "
            "WHERE id=NEW.id; END",
        )
        for trigger in failures:
            with self.subTest(trigger=trigger):
                self.sql(f"CREATE TRIGGER test_abort {trigger}")
                try:
                    self.assertIn(self.revoke(row, headers["etag"])[0], {409, 503})
                    self.assertEqual(self.counts(), (1, 3, 2, 2))
                    self.assertEqual(self.event_count("assignment.revoked"), 0)
                    self.assertEqual(self.rows(staff(COHORT), self.trainer), [row])
                    self.assertEqual(len(self.rows(groups(COHORT), self.trainer)), 1)
                finally:
                    self.sql("DROP TRIGGER test_abort")
        updated = self.revoke(row, headers["etag"])
        self.assertEqual((updated[0], updated[2]["version"]), (200, row["version"] + 1))
        self.assert_problem(self.revoke(row, headers["etag"]), 412, "precondition_failed")
        self.assert_problem(self.revoke(row, updated[1]["etag"]), 409, "state_conflict")
        self.assertEqual(self.counts(), (1, 3, 2, 3))
        revoked, = (event for event in self.events if event.event_type == "assignment.revoked")
        self.assertEqual((revoked.reason_code, revoked.before_reference, revoked.after_reference),
                         ("admin_revoke", f"{row['id']}:1", f"{row['id']}:2"))
        self.assertNotIn(_REASON["reason"]["note"], repr(revoked))
        self.assertEqual(self.rows(staff(COHORT), self.trainer), [updated[2]])
        self.assert_problem(self.request("GET", groups(COHORT), self.trainer), 404, "not_found")

    def test_replay_rebinds_to_current_projection_and_has_its_own_hash_bound_event(self):
        key = str(uuid4())
        created = self.request("POST", staff(COHORT), self.manager, ASSIGNMENT, key=key)
        revoked = self.revoke(created[2], created[1]["etag"])
        actor, other = self.peer()
        replay = self.request("POST", staff(COHORT), actor, ASSIGNMENT, key=key, handler=other)
        self.assertEqual((replay[0], replay[1]["idempotent-replayed"], replay[2]), (201, "true", revoked[2]))
        self.assertEqual(replay[1]["etag"], revoked[1]["etag"])
        self.assertEqual(self.counts(), (0, 3, 1, 3))
        self.assertEqual(self.event_count("assignment.grant_replayed"), 1)
        self.assertNotIn(key, repr(self.events))
        with self.program_store.connection() as sql:
            verify_chain(sql, TENANT_A, "success", self.program_store.checkpoint(TENANT_A, "success"),
                         verify_detail=self.program_store.verify_detail)

    def test_replay_conflict_expiry_and_missing_or_malformed_row(self):
        key = str(uuid4())
        created = self.request("POST", groups(COHORT), self.manager, GROUP, key=key)
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, {"group_code": "Other"},
                                         key=key), 409, "idempotency_key_reused")
        self.assertEqual(self.request("POST", groups(SIBLING), self.manager, GROUP, key=key)[0], 201)
        identifier = created[2]["id"]
        self.sql("UPDATE cohort_staff_resource SET content = '{}' WHERE id = ?", (identifier,))
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP, key=key), 503)
        self.sql("DELETE FROM cohort_staff_resource WHERE id = ?", (identifier,))
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP, key=key), 404)
        self.now += timedelta(minutes=5)
        actor = self.sign_in("manager", factor="L2-batch-3-factor")
        self.assert_problem(self.request("POST", groups(COHORT), actor, GROUP, key=key), 409)
        self.assertEqual(self.sql("SELECT count(*) FROM replay WHERE request_digest IS NULL"), [(1,)])

    def test_replay_audit_failure_keeps_receipt_and_allows_retry(self):
        key = str(uuid4())
        self.assertEqual(self.request("POST", groups(COHORT), self.manager, GROUP, key=key)[0], 201)
        self.sql("CREATE TRIGGER test_abort BEFORE INSERT ON audit_event "
                 "BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP, key=key), 503)
        self.assertEqual(self.counts(), (1, 2, 1, 1))
        self.sql("DROP TRIGGER test_abort")
        response = self.request("POST", groups(COHORT), self.manager, GROUP, key=key)
        self.assertEqual((response[0], response[1]["idempotent-replayed"]), (201, "true"))
        self.assertEqual(self.counts(), (1, 2, 1, 2))

    @staticmethod
    def lost_commit_acknowledgment(error, after_commit):
        class LostAcknowledgment(Connection):
            def execute(self, sql, *args):
                result = super().execute(sql, *args)
                if sql == "COMMIT":
                    after_commit()
                    raise error("Synthetic lost commit acknowledgment")
                return result

        def connect_primary(*args, **kwargs):
            return connect(*args, **kwargs, factory=LostAcknowledgment)

        return patch("qisha.modules.m03.program_create_sqlite.connect", connect_primary)

    def denial_count(self):
        return self.sql("SELECT count(*) FROM audit_event", path=self.program_store.denials)[0][0]

    def test_lost_sqlite_commit_acknowledgment_is_resolved_by_key_without_false_denial(self):
        for error in (OperationalError, RuntimeError, ValueError, AsyncCancelledError, CancelledError):
            user_id = fixture_id(f"commit-ack-target-{error.__module__}-{error.__name__}")
            self.accounts[TENANT_A, user_id] = session.Identity(TENANT_A, user_id, Role.TRAINER, 1)
            operations = (
                (groups(COHORT), {"group_code": user_id}, "group.created", "group.create_replayed"),
                (staff(COHORT), {**ASSIGNMENT, "user_id": user_id},
                 "assignment.granted", "assignment.grant_replayed"),
            )
            for path, body, created_event, replay_event in operations:
                with self.subTest(error=f"{error.__module__}.{error.__name__}", path=path):
                    self._assert_acknowledgment_recovery(error, path, body, created_event, replay_event)

    def _assert_acknowledgment_recovery(self, error, path, body, created_event, replay_event):
        actor = self.sign_in("manager", factor="L2-batch-3-factor")
        pre_groups, pre_assignments, pre_receipts, pre_audit = self.counts()
        group = path == groups(COHORT)
        expected = (pre_groups + group, pre_assignments + (not group), pre_receipts + 1, pre_audit + 1)
        creates, replays = self.event_count(created_event), self.event_count(replay_event)
        key = str(uuid4())
        observed = []

        def observe_commit():
            observed.append(self.counts())
            self.sessions.revoke_session(actor.identifier)

        with self.lost_commit_acknowledgment(error, observe_commit):
            if error in (AsyncCancelledError, CancelledError):
                with self.assertRaises(error):
                    self.request("POST", path, actor, body, key=key)
            else:
                with self.assertLogs(self.adapter.__name__, level="WARNING") as reports:
                    self.assert_problem(self.request("POST", path, actor, body, key=key),
                                        503, "unavailable")
                self.assertEqual(len(reports.records), 1)
        self.assertEqual(observed, [expected])
        self.assertEqual(self.counts(), expected)
        self.assertEqual(self.denial_count(), 0)
        self.assert_problem(self.request("POST", path, actor, body, key=key), 401)
        current = self.sign_in("manager", factor="L2-batch-3-factor")
        replay = self.request("POST", path, current, body, key=key)
        self.assertEqual((replay[0], replay[1]["idempotent-replayed"]), (201, "true"))
        self.assertEqual(self.counts(), (*expected[:3], expected[3] + 1))
        self.assertEqual(self.event_count(created_event), creates + 1)
        self.assertEqual(self.event_count(replay_event), replays + 1)
        self.assertEqual(self.denial_count(), 0)
        events = [event for event in self.events if event.resource_id == replay[2]["id"]]
        self.assertEqual([event.event_type for event in events], [created_event, replay_event])
        self.assertNotEqual(events[0].event_id, events[1].event_id)
        with self.program_store.connection() as sql:
            verify_chain(sql, TENANT_A, "success", self.program_store.checkpoint(TENANT_A, "success"),
                         verify_detail=self.program_store.verify_detail)

    def test_lost_revoke_acknowledgment_commits_once_and_reconciles_with_current_authority(self):
        key = str(uuid4())
        created = self.request("POST", staff(COHORT), self.manager, ASSIGNMENT, key=key)
        self.assertEqual(created[0], 201)
        actor = self.sign_in("manager", factor="L2-batch-3-factor")
        observed = []

        def observe_commit():
            observed.append(self.counts())
            self.sessions.revoke_session(actor.identifier)

        with self.assertLogs(self.adapter.__name__, level="WARNING"):
            with self.lost_commit_acknowledgment(ValueError, observe_commit):
                self.assert_problem(self.revoke(created[2], created[1]["etag"], actor=actor), 503)
        self.assertEqual(observed, [(0, 3, 1, 2)])
        self.assertEqual(self.counts(), observed[0])
        self.assertEqual(self.event_count("assignment.revoked"), 1)
        self.assertEqual(self.denial_count(), 0)
        self.assert_problem(self.revoke(created[2], created[1]["etag"], actor=actor), 401)
        self.assert_problem(self.revoke(created[2], created[1]["etag"]), 412)
        replay = self.request("POST", staff(COHORT), self.manager, ASSIGNMENT, key=key)
        self.assertEqual((replay[0], replay[1]["idempotent-replayed"]), (201, "true"))
        self.assertEqual(replay[2]["version"], created[2]["version"] + 1)
        self.assertIsNotNone(replay[2]["revoked_at"])
        self.assertEqual(self.counts(), (0, 3, 1, 3))
        self.assertEqual(self.event_count("assignment.revoked"), 1)
        self.assertEqual(self.event_count("assignment.grant_replayed"), 1)
        self.assertEqual(self.denial_count(), 1)

    def test_concurrent_idempotent_create_through_two_services_and_handlers(self):
        actor, handler = self.peer()
        key = str(uuid4())
        replies = self.concurrently(
            lambda: self.request("POST", groups(COHORT), self.manager, GROUP, key=key),
            lambda: self.request("POST", groups(COHORT), actor, GROUP, key=key, handler=handler),
        )
        self.assertEqual([reply[0] for reply in replies], [201, 201])
        self.assertEqual(replies[0][2]["id"], replies[1][2]["id"])
        self.assertCountEqual([reply[1].get("idempotent-replayed") for reply in replies], [None, "true"])
        self.assertEqual(self.counts(), (1, 2, 1, 2))

    def test_concurrent_conflicts_same_key_natural_code_and_assignment_interval(self):
        actor, handler = self.peer()
        key = str(uuid4())
        scenarios = (
            (groups(COHORT), GROUP, {"group_code": "Other"}, key, key),
            (groups(SIBLING), GROUP, GROUP, str(uuid4()), str(uuid4())),
            (staff(COHORT), ASSIGNMENT, ASSIGNMENT, str(uuid4()), str(uuid4())),
        )
        for path, first, second, first_key, second_key in scenarios:
            with self.subTest(path=path):
                replies = self.concurrently(
                    lambda: self.request("POST", path, self.manager, first, key=first_key),
                    lambda: self.request("POST", path, actor, second, key=second_key, handler=handler),
                )
                self.assertCountEqual([reply[0] for reply in replies], [201, 409])
        self.assertEqual(self.counts(), (2, 3, 3, 3))

    def test_concurrent_revocations_reconcile_one_version_and_audit(self):
        row, headers = self.create_assignment()
        actor, handler = self.peer()
        replies = self.concurrently(
            lambda: self.revoke(row, headers["etag"]),
            lambda: self.revoke(row, headers["etag"], actor=actor, handler=handler),
        )
        self.assertCountEqual([reply[0] for reply in replies], [200, 412])
        self.assertEqual(self.counts(), (0, 3, 1, 2))
        self.assertEqual(self.event_count("assignment.revoked"), 1)

    def test_account_withdrawal_while_waiting_and_during_audit(self):
        ready = Event()
        start = self.program_store.run_audited

        def entering(**parameters):
            ready.set()
            return start(**parameters)

        with patch.object(self.program_store, "run_audited", entering):
            with ThreadPoolExecutor(max_workers=1) as executor:
                with self.program_store.connection() as writer:
                    writer.execute("BEGIN IMMEDIATE")
                    pending = executor.submit(self.request, "POST", groups(COHORT), self.manager, GROUP)
                    self.assertTrue(ready.wait(5))
                    self.accounts.pop((TENANT_A, MANAGER))
                    writer.execute("COMMIT")
                self.assert_problem(pending.result(timeout=10), 401)
        self.assertEqual(self.counts(), (0, 2, 0, 0))

        self.accounts[TENANT_A, MANAGER] = self.identities["manager"]
        self.manager = self.sign_in("manager", factor="L2-batch-3-factor")
        actor = self.sign_in("manager", factor="L2-batch-3-factor")
        row, headers = self.create_assignment()
        append = self.program_store.append_detail

        def disable_during_append(sql, event):
            append(sql, event)
            if event.event_type == "assignment.revoked":
                self.sessions.revoke_session(actor.identifier)

        with patch.object(self.program_store, "append_detail", disable_during_append):
            self.assert_problem(self.revoke(row, headers["etag"], actor=actor), 401)
        self.assertEqual(self.counts(), (0, 3, 1, 1))
        self.assertEqual(self.revoke(row, headers["etag"])[0], 200)

    def test_target_eligibility_and_actor_authentication_are_rechecked(self):
        self.assert_problem(self.request("POST", staff(COHORT), self.manager,
                                         {**ASSIGNMENT, "duty": "manager"}), 404)
        self.assert_problem(self.request("POST", staff(COHORT), self.manager,
                                         {**ASSIGNMENT, "user_id": fixture_id("missing-staff")}), 404)
        append = self.program_store.append_detail

        def disable_target(sql, event):
            append(sql, event)
            if event.event_type == "assignment.granted":
                self.accounts[TENANT_A, TRAINER] = {"inactive": True}

        with patch.object(self.program_store, "append_detail", disable_target):
            self.assert_problem(self.request("POST", staff(COHORT), self.manager, ASSIGNMENT), 404)
        self.assertEqual(self.counts(), (0, 2, 0, 0))
        self.accounts[TENANT_A, TRAINER] = self.identities["trainer"]
        self.assertEqual(self.request("POST", staff(COHORT), self.manager, ASSIGNMENT)[0], 201)

    def test_own_history_is_distinct_from_current_scope_in_multiple_sessions(self):
        self.create_group(COHORT)
        alternate_session = self.sign_in("trainer")
        future = {**ASSIGNMENT, "valid_from": "2030-01-01T00:03:00Z", "valid_to": "2030-01-01T00:04:00Z"}
        current = {**ASSIGNMENT, "valid_to": future["valid_from"]}
        created = self.request("POST", staff(COHORT), self.manager, current)
        self.assertEqual(created[0], 201)
        self.assertEqual(self.request("POST", staff(COHORT), self.manager, future)[0], 201)
        self.assertEqual(len(self.rows(groups(COHORT), alternate_session)), 1)
        self.assertEqual(self.revoke(created[2], created[1]["etag"])[0], 200)
        for actor in (self.trainer, alternate_session):
            self.assert_problem(self.request("GET", groups(COHORT), actor), 404, "not_found")
            self.assertEqual(len(self.rows(staff(COHORT), actor)), 2)
        self.now = NOW + timedelta(minutes=3)
        self.assertEqual(len(self.rows(groups(COHORT), self.sign_in("trainer"))), 1)
        self.now += timedelta(minutes=1)
        self.assert_problem(self.request("GET", groups(COHORT), self.sign_in("trainer")), 404)

    def test_open_ended_same_duty_conflicts_and_assessor_remains_a_distinct_duty(self):
        open_ended = {key: value for key, value in ASSIGNMENT.items() if key != "valid_to"}
        self.assertEqual(self.request("POST", staff(COHORT), self.manager, open_ended)[0], 201)
        self.assertEqual(self.request("POST", staff(COHORT), self.manager, ASSIGNMENT)[0], 409)
        self.assertEqual(self.request("POST", staff(SIBLING), self.manager, ASSIGNMENT)[0], 201)
        self.assertEqual(self.request("POST", staff(COHORT), self.manager,
                                      {**ASSIGNMENT, "duty": "assessor"})[0], 201)
        self.assertEqual(self.counts(), (0, 5, 3, 3))

    def test_query_validation_cursor_binding_and_current_scope(self):
        self.create_group(COHORT)
        self.assertEqual(self.request("POST", groups(COHORT), self.manager, {"group_code": "ثان"})[0], 201)
        assignment, headers = self.create_assignment()
        path = groups(COHORT)
        first = self.request("GET", path + "?limit=1", self.trainer)
        cursor = first[2]["page"]["next_cursor"]
        query = "?limit=1&cursor=" + cursor
        self.assertEqual(self.request("GET", path + query, self.trainer)[0], 200)
        self.assert_problem(self.request("GET", path + query, self.manager), 400)
        for query_string in ("?limit=1&limit=2", "?limit=+1", "?limit=201", "?cursor=%FF"):
            self.assert_problem(self.request("GET", path + query_string, self.trainer), 400)
        self.assert_problem(self.request("GET", path + "?offset=1", self.trainer),
                            400, "unknown_parameter")
        self.assertEqual(self.revoke(assignment, headers["etag"])[0], 200)
        self.assert_problem(self.request("GET", path + query, self.trainer), 404)

    def test_sanitized_validation_and_origin_and_session_expiry(self):
        for body, code in (({"group_code": "\ud800"}, "validation_failed"),
                           ({**GROUP, "private-marker": "private-value"}, "field_not_permitted"),
                           ({"group_code": []}, "validation_failed")):
            response = self.request("POST", groups(COHORT), self.manager, body)
            self.assert_problem(response, 422, code)
            self.assertNotIn("private-", repr(response))
        for time_value in ("2030-02-30T00:00:00Z", "2030-01-01T00:00:00+03:00", None):
            self.assert_problem(self.request("POST", staff(COHORT), self.manager,
                                             {**ASSIGNMENT, "valid_from": time_value}), 422)
        normalized = {**ASSIGNMENT, "valid_from": "2030-01-01T00:00:00+00:00"}
        self.assertEqual(self.request("POST", staff(COHORT), self.manager, normalized)[2]["valid_from"],
                         ASSIGNMENT["valid_from"])
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP,
                                         extra_headers={"Origin": "https://other.example.test"}), 403)
        self.now += timedelta(hours=4)
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP), 401)
        self.assertEqual(self.counts(), (0, 3, 1, 1))

    def test_actor_role_switch_keeps_person_separation_and_invalidates_old_replay(self):
        service = self.session_service(
            assigned_roles=lambda actor: {Role.TRAINING_MANAGER, Role.EXPERT_APPROVER}
            if actor.user_id == MANAGER else {actor.role},
            assigned_role_scopes=lambda actor: {actor.role.value: (LOCAL_PROGRAM, COHORT, None)},
            reauthenticate_identity=lambda identity, password: password == SYNTHETIC_PASSWORD,
        )
        actor = self.sign_in("manager", factor="L2-batch-3-factor", service=service)
        handler = self.new_handler(access=LocalCohortStaffAccess(service))
        self.assert_problem(self.request("POST", staff(COHORT), actor,
                                         {**ASSIGNMENT, "user_id": MANAGER, "duty": "reviewer"},
                                         handler=handler), 403, "separation_of_duties")
        key = str(uuid4())
        self.assertEqual(self.request("POST", groups(COHORT), actor, GROUP, key=key, handler=handler)[0], 201)
        proof = session.RequestProof(actor.csrf_token, ORIGIN, None, "same-origin")
        reauth = service.reauthenticate(actor.identifier, SYNTHETIC_PASSWORD, proof,
                                        factor_proof="L2-batch-3-factor")
        self.assertIs(reauth.status, session.SessionStatus.ACTIVE)
        actor = reauth.session
        switched = service.switch_role(
            actor.identifier, Role.EXPERT_APPROVER,
            session.RequestProof(actor.csrf_token, ORIGIN, None, "same-origin"),
            factor_proof="L2-batch-3-factor",
        )
        self.assertIs(switched.status, session.SessionStatus.ACTIVE)
        self.assert_problem(self.request("POST", groups(COHORT), actor, GROUP, key=key, handler=handler), 401)
        self.assert_problem(self.request("POST", groups(COHORT), switched.session, GROUP, key=key,
                                         handler=handler), 403)
        self.assertEqual(self.counts(), (1, 2, 1, 1))

    def test_bl024_local_reads_derive_live_scope_from_p13_then_p14(self):
        def resolve(token):
            identity = self.sessions.current(token)
            if identity is None:
                return None
            actor = policy.Principal(identity.tenant_id, identity.user_id, identity.role, token,
                                     identity.auth_epoch)
            decision = policy.authorize_list(
                principal=actor, resource_type="R03", purpose="read_program_metadata", as_of=self.now,
                features=policy.FeatureFlags(nlp_enabled=False, l3_enabled=False, export_enabled=False),
                assignments=self.store, assignment_duty="trainer", grant=None,
                resolve_audit_reference=None, fresh_step_up=False, artifact_parties=frozenset(),
                record_event=self.session_events.append,
            )
            scope = decision.obligations.scope_predicate if decision.decision is policy.Decision.PERMIT else None
            return SimpleNamespace(tenant_id=identity.tenant_id,
                                   program_ids=scope.program_ids if scope else (),
                                   cohort_ids=scope.cohort_ids if scope else ())

        handler = create_program_read_handler(resolve_session=resolve, programs=self.program_store.programs,
                                              cohorts=self.program_store.cohorts)
        paths = (f"/api/v1/programs/{LOCAL_PROGRAM}", f"/api/v1/cohorts/{COHORT}")

        def statuses():
            return [self.request("GET", path, self.trainer, handler=handler)[0] for path in paths]

        self.assertEqual(statuses(), [404, 404])
        row, headers = self.create_assignment()
        self.assertEqual(statuses(), [200, 200])
        self.assert_problem(self.request("GET", f"/api/v1/cohorts/{SIBLING}", self.trainer,
                                         handler=handler), 404)
        self.assertEqual(self.revoke(row, headers["etag"])[0], 200)
        self.assertEqual(statuses(), [404, 404])

    def test_bl023_teach_consumes_p13_scope_and_observes_p14_in_same_session(self):
        admin, reviewer, run_id = map(fixture_id, ("batch3-org-admin", "batch3-expert", "batch3-run"))
        for handle, user, role in (("admin", admin, Role.ORG_ADMIN),
                                   ("reviewer", reviewer, Role.EXPERT_APPROVER)):
            account = session.Identity(TENANT_A, user, role, 1)
            self.identities[handle] = self.accounts[TENANT_A, user] = account
        service = self.session_service(
            reauthenticate_identity=lambda actor, password: password == SYNTHETIC_PASSWORD,
        )
        requester = self.sign_in("admin", factor="L2-batch-3-factor", service=service)
        expert = self.sign_in("reviewer", factor="L2-batch-3-factor", service=service)
        trainer = self.sign_in("trainer", service=service)
        authority = IndependentAuthority(
            tenant_id=TENANT_A, user_id=reviewer, role=Role.EXPERT_APPROVER, auth_epoch=1,
            scope=AuthorityScope(institution_wide=False, scope_refs=frozenset({COHORT})),
            valid_from=self.now - timedelta(minutes=5), valid_until=self.now + timedelta(hours=1),
            revoked_at=None, delegated_by=fixture_id("batch3-delegator"),
            approval_reference=fixture_id("batch3-delegation"), independent=True,
        )
        self.assertEqual(self.request("POST", staff(COHORT), self.manager,
                                      {**ASSIGNMENT, "user_id": reviewer, "duty": "reviewer"})[0], 201)
        assignment, headers = self.create_assignment()
        scope = {"program_id": LOCAL_PROGRAM, "cohort_id": COHORT}
        handler = create_grants_handler(
            sessions=service, clock=lambda: self.now, identities=self.accounts,
            tenant_data_levels={TENANT_A: "L2"}, staff_assignments=self.store,
            current_authority=lambda tenant, person: authority if (tenant, person) == (TENANT_A, reviewer) else None,
            current_revocation_authority=lambda *_: None,
            calculation_runs={(TENANT_A, run_id): {"scope": scope, "data_level": "L2", "results": []}},
            reason_codes={"admin_revoke"}, run_audited=run_audited,
            record_audit=self.session_events.append,
        )
        self.addCleanup(handler.close)
        grants = "/api/v1/grants"
        request = self.request("POST", grants, requester, {
            "grant_type": "TEACH", "grantee_user_id": TRAINER, "scope": scope,
            "valid_from": ASSIGNMENT["valid_from"], "valid_to": ASSIGNMENT["valid_to"], **_REASON,
        }, handler=handler)
        self.assertEqual(request[0], 201, request)
        self.assertEqual(request[2]["state"], "AWAITING_DECISION")
        path = f"{grants}/{request[2]['id']}"
        etag = self.request("GET", path, requester, handler=handler)[1]["etag"]
        reauth = service.reauthenticate(
            expert.identifier, SYNTHETIC_PASSWORD,
            session.RequestProof(expert.csrf_token, ORIGIN, None, "same-origin"),
            factor_proof="L2-batch-3-factor",
        )
        self.assertIs(reauth.status, session.SessionStatus.ACTIVE)
        approved = self.request("POST", path + "/approve", reauth.session, _REASON,
                                handler=handler, extra_headers={"If-Match": etag})
        self.assertEqual((approved[0], approved[2].get("state")), (200, "ACTIVE"), approved)
        results = f"/api/v1/calculation-runs/{run_id}/individual-results"
        self.assertEqual(self.request("GET", results, trainer, handler=handler)[0], 200)
        self.assertEqual(self.revoke(assignment, headers["etag"])[0], 200)
        self.assertIn(self.request("GET", results, trainer, handler=handler)[0], {403, 404})
        self.assertIsNotNone(service.current(trainer.identifier))
        self.assertEqual(self.request("GET", path, requester, handler=handler)[2]["state"], "ACTIVE")

    def test_tenant_and_actor_receipt_isolation_and_foreign_revoke(self):
        key = str(uuid4())
        local = self.request("POST", groups(COHORT), self.manager, GROUP, key=key)
        self.assertEqual(local[0], 201)
        for tenant, handle in ((TENANT_A, "second-manager"), (TENANT_B, "foreign-manager")):
            user = fixture_id(handle)
            identity = session.Identity(tenant, user, Role.TRAINING_MANAGER, 1)
            self.identities[handle] = self.accounts[tenant, user] = identity
            identifier = fixture_id(f"batch3-manager-{handle}")
            row = {**ASSIGNMENT, "id": identifier, "user_id": user, "cohort_id": COHORT,
                   "duty": "manager", "revoked_at": None, "version": 1}
            if tenant == TENANT_B:
                self.sql("INSERT INTO resource SELECT kind, ?, id, content FROM resource "
                         "WHERE tenant = ? AND id IN (?, ?)", (tenant, TENANT_A, COHORT, LOCAL_PROGRAM))
            self.sql("INSERT INTO cohort_staff_resource VALUES (?, 'assignment', ?, ?, ?, ?)",
                     (tenant, identifier, COHORT, user, dumps(row)))
        other = self.sign_in("second-manager", factor="L2-batch-3-factor")
        foreign = self.sign_in("foreign-manager", factor="L2-batch-3-factor")
        other_group = {"group_code": "L2-other-actor"}
        self.assertEqual(self.request("POST", groups(COHORT), other, other_group, key=key)[0], 201)
        foreign_row = self.request("POST", groups(COHORT), foreign, GROUP, key=key)
        self.assertEqual(foreign_row[0], 201)
        self.assertNotEqual(local[2]["id"], foreign_row[2]["id"])
        row = self.request("POST", staff(COHORT), self.manager, ASSIGNMENT, key=key)
        self.assertEqual(row[0], 201)
        self.assert_problem(self.revoke(row[2], row[1]["etag"], actor=foreign), 404, "not_found")
        self.assertEqual([item["id"] for item in self.rows(groups(COHORT), foreign)],
                         [foreign_row[2]["id"]])

    def test_concurrent_revoke_and_reassign_serialized_with_visible_committed_scope(self):
        self.create_group(COHORT)
        original, headers = self.create_assignment()
        actor, handler = self.peer()
        revoked, create = self.concurrently(
            lambda: self.revoke(original, headers["etag"]),
            lambda: self.request("POST", staff(COHORT), actor, ASSIGNMENT, handler=handler),
        )
        self.assertEqual(revoked[0], 200)
        self.assertIn(create[0], {201, 409})
        active = create[0] == 201
        self.assertEqual(self.request("GET", groups(COHORT), self.trainer)[0], 200 if active else 404)
        self.assertEqual(self.counts(), (1, 3 + active, 2 + active, 3 + active))

    def test_pending_assignment_cannot_supply_its_own_publication_authority(self):
        expiry = "2030-01-01T00:00:01Z"
        self.sql("UPDATE cohort_staff_resource SET content = json_set(content, '$.valid_to', ?) "
                 "WHERE tenant = ? AND cohort = ? AND owner = ?", (expiry, TENANT_A, COHORT, MANAGER))
        append = self.program_store.append_detail

        def advance_after_append(sql, event):
            append(sql, event)
            if event.event_type == "assignment.granted":
                self.now = NOW + timedelta(seconds=1)

        with patch.object(self.program_store, "append_detail", advance_after_append):
            response = self.request("POST", staff(COHORT), self.manager,
                                    {**ASSIGNMENT, "user_id": MANAGER, "duty": "manager",
                                     "valid_from": expiry})
        self.assert_problem(response, 404, "not_found")
        self.assertEqual(self.counts(), (0, 2, 0, 0))
        self.assertEqual(self.events[-1].event_id, response[2]["request_id"])

    def test_revoke_uses_current_assignment_time_after_publication_role_lookup(self):
        row, headers = self.create_assignment()
        self.sql("UPDATE cohort_staff_resource SET content = json_set(content, '$.valid_to', ?) "
                 "WHERE tenant = ? AND cohort = ? AND owner = ?",
                 ("2030-01-01T00:00:01Z", TENANT_A, COHORT, MANAGER))
        append = self.program_store.append_detail
        role_covers = self.sessions.role_covers
        auditing = False

        def observe_append(sql, event):
            nonlocal auditing
            append(sql, event)
            auditing = event.event_type == "assignment.revoked"

        def role_lookup(actor, scope):
            permitted = role_covers(actor, scope)
            if auditing:
                self.now = NOW + timedelta(seconds=1)
            return permitted

        with patch.object(self.program_store, "append_detail", observe_append), patch.object(
            self.sessions, "role_covers", role_lookup,
        ):
            denied = self.revoke(row, headers["etag"])
        self.assert_problem(denied, 404, "not_found")
        self.assertEqual(self.rows(staff(COHORT), self.trainer), [row])
        self.assertEqual(self.counts(), (0, 3, 1, 1))
        self.assertEqual(self.event_count("assignment.revoked"), 0)
        self.assertEqual(self.denial_count(), 1)

    def test_assignment_publication_rechecks_parent_and_can_revoke_an_inactive_target(self):
        append = self.program_store.append_detail

        def change_parent(sql, event):
            append(sql, event)
            if event.event_type in ("assignment.granted", "assignment.revoked"):
                sql.execute("UPDATE resource SET content = json_set(content, '$.status', 'archived') "
                            "WHERE tenant = ? AND kind = 0 AND id = ?", (TENANT_A, LOCAL_PROGRAM))

        with patch.object(self.program_store, "append_detail", change_parent):
            self.assert_problem(self.request("POST", staff(COHORT), self.manager, ASSIGNMENT), 404)
        self.assertEqual(self.counts(), (0, 2, 0, 0))
        row, headers = self.create_assignment()
        with patch.object(self.program_store, "append_detail", change_parent):
            self.assert_problem(self.revoke(row, headers["etag"]), 404)
        self.assertEqual(self.counts(), (0, 3, 1, 1))
        self.assertEqual(self.rows(staff(COHORT), self.trainer), [row])
        self.accounts.pop((TENANT_A, TRAINER))
        self.assertEqual(self.revoke(row, headers["etag"])[0], 200)
        self.assertEqual(self.counts(), (0, 3, 1, 2))
        self.assertEqual(self.event_count("assignment.revoked"), 1)
        self.assertEqual(self.denial_count(), 2)

    def test_p12_own_queries_do_not_load_an_unrelated_malformed_assignment(self):
        owned, _ = self.create_assignment()
        self.sql("UPDATE cohort_staff_resource SET content = '{}' WHERE tenant = ? AND owner = ?",
                 (TENANT_A, MANAGER))
        self.assertEqual(self.rows(staff(COHORT), self.trainer), [owned])
        absent = self.request("GET", staff(SIBLING), self.trainer)
        self.assert_problem(absent, 404, "not_found")
        self.assertEqual(self.events[-1].event_id, absent[2]["request_id"])

    def test_concurrent_read_and_revoke_observe_committed_assignment_snapshots(self):
        self.create_group(COHORT)
        assignment, headers = self.create_assignment()
        service = self.session_service()
        trainer = self.sign_in("trainer", service=service)
        handler = self.new_handler(access=LocalCohortStaffAccess(service))
        read_snapshot = Event()
        staged_revoke = Event()
        release_read = Event()
        list_rows = CohortStaffRows.collection
        append = self.program_store.append_detail

        def paused_collection(rows, tenant, kind, cohort, **options):
            result = list_rows(rows, tenant, kind, cohort, **options)
            if kind == "group":
                read_snapshot.set()
                if not release_read.wait(5):
                    raise TimeoutError("Fixture read was not released")
            return result

        def observe_revoke(sql, event):
            append(sql, event)
            if event.event_type == "assignment.revoked":
                staged_revoke.set()

        with patch.object(CohortStaffRows, "collection", paused_collection), patch.object(
            self.program_store, "append_detail", observe_revoke,
        ), ThreadPoolExecutor(max_workers=2) as executor:
            in_flight = executor.submit(self.request, "GET", groups(COHORT), trainer, handler=handler)
            try:
                self.assertTrue(read_snapshot.wait(5))
                revoke = executor.submit(self.revoke, assignment, headers["etag"])
                self.assertTrue(staged_revoke.wait(5))
            finally:
                release_read.set()
            self.assertEqual(in_flight.result(timeout=10)[0], 200)
            self.assertEqual(revoke.result(timeout=10)[0], 200)
        self.assert_problem(self.request("GET", groups(COHORT), trainer, handler=handler), 404)
        self.assertEqual(self.counts(), (1, 3, 2, 3))

    def test_staff_provider_exception_and_actor_withdrawal_during_resolution(self):
        mode = None

        def current(tenant, user):
            if user == TRAINER and mode == "unavailable":
                raise OSError("Synthetic provider error")
            if user == TRAINER and mode == "withdraw_actor":
                self.accounts.pop((TENANT_A, MANAGER), None)
            return self.accounts.get((tenant, user))

        service = self.session_service(current_identity=current)
        actor = self.sign_in("manager", factor="L2-batch-3-factor", service=service)
        handler = self.new_handler(access=LocalCohortStaffAccess(service))
        mode = "unavailable"
        self.assert_problem(self.request("POST", staff(COHORT), actor, ASSIGNMENT, handler=handler), 404)
        mode = "withdraw_actor"
        self.assert_problem(self.request("POST", staff(COHORT), actor, ASSIGNMENT, handler=handler), 401)
        self.assertEqual(self.counts(), (0, 2, 0, 0))
