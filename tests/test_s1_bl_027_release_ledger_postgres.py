"""PostgreSQL proof for the M11 release-history ledger (migration 042).

The rule tests drive the single decision function with synthetic populations.
The service tests use the real approved-definition, worker and run producer.
"""
import json
import os
import threading
import unittest
from fractions import Fraction
from types import SimpleNamespace
from unittest import mock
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

    def release(self, E, K=None, V=None, A=None, *, key="group-1", delta=None, measure="m1",
                variable="instrument-1", post=None, gap=None):
        # By default a third is paired, a third has only a post result and a third has none.
        K = E[:len(E) // 3] if K is None else K
        V = E[:2 * len(E) // 3] if V is None else V
        A = [] if A is None else A
        cells = {name: sorted(value) for name, value in zip("EKVA", (E, K, V, A))}
        contributions = {"delta": delta or {person: "d" for person in K},
                         "post": post or {person: "p" for person in V},
                         "gap": gap or {person: "g" for person in V}}
        with self.fixture.connect() as db:
            return db.execute(
                "SELECT m11_private.apply_release(%s,%s,%s,%s,%s::jsonb,%s::jsonb,'basis','manifest',%s)",
                (self.tenant, key + "/" + measure, measure, variable, json.dumps(cells),
                 json.dumps(contributions), uuid4())).fetchone()[0]

    def cells(self, *args, **kwargs):
        return "".join(sorted(self.release(*args, **kwargs)["released"]))

    def test_new_tenant_has_a_complete_history(self):
        with self.fixture.connect() as db:
            self.assertEqual(tuple(db.execute(
                "SELECT state,epoch,basis FROM m11_private.release_history WHERE tenant_id=%s",
                (self.tenant,)).fetchone()), ("complete", 0, "created_under_ledger"))

    def test_small_cell_is_held_and_floor_is_shown(self):
        self.assertEqual(self.cells(people(1, 15), A=people(1, 4)), "EKV")
        self.assertEqual(self.cells(people(21, 35), A=people(21, 25), key="group-2"), "AEKV")

    def test_attainment_complement_below_floor_is_held(self):
        self.assertEqual(self.cells(people(1, 15), A=people(1, 6)), "EKV")

    def test_homogeneous_attainment_is_held(self):
        result = self.release(people(1, 15), A=people(1, 10))
        self.assertEqual(sorted(result["released"]), ["E", "K", "V"])
        self.assertEqual(result["statistics"], ["delta"])

    def test_empty_complement_is_a_cell_below_the_floor(self):
        everyone = people(1, 15)
        self.assertEqual(self.cells(everyone, K=everyone, V=everyone), "E")
        other = people(21, 35)
        self.assertEqual(self.cells(other, K=other[:10], V=other[:10], key="group-2"), "EK")

    def test_population_below_floor_releases_nothing(self):
        self.assertEqual(self.release(people(1, 4))["released"], [])

    def test_small_difference_between_cells_is_held(self):
        self.assertEqual(self.cells(people(1, 15), K=people(1, 12)), "EV")

    def test_successive_populations_cannot_isolate_a_person(self):
        self.assertEqual(self.cells(people(1, 15)), "EKV")
        for name, population in (("added", people(1, 16)), ("removed", people(1, 14)),
                                 ("swapped", people(2, 16))):
            for measure in ("m1", "m2"):
                with self.subTest(name, measure=measure):
                    self.assertEqual(self.release(population, measure=measure)["released"], [])

    def test_disjoint_groups_release_and_their_union_plus_one_is_held(self):
        self.assertEqual(self.cells(people(1, 15)), "EKV")
        self.assertEqual(self.cells(people(16, 30), key="group-2"), "EKV")
        self.assertEqual(self.cells(people(1, 31), key="cohort"), "")

    def test_changed_contribution_withholds_the_statistic_under_every_measure(self):
        self.assertEqual(self.release(people(1, 15))["statistics"], ["delta"])
        changed = {person: "d" for person in people(1, 5)}
        self.assertEqual(self.release(people(1, 15), measure="m2")["statistics"], ["delta"])
        changed["p003"] = "other"
        for measure in ("m1", "m2", "m3"):
            # m3 stands for another target or skill map over the same instrument.
            with self.subTest(measure=measure):
                second = self.release(people(1, 15), delta=changed, measure=measure)
                self.assertEqual(sorted(second["released"]), ["E", "K", "V"])
                self.assertEqual(second["statistics"], [])

    def test_exact_replay_returns_the_stored_pattern_without_advancing(self):
        first = self.release(people(1, 15), A=people(1, 5))
        again = self.release(people(1, 15), A=people(1, 5))
        self.assertTrue(again["replay"])
        self.assertEqual(again["release_id"], first["release_id"])
        self.assertEqual(sorted(again["released"]), ["A", "E", "K", "V"])
        self.assertEqual(sorted(again["statistics"]), sorted(first["statistics"]))
        with self.fixture.connect() as db:
            self.assertEqual(db.execute(
                "SELECT epoch FROM m11_private.release_history WHERE tenant_id=%s",
                (self.tenant,)).fetchone()[0], 1)

    def test_withheld_attainment_persists_whatever_its_size(self):
        # A later release must not tell "nobody attained" from "a few attained".
        for size, first in ((0, 1), (4, 21), (6, 41), (10, 61)):
            with self.subTest(attained=size):
                members, key = people(first, first + 14), "group-%d" % first
                self.assertEqual(self.cells(members, A=members[:size], key=key), "EKV")
                self.assertEqual(self.cells(members, A=members[:5], key=key), "EKV")

    def test_changed_values_under_a_new_instrument_code_are_withheld(self):
        # A re-import under a new code must not let an earlier statistic be subtracted.
        self.assertEqual(self.cells(people(1, 15), A=people(1, 10)), "EKV")
        second = self.release(people(1, 15), A=people(1, 5), measure="m2", variable="instrument-2",
                              delta={person: "other" for person in people(1, 5)})
        self.assertEqual(sorted(second["released"]), ["E", "K", "V"])
        self.assertNotIn("delta", second["statistics"])

    def test_changed_post_and_gap_under_a_new_instrument_code_are_withheld(self):
        self.release(people(1, 15), A=people(1, 5))
        changed = {person: "other" for person in people(1, 10)}
        second = self.release(people(1, 15), A=people(1, 5), measure="m2", variable="instrument-2",
                              post=changed, gap=changed)
        self.assertEqual(second["statistics"], ["delta"])

    def test_identical_values_under_a_new_instrument_code_are_released(self):
        self.release(people(1, 15), A=people(1, 5))
        second = self.release(people(1, 15), A=people(1, 5), measure="m2", variable="instrument-2")
        self.assertIn("delta", second["statistics"])

    def test_a_withheld_member_set_stays_withheld_under_a_new_instrument_code(self):
        self.assertEqual(self.cells(people(1, 15), A=people(1, 10)), "EKV")
        later = self.cells(people(1, 30), K=people(1, 5), V=people(1, 20), A=people(1, 10),
                           key="group-2", measure="m2", variable="instrument-2")
        self.assertEqual(later, "EKV")

    def test_withheld_attainment_carries_to_a_new_instrument_code(self):
        for size, first in ((0, 1), (4, 21), (10, 41)):
            with self.subTest(attained=size):
                members, key = people(first, first + 14), "group-%d" % first
                self.assertEqual(self.cells(members, A=members[:size], key=key), "EKV")
                self.assertEqual(self.cells(members, A=members[:5], key=key, measure="m2",
                                            variable="instrument-2"), "EKV")

    def test_raw_run_does_not_suppress_the_scored_measure(self):
        self.assertEqual(self.cells(people(1, 15), V=[], measure="raw"), "EK")
        self.assertEqual(self.cells(people(1, 15), A=people(1, 5), measure="scored"), "AEKV")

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
                          "SELECT m11_private.apply_release(NULL,'k','m','{}','{}','b','m',NULL)"):
            with self.subTest(statement), self.fixture.connect("qisha_app") as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(statement)


# Five people with both results, five with only a post result and five with none.
MIXED = [("70", "60")] * 5 + [(None, "90")] * 5 + [(None, None)] * 5


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class ResultReleaseServicePostgresTests(unittest.TestCase):
    def _with_service(self, check, evidence=None):
        def run(client, me, application, requests):
            from qisha.modules.m11.ports import create_result_release_service
            service = create_result_release_service(open_application=application)
            check(client, me.identifier, service, requests)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run, evidence=evidence or {1: MIXED})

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
            for cell, count in (("E", 15), ("K", 5), ("V", 10), ("A", 5)):
                self.assertEqual(payload["denominators"][cell], {"n": count, "state": "available"})
            exact = {key: Fraction(payload["metrics"][key]["exact"])
                     for key in ("improvement_pp", "pair_coverage_pct", "evidence_coverage_pct",
                                 "attainment_pct", "mean_post_pct")}
            self.assertEqual(exact, {
                "improvement_pp": -10, "pair_coverage_pct": Fraction(100, 3),
                "evidence_coverage_pct": Fraction(200, 3), "attainment_pct": 50, "mean_post_pct": 75})
            self.assertEqual(payload["metrics"]["missing_or_insufficient"], {"state": "available", "n": 5})
            self.assertEqual(set(payload["metrics"]["improvement_pp"]),
                             {"state", "exact", "unit", "display"})
            again = service.metrics(proof, requests[1]["run_id"])
            self.assertEqual(again, payload)
            self.assertEqual(self._releases(client), 1)
            self.assertEqual(self._events(client, "disclosure.release_decision"), 1)
            self.assertEqual(self._events(client, "disclosure.replay"), 1)

        self._with_service(check)

    def test_complete_group_does_not_show_that_nobody_is_missing(self):
        def check(client, proof, service, requests):
            payload = service.metrics(proof, requests[1]["run_id"])
            self.assertEqual(payload["denominators"], {
                "E": {"n": 6, "state": "available"}, "K": {"state": "withheld"},
                "V": {"state": "withheld"}, "A": {"state": "withheld"}})
            self.assertEqual({key: value["state"] for key, value in payload["metrics"].items()
                              if value["state"] != "withheld"}, {})

        self._with_service(check, evidence={1: [("70", "60")] * 6})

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


@unittest.skipUnless(ENABLED, "requires controlled Imports profile")
class ResultRoutePostgresTests(unittest.TestCase):
    """API-M-02/03/04 as mounted by create_app, on a real current session."""

    def _with_app(self, check, evidence=None):
        def run(client, me, application, requests):
            from qisha.composition import create_app, create_postgres_results_app
            sessions = SimpleNamespace(policy=client.session_policy)
            app = create_app(sessions=sessions, results_app=create_postgres_results_app(
                open_application=application, session_policy=client.session_policy),
                allowed_origins=client.session_policy.allowed_origins)

            def call(path, *, method="GET", query="", cookie=True, language="en", session=None,
                     origin=None):
                captured = {}
                extra = {"HTTP_ORIGIN": origin} if origin else {}
                environ = {"REQUEST_METHOD": method, "PATH_INFO": "/api/v1/calculation-runs" + path,
                           "QUERY_STRING": query, "HTTP_ACCEPT_LANGUAGE": language, **extra}
                if cookie:
                    known = me.identifier
                    environ["HTTP_COOKIE"] = "__Host-qisha_session=" + (
                        known[::-1] if session else known)
                body = b"".join(app(environ, lambda status, headers: captured.update(
                    status=int(status[:3]), headers={k.lower(): v for k, v in headers})))
                return captured["status"], captured["headers"], json.loads(body)

            check(client, call, requests)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run, evidence=evidence or {1: MIXED})

    def _releases(self, client):
        with client.fixture.connect() as db:
            return db.execute("SELECT count(DISTINCT release_id) FROM gov.released_cell_ledger "
                              "WHERE tenant_id=%s", (client.tenant_id,)).fetchone()[0]

    def test_metrics_and_detail_release_the_contract_shape(self):
        def check(client, call, requests):
            run = requests[1]["run_id"]
            status, headers, body = call("/%s/metrics" % run, language="ar-SA")
            self.assertEqual(status, 200, body)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertNotIn("etag", headers)
            self.assertEqual(headers["content-language"], "ar")
            self.assertEqual(set(body), {"state", "temporal_status", "context",
                                         "denominators", "metrics"})
            self.assertEqual(body["context"]["run_ref"], run)
            self.assertEqual(body["context"]["result_status"], "OK")
            self.assertEqual(set(body["context"]["period"]), {"starts_at", "ends_at"})
            self.assertLessEqual({"roster_version_id", "post_instrument_version_id",
                                  "post_occurrence_id", "attempt_policy_version_id"},
                                 set(body["context"]["version_set"]))
            self.assertEqual(body["denominators"]["E"], {"n": 15, "state": "available"})
            self.assertEqual(body["denominators"]["A"], {"n": 5, "state": "available"})
            released = self._releases(client)
            self.assertEqual(released, 1)
            status, _, detail = call("/" + run)
            self.assertEqual(status, 200, detail)
            self.assertEqual((detail["state"], detail["id"], detail["temporal_status"]),
                             ("available", run, "current"))
            self.assertEqual(detail["scope"]["group_id"], requests[1]["group_id"])
            self.assertNotIn("exclusions", detail)
            self.assertEqual(set(detail["context"]), {
                "run_ref", "version_set", "period", "source_refs", "result_status"})
            self.assertEqual(self._releases(client), released)
            status, _, small = call("/%s/metrics" % requests[0]["run_id"])
            self.assertEqual((status, small), (200, {"state": "withheld"}))

        self._with_app(check)

    def test_detail_and_list_need_a_recorded_release_and_never_make_one(self):
        def check(client, call, requests):
            small, run = requests[0]["run_id"], requests[1]["run_id"]
            for identifier in (small, run):
                self.assertEqual(call("/" + identifier)[::2], (200, {"state": "withheld"}))
            empty = {"data": [], "page": {"has_more": False, "next_cursor": None}}
            self.assertEqual(call("")[2], empty)
            self.assertEqual(self._releases(client), 0)
            for identifier in (small, run):
                self.assertEqual(call("/%s/metrics" % identifier)[0], 200)
            self.assertEqual(call("/" + small)[2], {"state": "withheld"})
            for query in ("", "limit=1", "temporal_status=current&limit=200", "kind=cohort_skill",
                          "group_id=" + requests[1]["group_id"],
                          "program_id=%s&cohort_id=%s" % (requests[1]["program_id"], requests[1]["cohort_id"])):
                with self.subTest(query=query):
                    body = call("", query=query)[2]
                    self.assertEqual([item["id"] for item in body["data"]], [run])
                    # The small group has a run, but nothing says so.
                    self.assertEqual(body["page"], empty["page"])
            for query in ("temporal_status=stale", "kind=aggregate", "cursor=" + run,
                          "group_id=" + requests[0]["group_id"], "group_id=" + str(uuid4())):
                with self.subTest(query=query):
                    self.assertEqual(call("", query=query)[2], empty)
            self.assertEqual(self._releases(client), 2)
            with client.fixture.connect() as db:
                db.execute("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                           "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s "
                           "AND user_id=%s AND group_id=%s AND duty='me'",
                           (client.tenant_id, client.identities["me"].user_id, requests[1]["group_id"]))
            self.assertEqual(call("")[2], empty)

        self._with_app(check)

    def test_list_pages_only_over_listed_runs(self):
        def check(client, call, requests):
            both = sorted(item["run_id"] for item in requests)
            for identifier in both:
                call("/%s/metrics" % identifier)
            first = call("", query="limit=1")[2]
            self.assertEqual([item["id"] for item in first["data"]], both[:1])
            self.assertEqual(first["page"], {"has_more": True, "next_cursor": both[0]})
            second = call("", query="limit=1&cursor=" + both[0])[2]
            self.assertEqual([item["id"] for item in second["data"]], both[1:])
            self.assertEqual(second["page"], {"has_more": False, "next_cursor": None})

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_identical_later_run_shares_the_release_and_stays_listed(self):
        def check(client, call, requests):
            first, second = requests[1]["run_id"], str(uuid4())
            with client.fixture.connect() as db:
                db.execute("""INSERT INTO measure.calculation_run(tenant_id,program_id,cohort_id,group_id,
                       roster_version_id,id,batch_id,input_manifest_sha256,snapshot_payload,result_payload)
                    SELECT tenant_id,program_id,cohort_id,group_id,roster_version_id,%s,batch_id,
                       input_manifest_sha256,snapshot_payload,result_payload
                      FROM measure.calculation_run WHERE tenant_id=%s AND id=%s""",
                           (second, client.tenant_id, first))
            shown = [call("/%s/metrics" % run)[2] for run in (first, second)]
            self.assertEqual(shown[0]["denominators"], shown[1]["denominators"])
            self.assertEqual(self._releases(client), 1)
            for run in (first, second):
                self.assertEqual(call("/" + run)[2]["state"], "available")
            self.assertEqual({item["id"] for item in call("")[2]["data"]}, {first, second})
            with client.fixture.connect() as db:
                db.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                           "VALUES(%s,%s,'stale')", (client.tenant_id, first))
            self.assertEqual([item["id"] for item in call("")[2]["data"]], [second])

        self._with_app(check)

    def test_refused_list_and_unusable_evidence_are_audited(self):
        def denied(client):
            with client.fixture.connect() as db:
                return db.execute("SELECT count(*) FROM audit.audit_event WHERE tenant_id=%s "
                                  "AND event_type='access.decision' AND outcome='denied'",
                                  (client.tenant_id,)).fetchone()[0]

        def check(client, call, requests):
            before = denied(client)
            with mock.patch("qisha.modules.m11.release_postgres.member_evidence",
                            side_effect=ValueError("release_evidence_mismatch")):
                self.assertEqual(call("/%s/metrics" % requests[1]["run_id"])[::2],
                                 (200, {"state": "withheld"}))
            self.assertEqual(denied(client), before + 1)
            self.assertEqual(self._releases(client), 0)
            with client.fixture.connect() as db:
                db.execute("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                           "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s "
                           "AND user_id=%s AND duty='me'",
                           (client.tenant_id, client.identities["me"].user_id))
            self.assertEqual(call("")[2]["data"], [])
            self.assertEqual(denied(client), before + 2)

        self._with_app(check)

    def test_open_ended_cohort_is_withheld_instead_of_failing(self):
        def check(client, call, requests):
            run = requests[1]["run_id"]
            with client.fixture.connect() as db:
                db.execute("UPDATE core.cohort SET period=daterange(lower(period),NULL) "
                           "WHERE tenant_id=%s AND id=%s", (client.tenant_id, client.cohort_id))
            self.assertEqual(call("/%s/metrics" % run)[::2], (200, {"state": "withheld"}))
            self.assertEqual(call("/" + run)[::2], (200, {"state": "withheld"}))
            self.assertEqual(call("")[2]["data"], [])
            self.assertEqual(self._releases(client), 0)

        self._with_app(check)

    def test_unknown_session_is_unauthenticated_on_every_read(self):
        def check(client, call, requests):
            run = requests[1]["run_id"]
            for path in ("", "/" + run, "/%s/metrics" % run):
                with self.subTest(path=path):
                    status, headers, body = call(path, session="unknown")
                    self.assertEqual((status, body["code"]), (401, "unauthenticated"))
                    self.assertEqual(body["request_id"], headers["x-request-id"])
            self.assertEqual(call("", session="unknown", query="temporal_status=stale")[0], 401)
            self.assertEqual(self._releases(client), 0)

        self._with_app(check)

    def test_refusals_are_uniform_and_reveal_nothing(self):
        def check(client, call, requests):
            run = requests[1]["run_id"]
            self.assertEqual(call("/%s/metrics" % run, cookie=False)[0], 401)
            self.assertEqual(call("/%s/metrics" % run, method="POST")[0], 405)
            self.assertEqual(call("/%s/metrics" % run, query="group=1")[0], 422)
            self.assertEqual(call("", query="limit=0")[0], 422)
            unknown = call("/%s/metrics" % uuid4())
            with client.fixture.connect() as db:
                db.execute("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                           "VALUES(%s,%s,'stale')", (client.tenant_id, run))
            stale = call("/%s/metrics" % run)
            self.assertEqual((unknown[0], stale[0]), (404, 404))
            self.assertNotEqual(unknown[2].pop("request_id"), stale[2].pop("request_id"))
            self.assertEqual(unknown[2], stale[2])
            self.assertEqual(self._releases(client), 0)

        self._with_app(check)

    def test_failure_after_the_decision_records_and_releases_nothing(self):
        def check(client, call, requests):
            with mock.patch("qisha.modules.m11.release_postgres.release_projection",
                            side_effect=RuntimeError("secret detail")):
                status, _, body = call("/%s/metrics" % requests[1]["run_id"])
            self.assertEqual((status, body["code"]), (503, "unavailable"))
            self.assertNotIn("secret", json.dumps(body))
            self.assertEqual(self._releases(client), 0)

        self._with_app(check)

    def test_concurrent_reads_record_one_release(self):
        def check(client, call, requests):
            results = []
            threads = [threading.Thread(
                target=lambda: results.append(call("/%s/metrics" % requests[1]["run_id"])))
                for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            self.assertEqual([item[0] for item in results], [200, 200])
            self.assertEqual(results[0][2], results[1][2])
            self.assertEqual(self._releases(client), 1)

        self._with_app(check)

    def test_cross_origin_reads_carry_the_application_headers(self):
        def check(client, call, requests):
            origin = next(iter(client.session_policy.allowed_origins))
            status, headers, _ = call("", origin=origin)
            self.assertEqual(status, 200)
            self.assertEqual(headers["access-control-allow-origin"], origin)
            self.assertEqual(headers["access-control-allow-credentials"], "true")
            self.assertTrue(headers["x-request-id"])

        self._with_app(check)


class ReleaseProjectionTests(unittest.TestCase):
    def project(self, E, V):
        from qisha.modules.m06.ports import release_projection
        result = {"E": E, "K": V, "V": V, "A": 0, "missing_or_insufficient": E - V}
        return release_projection(result, ["E", "K", "V"], [])["metrics"]["missing_or_insufficient"]

    def test_missing_count_needs_the_floor(self):
        self.assertEqual(self.project(12, 7), {"state": "available", "n": 5})
        self.assertEqual(self.project(12, 12), {"state": "withheld"})
