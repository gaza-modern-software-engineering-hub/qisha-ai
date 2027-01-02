"""S3-BL-020: API-RP-04/05 on stored report snapshots, as mounted by create_app (migration 051).

Export grants are requested and approved through the M02 authority commands.
"""
import csv
import hashlib
import io
import json
import os
import threading
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import test_s1_bl_027_aggregate_command_postgres as producer
import test_s1_bl_027_report_snapshot_postgres as snapshots

MIXED = snapshots.MIXED
EMPTY = snapshots.EMPTY
RENDER = "qisha.modules.m11.export_postgres.render_csv"
# Four of the ten people with a result reach the target, so attainment is withheld.
SMALL_CELL = [("70", "90")] * 4 + [("70", "60")] * 2 + [(None, "60")] * 4 + [(None, None)] * 5


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES") == "1", "requires controlled Imports profile")
class ReportExportPostgresTests(unittest.TestCase):
    # Borrowed by attribute: a module-level name would run that suite again here.
    _admin, _count = snapshots.ReportPostgresTests._admin, snapshots.ReportPostgresTests._count
    _stale, _raise_k = snapshots.ReportPostgresTests._stale, snapshots.ReportPostgresTests._raise_k
    _source_events = snapshots.ReportPostgresTests._source_events
    body = staticmethod(snapshots.ReportPostgresTests.body)

    def _with_app(self, check, evidence=None):
        def run(client, me, application, requests):
            from qisha.composition import (
                create_app, create_postgres_exports_app, create_postgres_reports_app)
            bindings = dict(open_application=application, session_policy=client.session_policy)
            app = create_app(sessions=SimpleNamespace(policy=client.session_policy),
                             reports_app=create_postgres_reports_app(**bindings),
                             exports_app=create_postgres_exports_app(
                                 **bindings, retry_after=lambda env, route, handle: self.limit(route)),
                             allowed_origins=client.session_policy.allowed_origins)
            origin = next(iter(client.session_policy.allowed_origins))

            def call(method, path, body=None, *, session=None, csrf=True, query="", raw=None, **extra):
                session = session or me
                data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
                environ = {"REQUEST_METHOD": method, "PATH_INFO": "/api/v1" + path,
                           "QUERY_STRING": query, "HTTP_ORIGIN": origin,
                           "HTTP_SEC_FETCH_SITE": "same-origin",
                           "HTTP_COOKIE": "__Host-qisha_session=" + session.identifier,
                           "wsgi.input": io.BytesIO(data), **extra}
                if method == "POST":
                    environ.update({"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
                                    **extra})
                    if path == "/reports":
                        environ["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
                    if csrf:
                        environ["HTTP_X_CSRF_TOKEN"] = session.csrf_token
                captured = {}
                answer = b"".join(app(environ, lambda status, headers: captured.update(
                    status=int(status[:3]), headers={k.lower(): v for k, v in headers})))
                text = captured["headers"].get("content-type", "").startswith("text/csv")
                return captured["status"], captured["headers"], answer if text else json.loads(answer or b"null")

            self.limit = lambda route: None
            self.client, self.application, self.proof, self.call = client, application, me, call
            fixture = client.fixture
            self.org_admin = SimpleNamespace(**dict(zip(
                ("identifier", "csrf_token", "starts"), fixture.org_admin_session())))
            self._admin("""INSERT INTO gov.independent_delegation(tenant_id,id,expert_id,delegated_by,scope_ref,
                    auth_epoch,validity,approval_ref,may_approve,may_revoke,program_id,cohort_id,
                    covers_descendants,institutional_evidence)
                VALUES(%s,%s,%s,%s,%s,1,tstzrange(clock_timestamp()-interval '1 minute',
                    clock_timestamp()+interval '10 minutes'),%s,true,true,%s,%s,true,%s)""",
                        client.tenant_id, uuid4(), client.identities["reviewer"].user_id, fixture.reviewer,
                        client.cohort_id, uuid4(), client.program_id, client.cohort_id, b"e" * 32)
            self.expert = client.step_up(client.sign_in("reviewer"))
            check(requests)

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run, evidence=evidence or {1: MIXED})

    def _authority(self, statement, session, *values):
        with self.application(session.identifier) as db:
            return db.execute(statement, (session.identifier, session.csrf_token, *values)).fetchone()[0]

    def _decide(self, grant, operation, version, state):
        return self._authority("SELECT app.int001_authority_decide(%s,%s,'grant',%s,%s,%s,'in_scope',NULL)",
                               self.expert, grant, operation, '"%s:%s:%s"' % (grant, version, state))

    def _grant(self, scope, *, kind="aggregate_export", subject="me", approve=True):
        requested = self._authority(
            "SELECT app.int001_authority_request(%s,%s,'grant',%s,NULL,%s,%s,%s,%s,%s,%s,%s,'in_scope',NULL)",
            self.org_admin, self.client.identities[subject].user_id, kind, scope["program_id"],
            scope["cohort_id"], scope.get("group_id"), self.org_admin.starts,
            self.org_admin.starts + timedelta(minutes=15), uuid4())
        self.assertEqual(requested.get("state"), "awaiting_decision", requested)
        if approve:
            self.assertEqual(self._decide(requested["id"], "approve", 1, "awaiting_decision")["state"], "active")
        return requested["id"]

    def _revoke(self, grant):
        self.assertEqual(self._decide(grant, "revoke", 2, "active")["state"], "revoked")

    def _report(self, request):
        status, _, report = self.call("POST", "/reports", self.body(request))
        self.assertEqual((status, report["state"]), (201, "available"), report)
        return report

    def _export(self, report, grant, **options):
        return self.call("POST", "/reports/%s/exports" % report["id"],
                         {"format": "csv", "grant_id": grant}, **options)

    def _ready(self, requests):
        report = self._report(requests[1])
        return report, self._grant(report["scope"])

    def _exports(self):
        """Committed exports: rows and success events, which must always agree."""
        rows = self._count("gov.export_request")
        self.assertEqual(self._count("audit.audit_event", "event_type='export.executed'"), rows)
        return rows

    def _history(self, **options):
        """The answer without its contracted meta, which is checked here."""
        status, headers, body = self.call("GET", "/export-requests", **options)
        if status == 200:
            self.assertEqual(body.pop("meta"), {"privacy_level": "L2", "synthetic": True,
                                                "request_id": headers["x-request-id"]})
        return status, headers, body

    def _denied(self, reason, action="X"):
        return self._count("audit.audit_event", "outcome='denied' AND resource_type='R23' "
                           "AND action='%s' AND reason_code='%s'" % (action, reason))

    def _refused(self, response, status, code, reason=None, count=1):
        self.assertEqual((response[0], response[2]["code"]), (status, code))
        self.assertEqual(set(response[2]), {"code", "type", "status", "request_id", "title"})
        if reason:
            self.assertEqual(self._denied(reason), count)

    def test_export_is_the_report_and_its_digest_is_audited(self):
        def check(requests):
            report, grant = self._ready(requests)
            for number, language in enumerate(("ar", "en"), 1):
                status, headers, content = self._export(report, grant, HTTP_ACCEPT_LANGUAGE=language)
                self.assertEqual(status, 200, content)
                self.assertEqual({name: headers.get(name) for name in (
                    "content-type", "content-disposition", "cache-control", "x-content-type-options",
                    "etag", "idempotent-replayed")}, {
                        "content-type": "text/csv; charset=utf-8", "cache-control": "no-store",
                        "content-disposition": 'attachment; filename="qisha_aggregate_SYNTHETIC.csv"',
                        "x-content-type-options": "nosniff", "etag": None, "idempotent-replayed": None})
                table = report["rows"][0]
                cells = {**table["denominators"], **table["metrics"]}
                self.assertEqual((cells["A"], cells["attainment_pct"]), ({"state": "withheld"},) * 2)

                def value(name):
                    cell = cells.get(name)
                    if cell is None or cell["state"] == "withheld":
                        return "" if cell is None else "withheld"
                    return str(cell["n"]) if "n" in cell else cell["display"]

                columns = ["E", "K", "V", "A", "pair_coverage_pct", "improvement_pp",
                           "evidence_coverage_pct", "attainment_pct"]
                self.assertEqual(list(csv.reader(io.StringIO(content.decode("utf-8")))), [
                    ["data_label", "SYNTHETIC L2"], ["group", "state", *columns],
                    ["indicators", "available", *map(value, columns)]])
                digest = hashlib.sha256(content).hexdigest()
                self.assertNotIn(digest, json.dumps(headers))
                self.assertEqual(self._admin(
                    "SELECT actor_role,resource_type,action,outcome,resource_id,justification_ref::text "
                    "FROM audit.audit_event WHERE event_type='export.executed' AND reference=%s", digest),
                    [("MEOfficer", "R23", "X", "succeeded", report["id"], grant)] * number)
                self.assertEqual(self._exports(), number)
            # The file is streamed, never stored, and its digest stays in the audit.
            self.assertEqual({row[0] for row in self._admin(
                "SELECT attname::text FROM pg_attribute WHERE attrelid='gov.export_request'::regclass "
                "AND attnum>0 AND NOT attisdropped")},
                {"tenant_id", "id", "report_id", "grant_id", "actor_id", "actor_role", "requested_at"})

        self._with_app(check, evidence={1: SMALL_CELL})

    def test_only_an_active_export_grant_of_the_caller_covering_the_scope_opens_it(self):
        def check(requests):
            report, good = self._ready(requests)
            scope = report["scope"]
            other = {**scope, "group_id": requests[0]["group_id"]}
            revoked, expired = self._grant(scope), self._grant(scope)
            self._revoke(revoked)
            self._admin("UPDATE gov.scoped_grant SET validity=tstzrange(lower(validity),clock_timestamp()) "
                        "WHERE id=%s", expired)
            unusable = {"unknown": str(uuid4()), "revoked": revoked, "expired": expired,
                        "pending": self._grant(scope, approve=False), "another group": self._grant(other),
                        "another purpose": self._grant(scope, kind="individual_quality"),
                        "another person": self._grant(scope, kind="tm_individual_exception", subject="manager")}
            for number, (name, grant) in enumerate(unusable.items(), 1):
                with self.subTest(name):
                    self._refused(self._export(report, grant), 403, "forbidden", "export_grant_required", number)
            self.assertEqual(self._exports(), 0)
            cohort = self._grant({**scope, "group_id": None})
            for number, grant in enumerate((good, cohort), 1):
                self.assertEqual(self._export(report, grant)[0], 200)
                self.assertEqual(self._exports(), number)

        self._with_app(check)

    def test_role_scope_and_tenant_are_checked_before_the_grant(self):
        def check(requests):
            report, grant = self._ready(requests)
            manager = self.client.step_up(self.client.sign_in("manager"))
            for number, session in enumerate((manager, self.expert, self.org_admin), 1):
                self._refused(self._export(report, grant, session=session), 403, "forbidden", "forbidden", number)
            foreign = str(uuid4())
            self._admin("SET session_replication_role=replica; INSERT INTO gov.report_snapshot"
                        "(tenant_id,id,report_type,run_id,release_id,context,projection_sha256,created_by) "
                        "SELECT '%s','%s',report_type,run_id,release_id,context,projection_sha256,created_by "
                        "FROM gov.report_snapshot WHERE id='%s'" % (self.client.fixture.foreign, foreign, report["id"]))
            self._admin("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                        "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s AND user_id=%s AND duty='me'",
                        self.client.tenant_id, self.client.identities["me"].user_id)
            answers = [self._export({"id": identifier}, grant)
                       for identifier in (str(uuid4()), foreign, "not-a-report", report["id"])]
            for number, answer in enumerate(answers, 1):
                self._refused(answer, 404, "not_found")
                self.assertEqual(answer[1]["content-length"], answers[0][1]["content-length"])
            self.assertEqual(self._denied("not_found"), 4)
            unknown = SimpleNamespace(identifier=self.proof.identifier[::-1], csrf_token="x")
            self._refused(self._export(report, grant, session=unknown), 401, "unauthenticated")
            self.assertEqual(self._exports(), 0)

        self._with_app(check)

    def test_rows_raw_text_and_identifiers_cannot_be_requested(self):
        def check(requests):
            report, grant = self._ready(requests)
            path, good = "/reports/%s/exports" % report["id"], {"format": "csv", "grant_id": grant}
            for body in ({**good, "rows": "individual"}, {**good, "include": ["raw_text"]},
                         {**good, "columns": ["trainee_pseudo_id"]}, {**good, "tenant_id": self.client.tenant_id},
                         {**good, "sha256": "a" * 64}, {**good, "format": "xlsx"}, {"format": "csv"},
                         {**good, "grant_id": "x"}, {}, []):
                with self.subTest(body):
                    self._refused(self.call("POST", path, body), 422, "validation_failed")
            self._refused(self.call("POST", path, raw=b"{"), 400, "malformed_request")
            self._refused(self.call("POST", path, good, query="tenant=x"), 422, "validation_failed")
            self.assertEqual(self.call("GET", path)[0], 405)
            # Authority is decided before the body is read.
            self._refused(self.call("POST", path, raw=b"{", csrf=False), 403, "csrf_rejected", "csrf_rejected")
            self._refused(self.call("POST", path, raw=b"{", session=self.expert), 403, "forbidden", "forbidden")
            self.assertEqual(self._exports(), 0)

        self._with_app(check)

    def test_step_up_is_required_and_may_not_lapse_before_the_commit(self):
        def check(requests):
            from qisha.modules.m11.export_csv import render_csv
            report, grant = self._ready(requests)
            window = ("UPDATE core.session SET step_up_expires_at=clock_timestamp()+%s::interval "
                      "WHERE tenant_id=%s AND user_id=%s AND revoked_at IS NULL")
            subject = (self.client.tenant_id, self.client.identities["me"].user_id)

            def slow(*arguments):
                time.sleep(3)
                return render_csv(*arguments)

            self._admin(window, "2 seconds", *subject)
            with mock.patch(RENDER, side_effect=slow) as render:
                self._refused(self._export(report, grant), 403, "reauth_required", "step_up_required")
            render.assert_called_once()
            with mock.patch(RENDER) as render:
                self._refused(self._export(report, grant), 403, "reauth_required", "step_up_required", 2)
            render.assert_not_called()
            self._admin(window, "2 minutes", *subject)
            self._admin("UPDATE gov.scoped_grant SET validity=tstzrange(lower(validity),"
                        "clock_timestamp()+interval '2 seconds') WHERE id=%s", grant)
            with mock.patch(RENDER, side_effect=slow) as render:
                self._refused(self._export(report, grant), 403, "forbidden", "export_grant_required")
            render.assert_called_once()
            self.assertEqual(self._exports(), 0)

        self._with_app(check)

    def test_a_revocation_during_an_export_waits_and_closes_the_next_one(self):
        def check(requests):
            from qisha.modules.m11.export_csv import render_csv
            report, grant = self._ready(requests)
            finished, waited = threading.Event(), []

            def revoke():
                self._revoke(grant)
                finished.set()

            worker = threading.Thread(target=revoke)

            def during(*arguments):
                worker.start()
                waited.append(finished.wait(2))
                return render_csv(*arguments)

            with mock.patch(RENDER, side_effect=during):
                self.assertEqual(self._export(report, grant)[0], 200)
            worker.join(30)
            self.assertEqual((waited, finished.is_set()), ([False], True))
            self._refused(self._export(report, grant), 403, "forbidden", "export_grant_required")
            self.assertEqual(self._exports(), 1)

        self._with_app(check)

    def _nothing_after(self, change, evidence=None):
        def check(requests):
            report, grant = self._ready(requests)
            change(requests[1]["run_id"])
            with mock.patch(RENDER) as render:
                self._refused(self._export(report, grant), 409, "state_conflict", "report_withheld")
            render.assert_not_called()
            self.assertEqual(self._exports(), 0)

        self._with_app(check, evidence=evidence)

    def test_a_stale_run_exports_nothing(self):
        self._nothing_after(self._stale)

    def test_a_raised_threshold_exports_nothing(self):
        # Groups of ten satisfy the raised threshold, so only the release differs.
        self._nothing_after(self._raise_k, evidence={1: MIXED * 2})

    def test_an_incomplete_history_exports_nothing(self):
        self._nothing_after(lambda run: self._admin(
            "UPDATE m11_private.release_history SET state='incomplete' WHERE tenant_id=%s", self.client.tenant_id))

    def test_a_changed_context_exports_nothing(self):
        self._nothing_after(lambda run: self._admin(
            "UPDATE core.cohort SET period=daterange(lower(period),upper(period)+1) WHERE tenant_id=%s AND id=%s",
            self.client.tenant_id, self.client.cohort_id))

    def test_the_database_accepts_only_the_stored_projection_and_a_labelled_file(self):
        import psycopg

        def check(requests):
            from qisha.modules.m11 import export_postgres
            report, grant = self._ready(requests)
            real, sent = export_postgres._call, []

            def spy(sql, statement, *values):
                if "m11_commit_export" in statement:
                    sent.append(values)
                return real(sql, statement, *values)

            with mock.patch.object(export_postgres, "_call", side_effect=spy):
                self.assertEqual(self._export(report, grant)[0], 200)
            *_, projection, content = sent[0]

            def commit(projection, content, grant=grant, change=None):
                with self.application(self.proof.identifier) as db:
                    return db.execute("SELECT app.m11_commit_export(%s,%s,%s,%s,%s,%s)", (
                        self.proof.identifier, self.proof.csrf_token, report["id"], grant,
                        projection, content)).fetchone()[0]

            self.assertEqual(set(commit(projection, content)), {"id"})
            tampered = projection.replace('"n":15', '"n":16')
            self.assertNotEqual(tampered, projection)
            for number, (values, name) in enumerate((((tampered, content), "values"), ((None, content), "projection"),
                                                     ((projection, None), "file")), 1):
                with self.subTest(name):
                    self.assertEqual(commit(*values), {"refusal": "report_withheld"})
                    self.assertEqual(self._denied("report_withheld"), number)
            self.assertEqual(commit(projection, content, grant=None), {"refusal": "export_grant_required"})
            denied = psycopg.errors.InsufficientPrivilege
            with self.assertRaises(denied):
                commit(projection, content.replace(b"SYNTHETIC L2", b"PRODUCTION"))
            self._stale(requests[1]["run_id"])
            # Without the replay of the caller, the database still refuses a stale run.
            self.assertEqual(commit(projection, content), {"refusal": "report_withheld"})
            for statement in ("SELECT * FROM gov.export_request", "DELETE FROM gov.export_request",
                              "INSERT INTO gov.export_request(tenant_id) VALUES(app.current_tenant())",
                              "SELECT m11_private.refuse_export(NULL,NULL,'x','X','y')"):
                with self.subTest(statement), self.assertRaises(denied):
                    with self.application(self.proof.identifier) as db:
                        db.execute(statement)
            with self.assertRaises(psycopg.errors.RaiseException):
                self._admin("UPDATE gov.export_request SET actor_role=actor_role")
            other = self._grant(report["scope"], kind="individual_quality")
            with self.assertRaises(psycopg.errors.CheckViolation):
                self._admin("INSERT INTO gov.export_request SELECT tenant_id,gen_random_uuid(),report_id,%s,"
                            "actor_id,actor_role,clock_timestamp() FROM gov.export_request LIMIT 1", other)
            self.assertEqual(self._exports(), 2)

        self._with_app(check)

    def test_the_definer_functions_are_closed_and_pinned(self):
        def check(requests):
            rows = self._admin("""SELECT p.proname::text, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner)::text,
                       has_function_privilege('public',p.oid,'EXECUTE'), has_function_privilege('qisha_app',p.oid,'EXECUTE')
                  FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                 WHERE n.nspname IN ('app','m11_private') AND p.proname LIKE '%%export%%' AND %s""", True)
            self.assertEqual({row[0] for row in rows}, {
                "m11_authorize_export", "m11_commit_export", "m11_list_exports", "refuse_export", "refuse_report_export",
                "check_export_grant"})
            for name, definer, config, owner, everyone, application in rows:
                with self.subTest(name):
                    self.assertEqual((config, owner, everyone), (["search_path=pg_catalog"], "qisha_f05_03_owner", False))
                    self.assertEqual((definer, application), (name.startswith("m11_"),) * 2)
            self.assertEqual(self._admin("SELECT relrowsecurity,relforcerowsecurity FROM pg_class "
                                         "WHERE oid='gov.export_request'::regclass"), [(True, True)])

        self._with_app(check)

    def test_a_failed_commit_releases_no_byte(self):
        def check(requests):
            report, grant = self._ready(requests)
            drop = ("DROP TRIGGER IF EXISTS fail_commit ON gov.export_request; "
                    "DROP FUNCTION IF EXISTS public.fail_export_commit()")
            self.addCleanup(self._admin, drop)
            self._admin("CREATE FUNCTION public.fail_export_commit() RETURNS trigger LANGUAGE plpgsql "
                        "AS $$ BEGIN RAISE EXCEPTION 'secret detail'; END $$; "
                        "CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON gov.export_request "
                        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fail_export_commit()")
            response = self._export(report, grant)
            self._refused(response, 503, "unavailable")
            self.assertNotIn("secret", json.dumps(response[2]))
            self.assertEqual(self._exports(), 0)
            self._admin(drop)
            self.assertEqual(self._export(report, grant)[0], 200)

        self._with_app(check)

    def test_concurrent_calls_under_one_key_are_separate_audited_exports(self):
        def check(requests):
            # API-RP-04: no replay, because no file is stored. A sent key changes nothing.
            report, grant = self._ready(requests)
            key, answers = str(uuid4()), []
            threads = [threading.Thread(target=lambda: answers.append(
                self._export(report, grant, HTTP_IDEMPOTENCY_KEY=key))) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            self.assertEqual([answer[0] for answer in answers], [200] * 3)
            self.assertEqual({answer[2] for answer in answers}, {answers[0][2]})
            self.assertFalse(any("idempotent-replayed" in answer[1] for answer in answers))
            self.assertEqual(self._exports(), 3)
            # The report was released once and only replayed since.
            self.assertEqual(self._count("audit.audit_event", "event_type='disclosure.release_decision'"), 1)

        self._with_app(check)

    def test_formula_labels_are_neutralized_in_the_committed_file(self):
        def check(requests):
            from qisha.modules.m11 import export_postgres
            report, grant = self._ready(requests)
            real = export_postgres.read_in_transaction
            for language, label in (("ar", "=مجموع(أ١)"), ("en", "@SUM(A1)")):
                def labelled(*arguments, **options):
                    outcome = real(*arguments, **options)
                    outcome.payload["rows"][0]["section_ref"] = label
                    return outcome

                with mock.patch.object(export_postgres, "read_in_transaction", side_effect=labelled):
                    status, _, content = self._export(report, grant, HTTP_ACCEPT_LANGUAGE=language)
                self.assertEqual(status, 200)
                cells = [cell for row in csv.reader(io.StringIO(content.decode("utf-8"))) for cell in row]
                self.assertIn("'" + label, cells)
                self.assertNotIn(label, cells)
                self.assertEqual(self._count("audit.audit_event", "reference='%s'" % hashlib.sha256(
                    content).hexdigest()), 1)

        self._with_app(check)

    def test_a_limited_session_is_refused_and_audited(self):
        def check(requests):
            report, grant = self._ready(requests)
            routes = []
            self.limit = lambda route: routes.append(route) or 7
            with mock.patch(RENDER) as render:
                refused = self._export(report, grant)
            render.assert_not_called()
            self._refused(refused, 429, "rate_limited", "rate_limited")
            self.assertEqual(refused[1]["retry-after"], "7")
            self._refused(self._history(), 429, "rate_limited")
            self.assertEqual(self._denied("rate_limited", "R"), 1)
            self.assertEqual(routes, [("POST", "/api/v1/reports/{id}/exports"), ("GET", "/api/v1/export-requests")])
            unknown = SimpleNamespace(identifier=self.proof.identifier[::-1], csrf_token="x")
            self._refused(self._export(report, grant, session=unknown), 401, "unauthenticated")
            self.limit = lambda route: 0
            self._refused(self._export(report, grant), 503, "unavailable")
            self.assertEqual(self._exports(), 0)
            self.limit = lambda route: None
            self.assertEqual(self._export(report, grant)[0], 200)

        self._with_app(check)

    def _two_reports(self, requests):
        """One export of each report, in the order of the history."""
        reports = [self._report(request) for request in requests]
        for report in reports:
            self.assertEqual(self._export(report, self._grant(report["scope"]))[0], 200)
        rows = self._history()[2]["data"]
        by_id = {report["id"]: report for report in reports}
        return rows, [by_id[row["report_id"]] for row in rows]

    def test_history_leaves_out_a_report_that_its_read_withholds(self):
        def check(requests):
            from qisha.modules.m11 import release_postgres
            rows, reports = self._two_reports(requests)
            real = release_postgres.member_evidence
            for hidden in (0, 1):
                broken = reports[hidden]["context"]["run_ref"]

                def evidence(request, row):
                    if request["run_id"] == broken:
                        raise ValueError("release_evidence_mismatch")
                    return real(request, row)

                with self.subTest(hidden=hidden), mock.patch.object(
                        release_postgres, "member_evidence", side_effect=evidence):
                    self.assertEqual(self.call("GET", "/reports/" + reports[hidden]["id"])[2], {"state": "withheld"})
                    # Neither an empty page nor "there is more" says that another export exists.
                    for session in (self.proof, self.org_admin):
                        for query in ("limit=200", "limit=1"):
                            self.assertEqual(self._history(session=session, query=query)[2],
                                             {**EMPTY, "data": [rows[1 - hidden]]})
                    # Too many reports that the ledger shows and the replay does not: a fault, not a page.
                    with mock.patch("qisha.modules.m11.export_postgres._MAX_WITHHELD", 0, create=True), \
                            self.assertLogs("qisha.modules.m11.export_postgres", "ERROR") as logs:
                        self._refused(self._history(query="limit=200"), 503, "unavailable")
                    self.assertNotIn(reports[hidden]["id"], str(logs.output))

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_history_replays_each_report_once_and_a_bounded_number_of_them(self):
        def check(requests):
            rows, reports = self._two_reports(requests)
            grant = self._grant(reports[0]["scope"])
            for _ in range(3):
                self.assertEqual(self._export(reports[0], grant)[0], 200)
            accesses = self._source_events()[0]
            rows = self._history()[2]["data"]
            self.assertEqual((len(rows), rows), (5, sorted(rows, key=lambda row: row["id"])))
            self.assertEqual(self._source_events()[0], accesses + 2)
            for bound, limit in ((50, 2), (1, 200), (1, 1)):
                with self.subTest(bound=bound, limit=limit), mock.patch(
                        "qisha.modules.m11.export_postgres._MAX_EXAMINED", bound):
                    seen, query = [], "limit=%d" % limit
                    while query:
                        before = self._source_events()[0]
                        page = self._history(query=query)[2]
                        self.assertLessEqual(self._source_events()[0] - before, 2)
                        self.assertTrue(page["data"])
                        seen += page["data"]
                        self.assertEqual(page["page"]["next_cursor"],
                                         seen[-1]["id"] if page["page"]["has_more"] else None)
                        query = page["page"]["has_more"] and "limit=%d&cursor=%s" % (limit, seen[-1]["id"])
                    self.assertEqual(seen, rows)

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_history_shows_own_metadata_and_only_reports_still_shown(self):
        def check(requests):
            reports = [self._report(request) for request in requests]
            grants = [self._grant(report["scope"]) for report in reports]
            for report, grant in zip(reports, grants):
                self.assertEqual(self._export(report, grant)[0], 200)
            status, headers, listed = self._history()
            self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
            self.assertEqual({(row["report_id"], row["grant_id"], row["actor_role"]) for row in listed["data"]},
                             {(report["id"], grant, "MEOfficer") for report, grant in zip(reports, grants)})
            for row in listed["data"]:
                self.assertEqual(set(row), {"id", "report_id", "grant_id", "at", "actor_role"})
                self.assertRegex(row["at"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
            self.assertEqual(listed["page"], EMPTY["page"])
            first = self._history(query="limit=1")[2]
            self.assertEqual(first, {"data": listed["data"][:1], "page": {
                "has_more": True, "next_cursor": listed["data"][0]["id"]}})
            self.assertEqual(self._history(query="limit=1&cursor=" + first["page"][
                "next_cursor"])[2], {**EMPTY, "data": listed["data"][1:]})
            self.assertEqual(self._history(session=self.org_admin)[2], listed)
            for number, name in enumerate(("manager", "reviewer"), 1):
                refusal = self._history(session=self.client.sign_in(name))
                self._refused(refusal, 403, "forbidden")
                self.assertEqual(self._denied("forbidden", "R"), number)
            for query in ("limit=0", "cursor=x", "actor_id=" + str(uuid4())):
                self._refused(self._history(query=query), 422, "validation_failed")
            self.assertEqual(self.call("POST", "/export-requests", {})[0], 405)
            # Another person's exports are theirs: this officer has made none.
            self._admin("SET session_replication_role=replica; UPDATE gov.export_request SET actor_id='%s' "
                        "WHERE report_id='%s'" % (self.client.identities["manager"].user_id, reports[0]["id"]))
            own = [row for row in listed["data"] if row["report_id"] == reports[1]["id"]]
            self.assertEqual(self._history()[2], {**EMPTY, "data": own})
            self._stale(requests[1]["run_id"])
            self.assertEqual(self._history()[2], EMPTY)
            kept = [row for row in listed["data"] if row["report_id"] == reports[0]["id"]]
            self.assertEqual(self._history(session=self.org_admin)[2], {**EMPTY, "data": kept})

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_history_replays_no_report_that_the_ledger_already_hides(self):
        def check(requests):
            self._two_reports(requests)
            accesses = self._source_events()[0]
            self._admin("UPDATE core.cohort SET period=daterange(lower(period),upper(period)+1) "
                        "WHERE tenant_id=%s AND id=%s", self.client.tenant_id, self.client.cohort_id)
            self.assertEqual(self._history(query="limit=1")[2], EMPTY)
            self.assertEqual(self._source_events()[0], accesses)

        self._with_app(check, evidence={0: MIXED, 1: MIXED})

    def test_a_refused_export_names_the_report_and_the_release_it_rests_on(self):
        def check(requests):
            report, grant = self._ready(requests)
            release = str(self._admin("SELECT release_id FROM gov.report_snapshot WHERE id=%s", report["id"])[0][0])
            unknown = str(uuid4())
            self._revoke(grant)
            self._refused(self._export(report, grant), 403, "forbidden", "export_grant_required")
            self._refused(self._export({"id": unknown}, grant), 404, "not_found", "not_found")
            self.limit = lambda route: 7
            self._refused(self._export(report, grant), 429, "rate_limited", "rate_limited")
            recorded = lambda reason: self._admin(
                "SELECT jsonb_build_array(resource_id,reference,policy_version) FROM audit.audit_event WHERE "
                "outcome='denied' AND resource_type='R23' AND reason_code=%s AND tenant_id=%s",
                reason, self.client.tenant_id)[0][0]
            self.assertEqual(recorded("export_grant_required"), [report["id"], release, "qisha-access-matrix-1.0.0"])
            self.assertEqual(recorded("not_found"), [unknown, None, "qisha-access-matrix-1.0.0"])
            self.assertEqual(recorded("rate_limited"), [report["id"], None, "qisha-access-matrix-1.0.0"])

        self._with_app(check)

    def test_history_closes_with_the_duty(self):
        def check(requests):
            report, grant = self._ready(requests)
            self.assertEqual(self._export(report, grant)[0], 200)
            self._revoke(grant)
            self.assertEqual(len(self._history()[2]["data"]), 1)
            self._admin("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),"
                        "revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s AND user_id=%s AND duty='me'",
                        self.client.tenant_id, self.client.identities["me"].user_id)
            self.assertEqual(self._history()[2], EMPTY)

        self._with_app(check)
