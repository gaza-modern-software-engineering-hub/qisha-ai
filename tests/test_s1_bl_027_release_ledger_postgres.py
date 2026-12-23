"""PostgreSQL proof for the M11 release-history ledger (migration 042).

The rule tests drive the single decision function with synthetic populations.
The service tests use the real approved-definition, worker and run producer.
"""
import json
import os
import unittest
from fractions import Fraction
from uuid import uuid4

import test_s1_bl_027_aggregate_command_postgres as producer

ENABLED = os.getenv("QISHA_BL025_POSTGRES") == "1"


def people(first, last):
    return ["p%03d" % index for index in range(first, last + 1)]


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class ReleaseDecisionPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_qisha_int001_authority as authority
        authority.AuthorityFoundationTests.setUpClass()
        cls.authority = authority

    def setUp(self):
        self.fixture = self.authority.AuthorityFoundationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.tenant = self.fixture.tenant

    def release(self, E, K=None, V=None, A=None, *, key="group-1", delta=None):
        K = E if K is None else K
        V = E if V is None else V
        A = [] if A is None else A
        cells = {name: sorted(value) for name, value in zip("EKVA", (E, K, V, A))}
        contributions = {"delta": delta or {person: "d" for person in K},
                         "post": {person: "p" for person in V},
                         "gap": {person: "g" for person in V}}
        with self.fixture.connect() as db:
            return db.execute(
                "SELECT m11_private.apply_release(%s,%s,%s::jsonb,%s::jsonb,'basis','manifest',%s)",
                (self.tenant, key, json.dumps(cells), json.dumps(contributions),
                 uuid4())).fetchone()[0]

    def cells(self, *args, **kwargs):
        return "".join(sorted(self.release(*args, **kwargs)["released"]))

    def test_new_tenant_has_a_complete_history(self):
        with self.fixture.connect() as db:
            self.assertEqual(tuple(db.execute(
                "SELECT state,epoch,basis FROM m11_private.release_history WHERE tenant_id=%s",
                (self.tenant,)).fetchone()), ("complete", 0, "created_under_ledger"))

    def test_small_cell_is_held_and_floor_is_shown(self):
        self.assertEqual(self.cells(people(1, 12), A=people(1, 4)), "EKV")
        self.assertEqual(self.cells(people(20, 31), A=people(20, 24), key="group-2"), "AEKV")

    def test_attainment_complement_below_floor_is_held(self):
        self.assertEqual(self.cells(people(1, 12), A=people(1, 9)), "EKV")

    def test_homogeneous_attainment_is_held_and_completeness_is_not(self):
        result = self.release(people(1, 12), A=people(1, 12))
        self.assertEqual(sorted(result["released"]), ["E", "K", "V"])
        self.assertEqual(result["statistics"], ["delta"])

    def test_population_below_floor_releases_nothing(self):
        self.assertEqual(self.release(people(1, 4))["released"], [])

    def test_small_difference_between_cells_is_held(self):
        self.assertEqual(self.cells(people(1, 12), K=people(1, 9)), "EV")

    def test_successive_populations_cannot_isolate_a_person(self):
        self.assertEqual(self.cells(people(1, 10)), "EKV")
        for name, population in (("added", people(1, 11)), ("removed", people(1, 9)),
                                 ("swapped", people(2, 11))):
            with self.subTest(name):
                self.assertEqual(self.release(population)["released"], [])

    def test_disjoint_groups_release_and_their_union_plus_one_is_held(self):
        self.assertEqual(self.cells(people(1, 10)), "EKV")
        self.assertEqual(self.cells(people(11, 20), key="group-2"), "EKV")
        self.assertEqual(self.cells(people(1, 21), key="cohort"), "")

    def test_changed_contribution_withholds_that_statistic_only(self):
        first = self.release(people(1, 10))
        self.assertEqual(sorted(first["statistics"]), ["delta"])
        changed = {person: "d" for person in people(1, 10)}
        changed["p003"] = "other"
        second = self.release(people(1, 10), delta=changed)
        self.assertEqual(sorted(second["released"]), ["E", "K", "V"])
        self.assertEqual(second["statistics"], [])

    def test_exact_replay_returns_the_stored_pattern_without_advancing(self):
        first = self.release(people(1, 12), A=people(1, 6))
        again = self.release(people(1, 12), A=people(1, 6))
        self.assertTrue(again["replay"])
        self.assertEqual(again["release_id"], first["release_id"])
        self.assertEqual(sorted(again["released"]), sorted(first["released"]))
        self.assertEqual(sorted(again["statistics"]), sorted(first["statistics"]))
        with self.fixture.connect() as db:
            self.assertEqual(db.execute(
                "SELECT epoch FROM m11_private.release_history WHERE tenant_id=%s",
                (self.tenant,)).fetchone()[0], 1)

    def test_a_withheld_cell_stays_withheld_for_the_identity(self):
        self.assertEqual(self.cells(people(1, 12), A=people(1, 4)), "EKV")
        self.assertNotIn("A", self.release(people(1, 12), A=people(1, 6))["released"])

    def test_incomplete_history_withholds_and_cannot_be_reopened(self):
        import psycopg
        with self.fixture.connect() as db:
            db.execute("UPDATE m11_private.release_history SET state='incomplete' WHERE tenant_id=%s",
                       (self.tenant,))
        self.assertEqual(self.release(people(1, 12))["released"], [])
        with self.fixture.connect() as db:
            with self.assertRaises(psycopg.errors.RaiseException):
                db.execute("UPDATE m11_private.release_history SET state='complete' "
                           "WHERE tenant_id=%s", (self.tenant,))

    def test_ledger_is_append_only_and_closed_to_the_application(self):
        import psycopg
        self.release(people(1, 10))
        for statement in ("UPDATE gov.released_cell_ledger SET state='released'",
                          "DELETE FROM m11_private.release_member",
                          "DELETE FROM m11_private.release_history"):
            with self.subTest(statement), self.fixture.connect() as db:
                with self.assertRaises(psycopg.errors.RaiseException):
                    db.execute(statement)
        for statement in ("SELECT * FROM gov.released_cell_ledger",
                          "SELECT * FROM m11_private.release_history",
                          "SELECT m11_private.apply_release(NULL,'k','{}','{}','b','m',NULL)"):
            with self.subTest(statement), self.fixture.connect("qisha_app") as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(statement)


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class ResultReleaseServicePostgresTests(unittest.TestCase):
    def _with_service(self, check):
        def run(client, me, application, requests):
            from qisha.modules.m11.ports import create_result_release_service
            service = create_result_release_service(open_application=application)
            check(client, me.identifier, service, requests)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run)

    def _count(self, client, sql):
        with client.fixture.connect() as db:
            return db.execute(sql, (client.tenant_id,)).fetchone()[0]

    def _releases(self, client):
        return self._count(client, "SELECT count(DISTINCT release_id) FROM gov.released_cell_ledger "
                                   "WHERE tenant_id=%s")

    def _events(self, client, event_type):
        return self._count(client, "SELECT count(*) FROM audit.audit_event WHERE tenant_id=%s "
                                   "AND event_type='" + event_type + "'")

    def test_authorized_group_receives_a_history_checked_release(self):
        def check(client, proof, service, requests):
            payload = service.metrics(proof, requests[1]["run_id"])
            self.assertEqual(payload["state"], "available")
            for cell in ("E", "K", "V"):
                self.assertEqual(payload["denominators"][cell], {"n": 6, "state": "available"})
            self.assertEqual(payload["denominators"]["A"], {"state": "withheld"})
            self.assertEqual(payload["metrics"]["attainment_pct"], {"state": "withheld"})
            self.assertEqual(payload["metrics"]["mean_post_pct"], {"state": "withheld"})
            self.assertEqual(Fraction(payload["metrics"]["improvement_pp"]["exact"]), -10)
            self.assertEqual(payload["metrics"]["missing_or_insufficient"],
                             {"n": 0, "state": "available"})
            again = service.metrics(proof, requests[1]["run_id"])
            self.assertEqual(again, payload)
            self.assertEqual(self._releases(client), 1)
            self.assertEqual(self._events(client, "disclosure.release_decision"), 1)
            self.assertEqual(self._events(client, "disclosure.replay"), 1)

        self._with_service(check)

    def test_small_group_is_recorded_and_fully_withheld(self):
        def check(client, proof, service, requests):
            self.assertEqual(service.metrics(proof, requests[0]["run_id"]), {"state": "withheld"})
            self.assertEqual(self._releases(client), 1)

        self._with_service(check)

    def test_unknown_revoked_and_stale_reads_are_uniform_and_record_nothing(self):
        def check(client, proof, service, requests):
            def refused(run_id):
                before = self._events(client, "access.decision")
                with self.assertRaises(PermissionError) as raised:
                    service.metrics(proof, run_id)
                self.assertEqual(str(raised.exception), "result_unavailable")
                self.assertGreater(self._events(client, "access.decision"), before)

            refused(str(uuid4()))
            refused("not-a-run")
            with client.fixture.connect() as db:
                db.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                           "VALUES(%s,%s,'stale')", (client.tenant_id, requests[0]["run_id"]))
            refused(requests[0]["run_id"])
            with client.fixture.connect() as db:
                db.execute("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                           "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s "
                           "AND user_id=%s AND group_id=%s AND duty='me'",
                           (client.tenant_id, client.identities["me"].user_id, requests[1]["group_id"]))
            refused(requests[1]["run_id"])
            self.assertEqual(self._releases(client), 0)

        self._with_service(check)
