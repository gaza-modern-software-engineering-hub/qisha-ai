"""PostgreSQL proof for the canonical persisted result source (PR46).

Uses the real approved-definition, leased-worker and committed-run producer.
Every read goes through the audited SQL authority; no permit callback exists.
"""
import os
import threading
import time
import unittest
from unittest import mock

import test_s1_bl_027_aggregate_command_postgres as producer


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1",
                     "requires controlled Imports profile")
class PersistedResultSourcePostgresTests(unittest.TestCase):
    def _with_sources(self, check, *, raw_only=False):
        def run(client, me, application, requests):
            from qisha.modules.m11.ports import create_persisted_result_source
            source = create_persisted_result_source(open_application=application)
            check(client, me.identifier, application, requests, source)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=raw_only, after_sources=run)

    def _events(self, client):
        with client.fixture.connect() as db:
            return [tuple(row) for row in db.execute(
                "SELECT outcome,reason_code FROM audit.audit_event "
                "WHERE tenant_id=%s AND resource_type='R13' "
                "AND event_type IN ('measurement.aggregate_access','access.decision') "
                "ORDER BY occurred_at", (client.tenant_id,)).fetchall()]

    def _read(self, source, proof, request):
        scope = {k: v for k, v in request.items() if k != "run_id"}
        return source.current(proof, scope=scope, run_id=request["run_id"])

    def _assert_refused(self, client, source, proof, request, *events):
        before = self._events(client)
        with self.assertRaises(PermissionError) as raised:
            self._read(source, proof, request)
        self.assertEqual(str(raised.exception), "aggregate_unavailable")
        self.assertEqual(self._events(client)[len(before):], list(events))
        with client.fixture.connect() as db:
            self.assertEqual(db.execute(
                "SELECT count(*) FROM measure.aggregate_read_context").fetchone()[0], 0)
            self.assertEqual(db.execute(
                "SELECT count(*) FROM measure.aggregate_run").fetchone()[0], 0)

    def _revoke(self, client, group_id):
        with client.fixture.connect() as db:
            changed = db.execute(
                "UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s "
                "AND user_id=%s AND group_id=%s AND duty='me'",
                (client.tenant_id, client.identities["me"].user_id, group_id))
            self.assertEqual(changed.rowcount, 1)

    def test_authorized_result_reproduces_exactly_and_is_audited(self):
        def check(client, proof, application, requests, source):
            before = self._events(client)
            first = self._read(source, proof, requests[0])
            again = self._read(source, proof, requests[0])
            self.assertEqual(first, again)
            self.assertEqual((first["E"], first["K"], first["V"], first["A"]), (2, 2, 2, 2))
            from qisha.modules.m06.provenance_postgres import load_run
            scope = {k: v for k, v in requests[0].items() if k != "run_id"}
            with client.fixture.connect() as db:
                self.assertEqual(load_run(db, scope, requests[0]["run_id"]).result, first)
            second = self._read(source, proof, requests[1])
            self.assertEqual((second["E"], second["K"], second["V"], second["A"]), (6, 6, 6, 0))
            self.assertEqual(self._events(client)[len(before):], [("permitted", None)] * 3)

        self._with_sources(check)

    def test_revoked_wrong_group_read_is_denied_and_denial_persists(self):
        def check(client, proof, application, requests, source):
            self._revoke(client, requests[1]["group_id"])
            self._assert_refused(client, source, proof, requests[1],
                                 ("denied", "aggregate_unavailable"))
            self.assertEqual(self._read(source, proof, requests[0])["E"], 2)

        self._with_sources(check)

    def test_run_from_another_group_is_withheld_and_refusal_is_audited(self):
        def check(client, proof, application, requests, source):
            crossed = dict(requests[0], run_id=requests[1]["run_id"])
            self._assert_refused(client, source, proof, crossed, ("permitted", None),
                                 ("denied", "aggregate_unavailable"))

        self._with_sources(check)

    def test_stale_result_is_withheld_and_refusal_is_audited(self):
        def check(client, proof, application, requests, source):
            with client.fixture.connect() as db:
                db.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                           "VALUES(%s,%s,'stale')", (client.tenant_id, requests[0]["run_id"]))
            self._assert_refused(client, source, proof, requests[0], ("permitted", None),
                                 ("denied", "aggregate_unavailable"))

        self._with_sources(check)

    def test_verifier_fault_is_refused_without_losing_the_audit(self):
        def check(client, proof, application, requests, source):
            with mock.patch("qisha.modules.m11.results_postgres.verify_persisted_result",
                            side_effect=AttributeError("malformed evidence")):
                self._assert_refused(client, source, proof, requests[0], ("permitted", None),
                                     ("denied", "aggregate_unavailable"))

        self._with_sources(check)

    def test_run_marked_stale_while_the_read_waits_is_withheld(self):
        def check(client, proof, application, requests, source):
            outcome = []

            def read():
                try:
                    outcome.append(("released", self._read(source, proof, requests[0])["E"]))
                except PermissionError as error:
                    outcome.append(("refused", str(error)))

            reader = threading.Thread(target=read, daemon=True)
            with client.fixture.connect() as marker, client.fixture.connect() as observer:
                marker.autocommit = observer.autocommit = True
                with marker.transaction():
                    marker.execute("SELECT id FROM measure.calculation_run "
                                   "WHERE tenant_id=%s AND id=%s FOR UPDATE",
                                   (client.tenant_id, requests[0]["run_id"]))
                    marker.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                                   "VALUES(%s,%s,'stale')",
                                   (client.tenant_id, requests[0]["run_id"]))
                    reader.start()
                    deadline = time.monotonic() + 20
                    while not observer.execute(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE usename='qisha_app' AND wait_event_type='Lock'").fetchone()[0]:
                        self.assertLess(time.monotonic(), deadline, "read never waited on the run")
                        time.sleep(0.05)
            reader.join(20)
            self.assertEqual(outcome, [("refused", "aggregate_unavailable")])

        self._with_sources(check)

    def test_crossed_request_does_not_lock_the_other_groups_run(self):
        def check(client, proof, application, requests, source):
            crossed = dict(requests[0], run_id=requests[1]["run_id"])
            with application(proof) as sql:
                self.assertIsNone(source.current_in_transaction(sql, proof, crossed))
                with client.fixture.connect() as marker:
                    marker.execute("SET lock_timeout='2s'")
                    marker.execute("SELECT id FROM measure.calculation_run "
                                   "WHERE tenant_id=%s AND id=%s FOR UPDATE",
                                   (client.tenant_id, requests[1]["run_id"]))

        self._with_sources(check)

    def test_marker_that_skips_the_run_lock_still_waits_for_the_reader(self):
        def check(client, proof, application, requests, source):
            import psycopg
            with application(proof) as sql:
                self.assertIsNotNone(source.current_in_transaction(sql, proof, requests[0]))
                with client.fixture.connect() as marker:
                    marker.execute("SET lock_timeout='2s'")
                    with self.assertRaises(psycopg.errors.LockNotAvailable):
                        marker.execute(
                            "INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                            "VALUES(%s,%s,'stale')", (client.tenant_id, requests[0]["run_id"]))

        self._with_sources(check)

    def test_snapshot_isolation_cannot_read_a_result(self):
        def check(client, proof, application, requests, source):
            import psycopg
            with client.fixture.connect("qisha_app") as db:
                db.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
                with self.assertRaisesRegex(psycopg.errors.InsufficientPrivilege,
                                            "Read committed is required"):
                    with db.transaction():
                        client.fixture.bind(db)

        self._with_sources(check)

    def test_sentinel_after_emitted_rows_is_not_audited_twice(self):
        def check(client, proof, application, requests, source):
            from qisha.modules.m02 import ports
            sentinel = (None,) * 10

            def revoked_late(sql, session_proof, request):
                return ports.read_postgres_aggregate_inputs(sql, session_proof, request) + [sentinel]

            with mock.patch("qisha.modules.m11.results_postgres.read_postgres_aggregate_inputs",
                            side_effect=revoked_late):
                self._assert_refused(client, source, proof, requests[0], ("permitted", None))

        self._with_sources(check)

    def test_verifier_fault_is_logged_without_evidence(self):
        def check(client, proof, application, requests, source):
            with mock.patch("qisha.modules.m11.results_postgres.verify_persisted_result",
                            side_effect=AttributeError("trainee-secret")):
                with self.assertLogs("qisha.modules.m11.results_postgres", "ERROR") as logs:
                    with self.assertRaises(PermissionError):
                        self._read(source, proof, requests[0])
            self.assertIn("AttributeError", logs.output[0])
            self.assertNotIn("trainee-secret", "".join(logs.output))

        self._with_sources(check)

    def test_raw_unit_result_reproduces_exactly(self):
        def check(client, proof, application, requests, source):
            from fractions import Fraction
            result = self._read(source, proof, requests[1])
            self.assertEqual((result["E"], result["K"], result["V"], result["A"]), (6, 6, 0, 0))
            self.assertEqual(result["improvement_raw"], Fraction(1, 1))
            self.assertEqual(result["raw_unit"], "seconds")

        self._with_sources(check, raw_only=True)

    def test_tampered_source_evidence_is_refused_and_audited(self):
        def check(client, proof, application, requests, source):
            with client.fixture.connect() as db, db.transaction():
                db.execute("SET LOCAL session_replication_role=replica")
                changed = db.execute(
                    'UPDATE "import".source_record SET cells=jsonb_set(cells,\'{raw_score}\',\'"1"\') '
                    'WHERE tenant_id=%s AND batch_id=(SELECT batch_id FROM measure.calculation_run '
                    'WHERE tenant_id=%s AND id=%s)',
                    (client.tenant_id, client.tenant_id, requests[0]["run_id"]))
                self.assertGreater(changed.rowcount, 0)
            self._assert_refused(client, source, proof, requests[0], ("permitted", None),
                                 ("denied", "aggregate_unavailable"))

        self._with_sources(check)

    def test_caller_owned_transaction_can_commit_the_denial(self):
        def check(client, proof, application, requests, source):
            self._revoke(client, requests[0]["group_id"])
            before = self._events(client)
            with application(proof) as sql:
                outcome = source.current_in_transaction(sql, proof, requests[0])
            self.assertIsNone(outcome)
            self.assertEqual(self._events(client)[len(before):],
                             [("denied", "aggregate_unavailable")])

        self._with_sources(check)
