"""PostgreSQL proof for the canonical persisted result source (PR46).

Uses the real approved-definition, leased-worker and committed-run producer.
Every read goes through the audited SQL authority; no permit callback exists.
"""
import os
import unittest

import test_s1_bl_027_aggregate_command_postgres as producer


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1",
                     "requires controlled Imports profile")
class PersistedResultSourcePostgresTests(unittest.TestCase):
    def _with_sources(self, check):
        def run(client, me, application, requests):
            from qisha.modules.m11.ports import create_persisted_result_source
            source = create_persisted_result_source(open_application=application)
            check(client, me.identifier, application, requests, source)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run)

    def _events(self, client):
        with client.fixture.connect() as db:
            return [tuple(row) for row in db.execute(
                "SELECT outcome,reason_code FROM audit.audit_event "
                "WHERE tenant_id=%s AND event_type='measurement.aggregate_access' "
                "ORDER BY occurred_at", (client.tenant_id,)).fetchall()]

    def _read(self, source, proof, request):
        scope = {k: v for k, v in request.items() if k != "run_id"}
        return source.current(proof, scope=scope, run_id=request["run_id"])

    def _assert_refused(self, client, source, proof, request, event):
        before = self._events(client)
        with self.assertRaises(PermissionError) as raised:
            self._read(source, proof, request)
        self.assertEqual(str(raised.exception), "aggregate_unavailable")
        self.assertEqual(self._events(client)[len(before):], [event])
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

    def test_run_from_another_group_is_withheld_and_access_stays_audited(self):
        def check(client, proof, application, requests, source):
            crossed = dict(requests[0], run_id=requests[1]["run_id"])
            self._assert_refused(client, source, proof, crossed, ("permitted", None))

        self._with_sources(check)

    def test_stale_result_is_withheld_and_access_stays_audited(self):
        def check(client, proof, application, requests, source):
            with client.fixture.connect() as db:
                db.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                           "VALUES(%s,%s,'stale')", (client.tenant_id, requests[0]["run_id"]))
            self._assert_refused(client, source, proof, requests[0], ("permitted", None))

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
