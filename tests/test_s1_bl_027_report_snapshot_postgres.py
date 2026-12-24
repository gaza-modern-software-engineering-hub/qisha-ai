"""S2-BL-011: API-RP-01/02/03 on the M11 release ledger, as mounted by create_app (migration 046)."""
import io
import json
import os
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import test_s1_bl_027_aggregate_command_postgres as producer
from test_s1_bl_027_release_ledger_postgres import MIXED

WITHHELD = {"state": "withheld"}
EMPTY = {"data": [], "page": {"has_more": False, "next_cursor": None}}


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1", "requires controlled Imports profile")
class ReportPostgresTests(unittest.TestCase):
    def _with_app(self, check, evidence=None):
        def run(client, me, application, requests):
            from qisha.composition import (
                create_app, create_postgres_reports_app, create_postgres_results_app)
            bindings = dict(open_application=application, session_policy=client.session_policy)
            app = create_app(sessions=SimpleNamespace(policy=client.session_policy),
                             results_app=create_postgres_results_app(**bindings),
                             reports_app=create_postgres_reports_app(**bindings),
                             allowed_origins=client.session_policy.allowed_origins)
            origin = next(iter(client.session_policy.allowed_origins))

            def call(method, path, body=None, *, key=None, session=me, csrf=True, query="", raw=None, **extra):
                data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
                environ = {"REQUEST_METHOD": method, "PATH_INFO": "/api/v1" + path,
                           "QUERY_STRING": query, "HTTP_ORIGIN": origin,
                           "HTTP_SEC_FETCH_SITE": "same-origin",
                           "HTTP_COOKIE": "__Host-qisha_session=" + session.identifier,
                           "wsgi.input": io.BytesIO(data), **extra}
                if method == "POST":
                    environ.update({"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
                                    "HTTP_IDEMPOTENCY_KEY": str(uuid4()) if key is None else key})
                    if csrf:
                        environ["HTTP_X_CSRF_TOKEN"] = session.csrf_token
                captured = {}
                answer = b"".join(app(environ, lambda status, headers: captured.update(
                    status=int(status[:3]), headers={k.lower(): v for k, v in headers})))
                return captured["status"], captured["headers"], json.loads(answer or b"null")

            self.client, self.application, self.proof = client, application, me
            check(call, requests)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run, evidence=evidence or {1: MIXED})

    def _admin(self, statement, *values):
        with self.client.fixture.connect() as db:
            cursor = db.execute(statement, values or None)
            return cursor.fetchall() if cursor.description else None

    def _count(self, source, condition="true"):
        return self._admin("SELECT count(*) FROM %s WHERE tenant_id=%%s AND %s" % (source, condition),
                           self.client.tenant_id)[0][0]

    def _state(self):
        """Snapshots, releases and success events: what a failed request must not leave."""
        return (self._count("gov.report_snapshot"), self._count("gov.released_cell_ledger"),
                self._count("audit.audit_event", "event_type IN ('report.generated',"
                            "'disclosure.release_decision','disclosure.replay')"))

    def _denied(self, reason):
        return self._count("audit.audit_event", "outcome='denied' AND resource_type='R22' "
                           "AND reason_code='%s'" % reason)

    def _source_events(self):
        """Audit of the evidence read itself, which a withheld answer must keep."""
        return (self._count("audit.audit_event", "event_type='measurement.aggregate_access'"),
                self._count("audit.audit_event", "outcome='denied' AND resource_type='R13'"))

    @staticmethod
    def body(request, **changes):
        return {"report_type": "cohort_summary", "scope": {
            key: request[key] for key in ("program_id", "cohort_id", "group_id")}, **changes}

    def _create(self, call, request, **options):
        status, headers, report = call("POST", "/reports", self.body(request), **options)
        self.assertEqual((status, report["state"]), (201, "available"), report)
        return headers, report

    def _stale(self, run):
        self._admin("INSERT INTO measure.result_status_event(tenant_id,run_id,state) "
                    "VALUES(%s,%s,'stale')", self.client.tenant_id, run)

    def test_report_equals_the_metrics_endpoint_in_either_order(self):
        def order(report_first):
            def check(call, requests):
                target = requests[1]
                path = "/calculation-runs/%s/metrics" % target["run_id"]
                if not report_first:
                    metrics = call("GET", path)[2]
                headers, report = self._create(call, target)
                if report_first:
                    metrics = call("GET", path)[2]
                self.assertEqual(metrics["denominators"]["A"], {"state": "available", "n": 5})
                self.assertEqual(report["rows"], [{
                    "state": "available", "section_ref": "indicators",
                    **{key: metrics[key] for key in ("context", "denominators", "metrics")}}])
                self.assertEqual(report["context"], metrics["context"])
                self.assertEqual(set(report), {"state", "id", "report_type", "scope", "context",
                                               "rows", "generated_at"})
                self.assertEqual(report["scope"], self.body(target)["scope"])
                self.assertEqual(headers["cache-control"], "no-store")
                self.assertNotIn("etag", headers)
                self.assertNotIn("idempotent-replayed", headers)
                self.assertEqual(call("GET", "/reports/" + report["id"])[::2], (200, report))
                self.assertEqual(call("GET", "/reports")[2], {**EMPTY, "data": [report]})
                self.assertEqual(self._count("gov.released_cell_ledger"), 4)
                self.assertEqual(self._count("audit.audit_event", "event_type='report.generated' "
                                             "AND resource_id='%s'" % report["id"]), 1)
            return check

        for report_first in (True, False):
            with self.subTest(report_first=report_first):
                self._with_app(order(report_first))

    def test_supplied_numbers_proofs_and_unsupported_reports_are_refused(self):
        def check(call, requests):
            good = self.body(requests[1])
            before = self._state()
            cell = {"E": {"state": "available", "n": 15}}
            refused = [{**good, name: value} for name, value in (
                ("denominators", cell), ("rows", []), ("exclusions", {}), ("history_epoch", 1),
                ("disclosure_proof", True), ("release_id", str(uuid4())), ("decision_traces", []),
                ("calculation_run_id", requests[1]["run_id"]), ("report_type", "decision_loop"),
                ("recommendation_id", str(uuid4())), ("breakdown", "cohort_group"))]
            for missing in ("cohort_id", "group_id"):
                refused.append({**good, "scope": {k: v for k, v in good["scope"].items() if k != missing}})
            refused += [{**good, "scope": {**good["scope"], "n": 15}}, [], {}]
            for body in refused:
                with self.subTest(body=body):
                    status, _, problem = call("POST", "/reports", body)
                    self.assertEqual((status, problem["code"]), (422, "validation_failed"))
            self.assertEqual(self._state(), before)

        self._with_app(check)

    def test_application_role_cannot_write_or_forge_a_snapshot(self):
        import psycopg

        def check(call, requests):
            _, report = self._create(call, requests[1])
            release, digest = self._admin("SELECT release_id::text,projection_sha256 FROM gov.report_snapshot "
                                          "WHERE id=%s", report["id"])[0]
            denied = psycopg.errors.InsufficientPrivilege
            for statement in ("INSERT INTO gov.report_snapshot(tenant_id) VALUES(app.current_tenant())",
                              "SELECT * FROM gov.report_snapshot", "DELETE FROM gov.report_snapshot",
                              "SELECT * FROM m11_private.report_request"):
                with self.subTest(statement), self.assertRaises(denied):
                    with self.application(self.proof.identifier) as db:
                        db.execute(statement)

            def store(run, release_id, context, request):
                with self.application(self.proof.identifier) as db:
                    return db.execute(
                        "SELECT app.m11_store_report(%s,%s,%s,%s::jsonb,%s,%s,%s::jsonb,%s)",
                        (self.proof.identifier, self.proof.csrf_token, str(uuid4()), json.dumps(request),
                         run, release_id, json.dumps(context), digest)).fetchone()

            small, large = requests
            context = report["context"]
            other = {**context, "run_ref": small["run_id"]}
            for name, arguments in {
                    "unrecorded release": (large["run_id"], str(uuid4()), context, self.body(large)),
                    "release of another run": (small["run_id"], release, other, self.body(small)),
                    "run of another scope": (large["run_id"], release, context, self.body(small)),
                    "numbers in the context": (large["run_id"], release, {**context, "n": 15}, self.body(large)),
                    "a nested number": (large["run_id"], release, {**context, "period": {
                        **context["period"], "n": 15}}, self.body(large)),
                    "another source": (large["run_id"], release, {**context, "source_refs": [
                        {"kind": "approved_import_batch", "ref": str(uuid4())}]}, self.body(large))}.items():
                with self.subTest(name), self.assertRaises(denied):
                    store(*arguments)
            self.assertIsNotNone(store(large["run_id"], release, context, self.body(large)))
            with self.assertRaises(psycopg.errors.RaiseException):
                self._admin("UPDATE gov.report_snapshot SET release_id=release_id")
            self.assertEqual(self._admin(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid IN "
                "('gov.report_snapshot'::regclass,'m11_private.report_request'::regclass)"), [(True,)] * 2)

        self._with_app(check)

    def _withheld_after(self, change, evidence=None, refused_source=False):
        def check(call, requests):
            _, report = self._create(call, requests[1])
            change(requests[1]["run_id"])
            before, denied = self._state(), self._denied("report_withheld")
            accesses, refusals = self._source_events()
            self.assertEqual(call("GET", "/reports/" + report["id"])[::2], (200, WITHHELD))
            self.assertEqual(self._denied("report_withheld"), denied + 1)
            self.assertEqual(self._source_events(), (accesses + 1, refusals + refused_source))
            events = self._count("audit.audit_event")
            self.assertEqual(call("GET", "/reports")[2], EMPTY)
            # Known to be withheld, so it is neither replayed nor audited as a denial.
            self.assertEqual(self._count("audit.audit_event"), events)
            # A refused replay records no new release.
            self.assertEqual(self._state()[:2], before[:2])

        self._with_app(check, evidence=evidence)

    def test_stale_run_withholds_a_stored_report(self):
        self._withheld_after(self._stale, refused_source=True)

    def test_incomplete_history_withholds_a_stored_report(self):
        self._withheld_after(lambda run: self._admin(
            "UPDATE m11_private.release_history SET state='incomplete' WHERE tenant_id=%s",
            self.client.tenant_id))

    def test_raised_threshold_withholds_a_stored_report(self):
        self._withheld_after(self._raise_k)

    def test_equal_values_under_another_release_stay_withheld(self):
        # Groups of ten satisfy the raised threshold, so only the release differs.
        self._withheld_after(self._raise_k, evidence={1: MIXED * 2})

    def _raise_k(self, run):
        release = str(uuid4())
        self._admin("""INSERT INTO gov.released_cell_ledger(tenant_id,release_id,cell_key,measure_key,cell_name,
              state,k_applied,history_epoch,run_id,manifest_sha256,fingerprint)
            SELECT tenant_id,%s,'other','other','E','withheld',10,history_epoch,run_id,manifest_sha256,'other'
              FROM gov.released_cell_ledger WHERE run_id=%s AND cell_name='E'""", release, run)
        self._admin("""INSERT INTO m11_private.release_member SELECT m.tenant_id,%s,'E',m.member_token
              FROM m11_private.release_member m JOIN gov.released_cell_ledger l USING (tenant_id,release_id,cell_name)
             WHERE l.run_id=%s AND l.cell_name='E' AND l.cell_key<>'other'
               AND m.member_token > (SELECT min(member_token) FROM m11_private.release_member
                                      WHERE release_id=l.release_id AND cell_name='E')""", release, run)

    def test_changed_context_withholds_a_stored_report(self):
        self._withheld_after(lambda run: self._admin(
            "UPDATE core.cohort SET period=daterange(lower(period),upper(period)+1) "
            "WHERE tenant_id=%s AND id=%s", self.client.tenant_id, self.client.cohort_id))

    def test_commit_failure_leaves_nothing_and_the_key_can_be_retried(self):
        def check(call, requests):
            before, key = self._state(), str(uuid4())
            drop = ("DROP TRIGGER IF EXISTS fail_commit ON gov.report_snapshot; "
                    "DROP FUNCTION IF EXISTS public.fail_report_commit()")
            self.addCleanup(self._admin, drop)
            self._admin("CREATE FUNCTION public.fail_report_commit() RETURNS trigger LANGUAGE plpgsql "
                        "AS $$ BEGIN RAISE EXCEPTION 'secret detail'; END $$; "
                        "CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON gov.report_snapshot "
                        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                        "EXECUTE FUNCTION public.fail_report_commit()")
            status, _, problem = call("POST", "/reports", self.body(requests[1]), key=key)
            self.assertEqual((status, problem["code"]), (503, "unavailable"))
            self.assertNotIn("secret", json.dumps(problem))
            self.assertEqual(self._state(), before)
            self.assertEqual(self._count("m11_private.report_request"), 0)
            self._admin(drop)
            self.assertNotIn("idempotent-replayed", self._create(call, requests[1], key=key)[0])

        self._with_app(check)

    def test_foreign_and_out_of_scope_reads_are_one_audited_404(self):
        def check(call, requests):
            _, report = self._create(call, requests[1])
            foreign = str(uuid4())
            # A foreign row without its lineage, which only an administrator can plant.
            self._admin("SET session_replication_role=replica; INSERT INTO gov.report_snapshot"
                        "(tenant_id,id,report_type,run_id,release_id,context,projection_sha256,created_by) "
                        "SELECT '%s','%s',report_type,run_id,release_id,context,projection_sha256,created_by "
                        "FROM gov.report_snapshot WHERE id='%s'" % (
                            self.client.fixture.foreign, foreign, report["id"]))
            outsider = self.client.sign_in("other-reviewer")
            refusals = [call("GET", "/reports/" + identifier, session=session) for identifier, session in (
                (str(uuid4()), self.proof), (foreign, self.proof), ("not-a-report", self.proof),
                (report["id"], outsider), (str(uuid4()), outsider))]
            for status, _, problem in refusals:
                problem.pop("request_id")
                self.assertEqual((status, problem), (404, refusals[0][2]))
            self.assertEqual(self._denied("report_unavailable"), 5)
            self.assertEqual(call("GET", "/reports", session=outsider)[::2], (200, EMPTY))
            self.assertEqual(self._denied("report_unavailable"), 6)
            unassigned = self.body(requests[1])
            unassigned["scope"]["group_id"] = str(uuid4())
            self.assertEqual(call("POST", "/reports", unassigned)[0], 404)
            self.assertEqual(self._denied("not_found"), 1)

        self._with_app(check)

    def test_revoked_duty_closes_create_read_and_list(self):
        def check(call, requests):
            key = str(uuid4())
            _, report = self._create(call, requests[1], key=key)
            self._admin("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                        "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s AND user_id=%s "
                        "AND duty='me'", self.client.tenant_id, self.client.identities["me"].user_id)
            self.assertEqual(call("GET", "/reports/" + report["id"])[0], 404)
            self.assertEqual(call("GET", "/reports")[2], EMPTY)
            self.assertEqual(call("POST", "/reports", self.body(requests[1]), key=key)[0], 404)

        self._with_app(check)

    def test_replay_is_reauthorized_and_a_reused_key_conflicts(self):
        def check(call, requests):
            key = str(uuid4())
            _, report = self._create(call, requests[1], key=key)
            status, headers, again = call("POST", "/reports", self.body(requests[1]), key=key)
            self.assertEqual((status, again, headers["idempotent-replayed"]), (201, report, "true"))
            status, _, problem = call("POST", "/reports", self.body(requests[0]), key=key)
            self.assertEqual((status, problem["code"]), (409, "idempotency_key_reused"))
            self.assertEqual(self._denied("idempotency_key_reused"), 1)
            self.assertEqual(self._count("gov.report_snapshot"), 1)
            self._stale(requests[1]["run_id"])
            status, headers, again = call("POST", "/reports", self.body(requests[1]), key=key)
            self.assertEqual((status, again, headers["idempotent-replayed"]), (201, WITHHELD, "true"))

        self._with_app(check)

    def test_unproved_reports_are_uniformly_withheld_and_not_stored(self):
        def check(call, requests):
            small, large = requests
            key = str(uuid4())
            withheld = (201, WITHHELD)
            self.assertEqual(call("POST", "/reports", self.body(small), key=key)[::2], withheld)
            status, headers, body = call("POST", "/reports", self.body(small), key=key)
            self.assertEqual((status, body, headers["idempotent-replayed"]), (201, WITHHELD, "true"))
            self._admin("""INSERT INTO measure.calculation_run(tenant_id,program_id,cohort_id,group_id,
                   roster_version_id,id,batch_id,input_manifest_sha256,snapshot_payload,result_payload)
                SELECT tenant_id,program_id,cohort_id,group_id,roster_version_id,%s,batch_id,
                   input_manifest_sha256,snapshot_payload,result_payload
                  FROM measure.calculation_run WHERE id=%s""", str(uuid4()), large["run_id"])
            self.assertEqual(call("POST", "/reports", self.body(large))[::2], withheld)
            self._stale(small["run_id"])
            self.assertEqual(call("POST", "/reports", self.body(small))[::2], withheld)
            self.assertEqual(self._denied("report_withheld"), 3)
            self.assertEqual(self._count("gov.report_snapshot"), 0)
            self.assertEqual(call("GET", "/reports")[2], EMPTY)

        self._with_app(check)

    def test_unusable_evidence_is_withheld_and_a_fault_records_nothing(self):
        def check(call, requests):
            before = self._state()
            with mock.patch("qisha.modules.m11.release_postgres.release_projection",
                            side_effect=RuntimeError("secret detail")):
                self.assertEqual(call("POST", "/reports", self.body(requests[1]))[0], 503)
            self.assertEqual(self._state(), before)
            with mock.patch("qisha.modules.m11.release_postgres.member_evidence",
                            side_effect=ValueError("release_evidence_mismatch")):
                self.assertEqual(call("POST", "/reports", self.body(requests[1]))[::2], (201, WITHHELD))
            self.assertEqual(self._state(), before)

        self._with_app(check)

    def test_unsafe_and_unprivileged_requests_are_refused_and_audited(self):
        def check(call, requests):
            body, before = self.body(requests[1]), self._state()
            status, _, problem = call("POST", "/reports", body, csrf=False)
            self.assertEqual((status, problem["code"]), (403, "csrf_rejected"))
            reviewer = self.client.sign_in("reviewer")
            status, _, problem = call("POST", "/reports", body, session=reviewer)
            self.assertEqual((status, problem["code"]), (403, "forbidden"))
            self.assertEqual((self._denied("csrf_rejected"), self._denied("forbidden")), (1, 1))
            unknown = SimpleNamespace(identifier=self.proof.identifier[::-1], csrf_token="x")
            for method, path in (("POST", "/reports"), ("GET", "/reports"), ("GET", "/reports/" + str(uuid4()))):
                self.assertEqual(call(method, path, body if method == "POST" else None, session=unknown)[0], 401)
            self.assertEqual(call("POST", "/reports", body, key="")[::2][0], 422)
            self.assertEqual(call("DELETE", "/reports")[0], 405)
            self.assertEqual(call("POST", "/reports/" + str(uuid4()), body)[0], 405)
            self.assertEqual(call("POST", "/reports/%s/exports" % uuid4(), body)[0], 404)
            for query in ("limit=0", "limit=201", "cursor=x", "group_id=" + str(uuid4())):
                self.assertEqual(call("GET", "/reports", query=query)[0], 422)
            self.assertEqual(self._state(), before)

        self._with_app(check)

    def test_list_pages_only_over_available_reports(self):
        def check(call, requests):
            reports = sorted((self._create(call, request)[1] for request in requests),
                             key=lambda report: report["id"])
            first = call("GET", "/reports", query="limit=1")[2]
            self.assertEqual(first, {"data": reports[:1], "page": {
                "has_more": True, "next_cursor": reports[0]["id"]}})
            second = call("GET", "/reports", query="limit=1&cursor=" + reports[0]["id"])[2]
            self.assertEqual(second, {**EMPTY, "data": reports[1:]})
            self._stale(reports[1]["context"]["run_ref"])
            self.assertEqual(call("GET", "/reports", query="limit=1")[2], {**EMPTY, "data": reports[:1]})

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_evidence_fault_keeps_its_refusal_and_lists_nothing(self):
        def check(call, requests):
            reports = sorted((self._create(call, request)[1] for request in requests),
                             key=lambda report: report["id"])
            broken = reports[0]["context"]["run_ref"]
            from qisha.modules.m11 import release_postgres
            real = release_postgres.member_evidence

            def evidence(request, row):
                if request["run_id"] == broken:
                    raise ValueError("release_evidence_mismatch")
                return real(request, row)

            with mock.patch.object(release_postgres, "member_evidence", side_effect=evidence):
                accesses, refusals = self._source_events()
                self.assertEqual(call("GET", "/reports/" + reports[0]["id"])[::2], (200, WITHHELD))
                self.assertEqual(self._source_events(), (accesses + 1, refusals + 1))
                denied = self._denied("report_withheld")
                self.assertEqual(call("GET", "/reports")[2], {**EMPTY, "data": reports[1:]})
                first = call("GET", "/reports", query="limit=1")[2]
                self.assertEqual((first["data"], first["page"]["has_more"]), ([], True))
                cursor = first["page"]["next_cursor"]
                self.assertNotIn(cursor, [report["id"] for report in reports])
                self.assertEqual(call("GET", "/reports", query="limit=1&cursor=" + cursor)[2],
                                 {**EMPTY, "data": reports[1:]})
                # Leaving a row out of a permitted list is not a refused access.
                self.assertEqual(self._denied("report_withheld"), denied)

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_list_examines_a_bounded_number_of_reports(self):
        def check(call, requests):
            reports = sorted((self._create(call, request)[1] for request in requests),
                             key=lambda report: report["id"])
            accesses = self._source_events()[0]
            with mock.patch("qisha.modules.m11.report_postgres._MAX_EXAMINED", 1):
                page = call("GET", "/reports", query="limit=200")[2]
            self.assertEqual(page, {"data": reports[:1], "page": {
                "has_more": True, "next_cursor": reports[0]["id"]}})
            self.assertEqual(self._source_events()[0], accesses + 1)

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_identical_report_reuses_its_snapshot(self):
        def check(call, requests):
            headers, first = self._create(call, requests[1])
            headers, second = self._create(call, requests[1])
            self.assertEqual(second, first)
            self.assertNotIn("idempotent-replayed", headers)
            self.assertEqual(self._count("gov.report_snapshot"), 1)
            self.assertEqual(self._count("m11_private.report_request"), 2)
            self.assertEqual(self._count("audit.audit_event", "event_type='report.generated'"), 2)

        self._with_app(check)

    def test_concurrent_requests_under_one_key_generate_once(self):
        def check(call, requests):
            key, results = str(uuid4()), []
            threads = [threading.Thread(target=lambda: results.append(
                call("POST", "/reports", self.body(requests[1]), key=key))) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            self.assertEqual([result[0] for result in results], [201] * 3)
            self.assertEqual([result[2] for result in results], [results[0][2]] * 3)
            self.assertEqual(results[0][2]["state"], "available")
            self.assertEqual(sum("idempotent-replayed" in result[1] for result in results), 2)
            self.assertEqual(self._count("gov.report_snapshot"), 1)
            self.assertEqual(self._count("audit.audit_event", "event_type='report.generated'"), 1)

        self._with_app(check)

    def test_authority_is_checked_before_the_body_and_the_key(self):
        def check(call, requests):
            reviewer, body = self.client.sign_in("reviewer"), self.body(requests[1])
            foreign = {**body, "rows": [], "scope": {**body["scope"], "group_id": str(uuid4())}}
            unsafe = ({"raw": b"{"}, {"body": []}, {"body": body, "key": ""},
                      {"body": body, "CONTENT_TYPE": "text/plain"})
            for number, options in enumerate(unsafe, 1):
                options = {"body": None, **options}
                sent = options.pop("body")
                with self.subTest(options):
                    refusal = call("POST", "/reports", sent, csrf=False, **options)
                    self.assertEqual((refusal[0], refusal[2]["code"]), (403, "csrf_rejected"))
                    refusal = call("POST", "/reports", sent, session=reviewer, **options)
                    self.assertEqual((refusal[0], refusal[2]["code"]), (403, "forbidden"))
                    self.assertEqual((self._denied("csrf_rejected"), self._denied("forbidden")),
                                     (number, number))
            for number, options in enumerate(({}, {"key": ""}), 1):
                self.assertEqual(call("POST", "/reports", foreign, **options)[0], 404)
                self.assertEqual(self._denied("not_found"), number)
            self.assertEqual(call("POST", "/reports", raw=b"{")[0], 400)
            self.assertEqual(call("POST", "/reports", {**body, "rows": []})[0], 422)

        self._with_app(check)

    def test_a_results_fault_keeps_its_log_event(self):
        def check(call, requests):
            for path, event in (("/calculation-runs/%s/metrics" % requests[1]["run_id"], "results_request_failed"),
                                ("/reports", "reports_request_failed")):
                with mock.patch("qisha.modules.m11.release_postgres.release_projection",
                                side_effect=RuntimeError("secret detail")), self.assertLogs(
                                    "qisha.modules.m11.results_http", "ERROR") as logs:
                    post = path == "/reports"
                    self.assertEqual(call("POST" if post else "GET", path,
                                          self.body(requests[1]) if post else None)[0], 503)
                self.assertIn(event + " type=RuntimeError", logs.output[0])

        self._with_app(check)
