"""S4 Batch 2 verify-first evidence for AC-210/228/248/274."""

import copy
import json
import os
import logging
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m11.export import render_csv
from qisha.modules.m11.report import ReportError, ReportService
from tests.test_s3_bl_020_export import GRANT_ID, ME, REQUEST, SOURCE, make_export, valid_projection
from tests import test_f05_06_import_gate as import_gate_fixture
from tests.test_s2_bl_015_triage import ME as TRIAGE_ME, make_service
from qisha.modules.m05.http import application as import_application
from qisha.modules.m07.triage import TriageError


class Ac274OutputSafetyTests(unittest.TestCase):
    def test_secret_pattern_label_fails_closed_without_echo(self):
        projection = valid_projection()
        synthetic = "password=synthetic-l2-value"
        projection["labels"]["pair_coverage_pct"] = synthetic
        with self.assertNoLogs(level=logging.DEBUG):
            with self.assertRaises(ReportError) as caught:
                render_csv(projection)
        self.assertEqual(caught.exception.status, 422)
        self.assertNotIn(synthetic, str(caught.exception))
        self.assertNotIn("synthetic-l2-value", repr(caught.exception.__dict__))

    def test_secret_pattern_display_text_fails_closed(self):
        projection = copy.deepcopy(valid_projection())
        # display_text is constrained to the proved percentage in the
        # renderer; a secret-shaped value must never be released.
        projection["metrics"]["pair_coverage_pct"]["display_text"] = \
            "token=synthetic-l2-value"
        with self.assertRaises(ReportError):
            render_csv(projection)

    def test_export_service_denies_secret_label_and_audits_safely(self):
        service, report, committed, denials = make_export()
        synthetic = "password=synthetic-l2-value"
        # Replace only the projection label in the proved snapshot;
        # grant/scope validation remains the real fixture path.
        original = service.reports.visible_snapshot

        def visible(principal, report_id):
            snapshot = original(principal, report_id)
            if snapshot is None:
                return None
            rec, proj = snapshot
            proj = copy.deepcopy(proj)
            proj["labels"]["pair_coverage_pct"] = synthetic
            return rec, proj

        service.reports.visible_snapshot = visible
        with self.assertNoLogs(level=logging.DEBUG):
            with self.assertRaises(ReportError) as caught:
                service.export(ME, report["id"],
                               {"format": "csv", "grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(committed, [])
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["action"], "export.denied")
        self.assertNotIn(synthetic, repr(denials))
    def test_secret_pattern_report_projection_refused_before_commit(self):
        for field, value in (("skill_code", "api-key"),
                             ("source_refs", ["password"])):
            with self.subTest(field=field):
                source_data = copy.deepcopy(SOURCE)
                source_data[field] = value

                class Source:
                    def load_report_source(self, principal, request):
                        return copy.deepcopy(source_data)

                commits = []
                service = ReportService(
                    Source(), permit=lambda *args: True,
                    proof_key="test-proof-key",
                    disclosure_proof=lambda scope: True,
                    commit_report=lambda *args: commits.append(args),
                    commit_reproduction=lambda *args: None)
                with self.assertNoLogs(level=logging.DEBUG):
                    with self.assertRaises(ReportError) as caught:
                        service.create(ME, REQUEST, idempotency_key="k-secret")
                self.assertEqual(caught.exception.status, 422)
                self.assertNotIn(value if isinstance(value, str) else value[0],
                                 str(caught.exception))
                self.assertEqual(commits, [])
                self.assertEqual(service.reports, {})

    def test_stored_secret_projection_not_visible_on_read(self):
        service, report, _committed, _denials = make_export()
        record = service.reports.reports[report["id"]]
        record["projection"]["source_refs"] = ["password"]
        with self.assertRaises(ReportError) as caught:
            service.reports.get_report(ME, report["id"])
        self.assertEqual(caught.exception.status, 404)
        self.assertIsNone(
            service.reports.visible_snapshot(ME, report["id"]))


class Ac210CollisionTests(unittest.TestCase):
    def test_tr001_collision_returns_only_authenticated_institution(self):
        program = str(uuid.UUID(int=210))
        cohort = str(uuid.UUID(int=211))
        rows = [
            {"tenant_id": "tenant-a", "program_id": program,
             "cohort_id": cohort, "id": str(uuid.UUID(int=212)),
             "trainee_pseudo_id": "TR-001", "status": "incomplete",
             "marker": "institution-a"},
            {"tenant_id": "tenant-b", "program_id": program,
             "cohort_id": cohort, "id": str(uuid.UUID(int=213)),
             "trainee_pseudo_id": "TR-001", "status": "incomplete",
             "marker": "institution-b"},
        ]

        class Store:
            def trainees(self, scope, prefix=None, limit=200, after=None):
                return [dict(row) for row in rows
                        if row["tenant_id"] == scope["tenant_id"]
                        and row["program_id"] == scope["program_id"]
                        and row["cohort_id"] == scope["cohort_id"]
                        and (prefix is None or
                             row["trainee_pseudo_id"].startswith(prefix))
                        and (after is None or
                             row["trainee_pseudo_id"] > after)][:limit]

            def read(self, scope, batch_id=None, view="summary"):
                return [{"id": row["id"], "marker": row["marker"],
                         "permitted_cells": {
                             "trainee_pseudo_id": row["trainee_pseudo_id"]}}
                        for row in rows
                        if row["tenant_id"] == scope["tenant_id"]]

        def scope(env, _resource):
            return {"tenant_id": env.get("HTTP_X_TENANT", "tenant-a"),
                    "program_id": program, "cohort_id": cohort}

        app = import_application(lambda env, action, batch: Store(),
                                 scope, lambda env, batch: None)
        server = make_server(
            "127.0.0.1", 0, app,
            handler_class=type("Q", (WSGIRequestHandler,),
                               {"log_message": lambda *a: None}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            for prefix in ("TR-001", "TR-0"):
                request = urllib.request.Request(
                    f"{base}/api/v1/programs/{program}/trainees"
                    f"?pseudo_id_prefix={prefix}&limit=1",
                    headers={"x-tenant": "tenant-a"})
                try:
                    with urllib.request.urlopen(request) as response:
                        body = json.loads(response.read())
                        status = response.status
                except urllib.error.HTTPError as error:
                    status = error.code
                    body = json.loads(error.read() or b"{}")
                    error.close()
                self.assertEqual(status, 200, body)
                self.assertEqual(len(body["data"]), 1)
                self.assertEqual(body["data"][0]["marker"], "institution-a")
                self.assertEqual(body["page"],
                                 {"has_more": False, "next_cursor": None})
                serialized = json.dumps(body)
                self.assertNotIn("institution-b", serialized)
                self.assertNotIn('"count"', serialized)
                self.assertNotIn('"total"', serialized)
            batch = str(uuid.UUID(int=214))
            request = urllib.request.Request(
                f"{base}/api/v1/import-batches/{batch}/records"
                "?pseudo_id_prefix=TR-001&limit=1",
                headers={"x-tenant": "tenant-a"})
            with urllib.request.urlopen(request) as response:
                body = json.loads(response.read())
            self.assertEqual([row["marker"] for row in body["data"]],
                             ["institution-a"])
            self.assertEqual(body["page"],
                             {"has_more": False, "next_cursor": None})
        finally:
            server.shutdown()
            server.server_close()


class Ac228RedactionTests(unittest.TestCase):
    def test_identity_feedback_without_evidence_rejected_before_storage(self):
        fixture = import_gate_fixture.ImportGateTests()
        fixture.setUp()
        fixture.template["fields"]["feedback_text"] = {
            "classification": "required", "type": "text_redacted"}
        marker = "Synthetic Person synthetic@example.invalid"
        body = ("pseudo_id,raw_score,feedback_text\n"
                f"SYN-L2-913,07.50,{marker}\n").encode()
        response = fixture.upload(body)
        fixture.assert_rejected(
            response, None, code="IMP-REJ-REDACTION-EVIDENCE",
            column_position=None)
        fixture.read_upload.assert_not_called()
        self.assertNotIn(marker, repr(response))
        self.assertNotIn(marker, repr(fixture.writes.mock_calls))
        self.assertNotIn(marker, repr(fixture.policy_events))


class Ac248MachineTagTests(unittest.TestCase):
    def test_machine_tag_file_rejected_and_no_label_created(self):
        fixture = import_gate_fixture.ImportGateTests()
        fixture.setUp()
        fixture.template["fields"].update({
            "theme_code": {"classification": "required", "type": "code"},
            "label_source": {"classification": "required", "type": "code"},
            "confidence": {"classification": "required", "type": "decimal"},
        })
        body = (b"pseudo_id,raw_score,theme_code,label_source,confidence\n"
                b"SYN-L2-913,07.50,assessment,model,0.99\n")
        response = fixture.upload(body)
        fixture.assert_no_writes()
        self.assertEqual(response["status"], 422)
        self.assertEqual(
            [(reason["code"], reason["column_position"])
             for reason in response["rejection"]["reasons"]],
            [("IMP-REJ-PROHIBITED-FIELD", 4),
             ("IMP-REJ-PROHIBITED-FIELD", 5)])
        self.assertEqual(response["rejection"]["persisted"],
                         {"staged_records": 0, "quarantined": 0,
                          "committed": 0})

        service, store, events = make_service()
        with self.assertRaises(TriageError) as caught:
            service.label(
                TRIAGE_ME, "r0",
                {"theme_code": "assessment",
                 "taxonomy_version": "tax-v1",
                 "label_source": "model", "confidence": "0.99"},
                idempotency_key="ac248", if_match='"1"')
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(store.labels_for("r0"), ())
        self.assertIn("nlp.activation_refused",
                      [event["action"] for event in events])

@unittest.skipUnless(os.getenv("QISHA_BATCH2_PG") == "1",
                     "requires disposable PostgreSQL Batch 2 runner")
class Ac210PostgresTests(unittest.TestCase):
    """Real Store.trainees SQL/RLS collision evidence.

    The roster schema requires L2-PSEUDO-* identifiers, so the PG
    collision uses L2-PSEUDO-TR-001 in both institutions; the HTTP
    scenario above uses the AC's literal TR-001.
    """

    @classmethod
    def setUpClass(cls):
        from tests import test_s1_bl_025_postgres as fixture
        cls.fixture_module = fixture
        fixture.StorageTests.setUpClass()

    def setUp(self):
        fixture = self.fixture_module.StorageTests()
        fixture.setUp()
        self.fixture = fixture
        import test_f05_03_postgres as pg
        self.pg = pg
        program = fixture.scope["program_id"]
        cohort = fixture.scope["cohort_id"]
        group = str(uuid.UUID(int=220))
        roster = str(uuid.UUID(int=221))
        trainee = str(uuid.UUID(int=222))
        member = str(uuid.UUID(int=223))
        freezer = str(uuid.UUID(int=224))
        statements = []
        for tenant in (pg.TENANT_A, pg.TENANT_B):
            statements.append(f"""
                INSERT INTO core.cohort_group VALUES
                    ('{tenant}', '{program}', '{cohort}', '{group}');
                INSERT INTO core.trainee_in_program VALUES
                    ('{tenant}', '{program}', '{trainee}',
                     'L2-PSEUDO-TR-001');
                INSERT INTO core.roster_version
                    (tenant_id, program_id, cohort_id, group_id, id)
                    VALUES ('{tenant}', '{program}', '{cohort}',
                            '{group}', '{roster}');
                INSERT INTO core.roster_membership VALUES
                    ('{tenant}', '{program}', '{roster}', '{member}',
                     '{trainee}', true);
                UPDATE core.roster_version
                   SET version = 2, frozen_at = clock_timestamp(),
                       frozen_by = '{freezer}'
                 WHERE tenant_id = '{tenant}' AND id = '{roster}';
            """)
        fixture.db.rows(pg.ADMIN, "\n".join(statements))
        self.trainee = trainee

    def test_store_trainees_filters_collision_before_return(self):
        for prefix in ("L2-PSEUDO-TR-001", "L2-PSEUDO-TR-0"):
            rows = self.fixture.store.trainees(
                self.fixture.scope, prefix, limit=201)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], self.trainee)
            self.assertEqual(rows[0]["trainee_pseudo_id"],
                             "L2-PSEUDO-TR-001")


if __name__ == "__main__":
    unittest.main()
