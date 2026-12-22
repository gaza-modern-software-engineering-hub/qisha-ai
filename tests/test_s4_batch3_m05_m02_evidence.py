"""S4 Batch 3 G3/G4 evidence: M05 import + M02 policy/isolation.

Synthetic L2 only.  Each test names the AC it evidences; private
specification text is paraphrased, never copied.
"""

import json
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from dataclasses import replace
from hashlib import sha256
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m01.contracts import Role
from qisha.modules.m02 import policy
from qisha.modules.m02.policy import (
    Action, ConfigRevision, Decision, FeatureFlags, GrantStatus,
    GrantType, Principal, ReasonCode, Resource, authorize,
    review_config_revision)
from qisha.modules.m05.http import application as import_application
from contextlib import contextmanager

from qisha.modules.m05.lifecycle import (
    Batch, Finding, fingerprint, finish, reconcile, request)
from qisha.modules.m05.storage import Store as ImportStore
from qisha.modules.m05.validation import validate_observation
from qisha.modules.m05.worker import diagnostic_rows
from qisha.modules.m11.report import ReportError, ReportService
from qisha.modules.m14.lifecycle import LifecycleService
from qisha.modules.m15.numbers import parse_number
from tests import test_f05_05_policy as pf
from tests import test_f05_06_import_gate as ig
from tests import test_s1_bl_024_program_read_isolation as iso


def serve(app):
    server = make_server(
        "127.0.0.1", 0, app,
        handler_class=type("Q", (WSGIRequestHandler,),
                           {"log_message": lambda *a: None}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def http_get(base, path):
    try:
        with urllib.request.urlopen(base + path) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read() or b"{}")


def observation(**overrides):
    row = dict(trainee_pseudo_id="SYN-L2-913", occasion="post",
               instrument_code="test", instrument_version="v1",
               attempt_seq="1", raw_score="7.50",
               result_status="submitted",
               assessment_timestamp="2030-01-01T10:00:00Z",
               item_code="", assessor_ref="")
    row.update(overrides)
    return validate_observation(
        row, eligible={"SYN-L2-913": "membership"},
        instrument=("test", "v1"), occurrences={"post": "one"},
        items={"I1"}, assessors={"A1"}, bounds=(0, 10),
        parse=parse_number, separator=".")


class ImportEvidenceTests(unittest.TestCase):
    def fixture(self):
        fixture = ig.ImportGateTests()
        fixture.setUp()
        return fixture

    def test_ac106_bad_values_status_reason_column_enumerated(self):
        cases = [
            ({"trainee_pseudo_id": "other"}, "EX-NOT-ELIGIBLE",
             "trainee_pseudo_id"),
            ({"instrument_version": "v2"}, "IMP-ROW-UNKNOWN-INSTRUMENT",
             "instrument_code"),
            ({"occasion": "mid"}, "IMP-ROW-UNKNOWN-OCCURRENCE", "occasion"),
            ({"item_code": "IX"}, "IMP-ROW-UNKNOWN-ITEM", "item_code"),
            ({"assessor_ref": "AX"}, "IMP-ROW-TYPE-INVALID", "assessor_ref"),
            ({"attempt_seq": "0"}, "IMP-ROW-ATTEMPT-INVALID", "attempt_seq"),
            ({"assessment_timestamp": "2030-01-01T10:00"},
             "IMP-ROW-DATE-AMBIGUOUS", "assessment_timestamp"),
            ({"assessment_timestamp": "not-a-date"},
             "IMP-ROW-DATE-INVALID", "assessment_timestamp"),
            ({"result_status": "bogus"}, "IMP-ROW-ENUM-INVALID",
             "result_status"),
            ({"raw_score": "7,50"}, "EX-AMBIGUOUS-DECIMAL", "raw_score"),
            ({"raw_score": "11"}, "EX-INVALID-RANGE", "raw_score"),
        ]
        for overrides, reason, column in cases:
            with self.subTest(reason=reason):
                finding = observation(**overrides)
                self.assertEqual(finding.status, "rejected")
                self.assertEqual(finding.reason, reason)
                self.assertEqual(finding.column, column)
        missing = observation(raw_score="")
        self.assertEqual((missing.status, missing.reason, missing.column),
                         ("missing_incomplete", "EX-MISSING-POST",
                          "raw_score"))
        self.assertEqual(observation().status, "accepted")

    def test_ac107_diagnostics_http_row_column_reason_fate_totals(self):
        findings = [observation(),
                    observation(raw_score="11"),
                    observation(raw_score="", attempt_seq="2"),
                    observation(),
                    observation(trainee_pseudo_id="other")]
        result = reconcile(findings, read=5, trailing=0)
        codes = [None, "EX-INVALID-RANGE", "EX-MISSING-POST",
                 "EX-DUP-IDENTICAL", "EX-NOT-ELIGIBLE"]
        diagnostics = diagnostic_rows(findings, result, codes)
        self.assertEqual(sum(dict(result.counts).values()), 5)
        self.assertEqual(
            [(d["row_locator"], d["column_position"],
              d["permitted_header"], d["reason_code"], d["fate"])
             for d in diagnostics],
            [(2, 6, "raw_score", "EX-INVALID-RANGE", "rejected"),
             (3, 6, "raw_score", "EX-MISSING-POST", "missing_incomplete"),
             (4, 1, "trainee_pseudo_id", "EX-DUP-IDENTICAL",
              "duplicate_collapsed"),
             (5, 1, "trainee_pseudo_id", "EX-NOT-ELIGIBLE", "rejected")])
        shuffled = diagnostic_rows(
            findings, result, codes,
            header_order=["raw_score", "trainee_pseudo_id",
                          "occasion"])
        self.assertEqual(
            [(d["row_locator"], d["column_position"],
              d["permitted_header"]) for d in shuffled],
            [(2, 1, "raw_score"), (3, 1, "raw_score"),
             (4, 2, "trainee_pseudo_id"),
             (5, 2, "trainee_pseudo_id")])
        batch = str(uuid.UUID(int=107))

        class Store:
            def read(self, scope, batch_id=None, view="summary"):
                if view == "diagnostics":
                    return diagnostics
                return {"id": batch_id, "state": "validated",
                        "fate_counts": dict(result.counts)}

        app = import_application(
            lambda env, action, b: Store(),
            lambda env, b: {"program_id": "p", "cohort_id": "c"},
            lambda env, b: None)
        server, base = serve(app)
        try:
            status, body = http_get(
                base, f"/api/v1/import-batches/{batch}/diagnostics")
            self.assertEqual(status, 200, body)
            self.assertEqual(body["data"], diagnostics)
            status, filtered = http_get(
                base, f"/api/v1/import-batches/{batch}/diagnostics"
                      "?fate=rejected")
            self.assertEqual(status, 200, filtered)
            self.assertEqual([d["row_locator"] for d in filtered["data"]],
                             [2, 5])
            status, summary = http_get(
                base, f"/api/v1/import-batches/{batch}")
            self.assertEqual(status, 200, summary)
            self.assertEqual(sum(summary["fate_counts"].values()), 5)
        finally:
            server.shutdown()
            server.server_close()

    def test_ac107_storage_diagnostics_projection_real_store(self):
        batch = str(uuid.UUID(int=107))
        validation = {
            "result": {"counts": {"accepted": 1, "rejected": 1},
                       "fates": ["accepted", "rejected"]},
            "reasons": [None, "EX-INVALID-RANGE"],
            "diagnostics": [{
                "row_locator": 2, "column_position": 6,
                "permitted_header": "raw_score",
                "reason_code": "EX-INVALID-RANGE",
                "fate": "rejected", "severity": "error"}]}

        class Cursor:
            def __init__(self, rows):
                self.rows = rows

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def fetchall(self):
                return self.rows

            def __iter__(self):
                return iter(self.rows)

        class FakeDb:
            @contextmanager
            def transaction(self):
                yield

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=()):
                if "current_tenant" in sql:
                    return Cursor([("t1",)])
                if "import_actor" in sql:
                    return Cursor([("me1",)])
                if "source_record" in sql:
                    return Cursor([("r1", 1, {}), ("r2", 2, {})])
                if "import_batch" in sql:
                    return Cursor([(
                        batch, "validated", 3, "tpl", "T-08", "sha",
                        validation, None, None, 2, 0, None)])
                raise AssertionError(sql)

        store = ImportStore(
            connect=FakeDb,
            authority=lambda db, scope, action: ("t1", "me1"),
            audit=None, current=lambda *args: True)
        rows = store.read(
            {"program_id": "p", "cohort_id": "c"},
            batch=batch, view="diagnostics")
        self.assertEqual(rows, [{
            "row_locator": 2, "column_position": 6,
            "permitted_header": "raw_score",
            "reason_code": "EX-INVALID-RANGE",
            "fate": "rejected", "severity": "error"}])

    def test_ac108_same_file_reimport_no_new_records(self):
        rows = [Finding("a", "1"), Finding("b", "2")]
        first = reconcile(rows, read=2, trailing=0)
        # Commit once through the lifecycle, then re-import the same
        # rows: every row collapses as an identical duplicate and no
        # new eligible record appears.
        pending = request(Batch("validated", 3, first), "commit", 3,
                          dict(first.counts))
        committed = finish(pending, pending.job, 4)
        self.assertEqual(committed.eligible, (1, 2))
        again = reconcile(rows + rows, read=4, trailing=0)
        self.assertEqual(dict(again.counts)["duplicate_collapsed"], 2)
        self.assertEqual(again.eligible, (1, 2))
        body = b"pseudo_id,raw_score\nSYN-L2-913,07.50\n"
        context = {"tenant": "t-a", "program": "p", "cohort": "c",
                   "template": "v1"}
        self.assertEqual(fingerprint(context, body),
                         fingerprint(dict(context), body))

    def test_ac208_tenant_code_mismatch_no_foreign_record(self):
        fixture = self.fixture()
        fixture.template["fields"]["tenant_code"] = {
            "classification": "session_bound", "type": "code"}
        body = (b"pseudo_id,raw_score,tenant_code\n"
                b"SYN-L2-913,07.50,T-B\n")
        response = fixture.upload(body, session_codes={"tenant_code": "T-A"})
        fixture.assert_rejected(
            response, body, code="IMP-REJ-TENANT-MISMATCH",
            column_position=3)
        self.assertNotIn("T-B", repr(response))
        self.assertNotIn("T-B", repr(fixture.writes.mock_calls))
        self.assertNotIn("T-B", repr(fixture.policy_events))

    def test_ac234_prohibited_values_absent_every_store(self):
        fixture = self.fixture()
        marker = "SyntheticForbiddenValue"
        fixture.template["fields"]["display_name"] = {
            "classification": "optional", "type": "code"}
        body = (f"pseudo_id,raw_score,display_name\n"
                f"SYN-L2-913,07.50,{marker}\n").encode()
        response = fixture.upload(body)
        fixture.assert_rejected(
            response, body, code="IMP-REJ-PROHIBITED-FIELD",
            column_position=3)
        # Sweep every write port (database/staging/audit/log/cache/
        # queue), the response and policy events: digest + sanitized
        # code only, never the forbidden value or header text.
        for surface in (repr(response), repr(fixture.writes.mock_calls),
                        repr(fixture.policy_events)):
            self.assertNotIn(marker, surface)
            self.assertNotIn("display_name", surface)
        self.assertEqual(response["rejection"]["source_sha256"],
                         sha256(body).hexdigest())
        self.assertEqual(response["rejection"]["persisted"],
                         {"staged_records": 0, "quarantined": 0,
                          "committed": 0})

    def test_ac254_display_name_contact_rejected_pre_persistence(self):
        for header in ("display_name", "contact", "contact_email",
                       "contact_phone", "full_name", "email"):
            with self.subTest(header=header):
                fixture = self.fixture()
                fixture.template["fields"][header] = {
                    "classification": "optional", "type": "code"}
                body = (f"pseudo_id,raw_score,{header}\n"
                        "SYN-L2-913,07.50,SyntheticValue\n").encode()
                response = fixture.upload(body)
                fixture.assert_rejected(
                    response, body, code="IMP-REJ-PROHIBITED-FIELD",
                    column_position=3)

    def test_ac257_diagnostic_masks_score_value(self):
        finding = observation(raw_score="99.99")
        result = reconcile([finding], read=1, trailing=0)
        rows = diagnostic_rows([finding], result, ["EX-INVALID-RANGE"])
        self.assertEqual(rows, [{
            "row_locator": 1, "column_position": 6,
            "permitted_header": "raw_score",
            "reason_code": "EX-INVALID-RANGE", "fate": "rejected",
            "severity": "error"}])
        self.assertNotIn("99.99", repr(rows))

    def test_ac305_same_file_distinct_scopes_authorized_separately(self):
        body = ig.score_csv()
        fixture = self.fixture()
        self.assertEqual(fixture.upload(body)["status"], 201)
        fixture.writes.staging.assert_called_once()
        # Same bytes, different program/cohort scope: the assigned
        # M&E is not authorized there and nothing stages.
        fixture2 = self.fixture()
        fixture2.batch = replace(fixture2.batch,
                                 program_id="other-program",
                                 cohort_id="other-cohort")
        response = fixture2.upload(body)
        self.assertIn(response["status"], (403, 404))
        fixture2.assert_no_writes()
        ctx_a = {"tenant": "t", "program": "p1", "cohort": "c1",
                 "template": "v1"}
        ctx_b = {"tenant": "t", "program": "p2", "cohort": "c2",
                 "template": "v1"}
        self.assertNotEqual(fingerprint(ctx_a, body),
                            fingerprint(ctx_b, body))

    def test_ac307_tm_import_denied_scoped_me_allowed(self):
        fixture = self.fixture()
        fixture.principal = replace(
            fixture.principal, active_role=Role.TRAINING_MANAGER)
        response = fixture.upload(ig.score_csv())
        self.assertEqual(response["status"], 403)
        fixture.read_upload.assert_not_called()
        fixture.assert_no_writes()
        fixture2 = self.fixture()
        self.assertEqual(fixture2.upload(ig.score_csv())["status"], 201)


def policy_run(role, resource_type, action, *, scope="in", events=None):
    cell = policy.CANONICAL_BUNDLE.cell(role, resource_type, Action(action))
    reader = pf.Reader()
    reader.set(user=pf.USER)
    owner, program, cohort, tenant = pf.USER, pf.PROGRAM, pf.COHORT, pf.TENANT
    if scope == "out":
        if cell is not None and cell.scope.value == "tenant":
            tenant = pf.OTHER
        else:
            owner, program, cohort = "other-user", "other-program", \
                "other-cohort"
    state = sorted(cell.allowed_states)[0] \
        if cell is not None and cell.allowed_states else "ready"
    grant = None
    if cell is not None and cell.grant_type is not None:
        capability = policy.GRANT_CAPABILITIES[cell.grant_type]
        grant = pf.make_grant(grant_type=cell.grant_type, grantee_role=role,
                              purpose_code=capability.purpose_code,
                              status=GrantStatus.ACTIVE)
    purpose = cell.purpose_code if cell is not None and cell.purpose_code \
        else "teaching"
    return authorize(
        principal=pf.principal(role),
        resource=pf.resource(resource_type, owner=owner, program=program,
                             cohort=cohort, tenant=tenant, state=state,
                             redaction="redacted", subject=owner,
                             created_by="creator"),
        action=action, purpose=purpose, as_of=pf.NOW,
        features=FeatureFlags(False, False, True), assignments=reader,
        assignment_duty=pf.DUTY, grant=grant,
        resolve_audit_reference=pf.grant_audit, fresh_step_up=True,
        authority_current=lambda *args: True,
        artifact_parties=frozenset({"creator"}),
        eligible_reviewers=frozenset({pf.USER, "alternate"}),
        record_event=(events if events is not None else []).append,
        individual=True)


class PolicyEvidenceTests(unittest.TestCase):
    def test_ac200_no_cell_role_r22_denied_with_event(self):
        for role in (Role.TRAINEE,):
            events = []
            for action in "CRUAXD":
                result = policy_run(role, "R22", action, events=events)
                self.assertNotEqual(result.decision, Decision.PERMIT,
                                    (role, action))
            self.assertEqual(len(events), 6)
            self.assertTrue(all(e.outcome.value == "denied"
                                for e in events))
        # A role outside the canonical enum fails closed too.
        events = []
        bogus = Principal(pf.TENANT, pf.USER, "NewRole", "s", 1)
        result = authorize(
            principal=bogus, resource=pf.resource("R22"), action="R",
            purpose="teaching", as_of=pf.NOW,
            features=FeatureFlags(False, False, False),
            assignments=pf.Reader(), assignment_duty=pf.DUTY, grant=None,
            resolve_audit_reference=pf.grant_audit, fresh_step_up=True,
            authority_current=lambda *a: True,
            artifact_parties=frozenset(), eligible_reviewers=frozenset(),
            record_event=events.append)
        self.assertEqual(result.decision, Decision.DENY)
        self.assertEqual(len(events), 1)

    def test_ac201_matrix_denied_cells_refused_granted_in_scope_only(self):
        denied = granted = 0
        for number in range(1, 26):
            resource_type = f"R{number:02d}"
            for role in Role:
                allowed = pf.EXPECTED_MATRIX.get(resource_type, {}) \
                    .get(role, {})
                for action in "CRUAXD":
                    inside = policy_run(role, resource_type, action)
                    outside = policy_run(role, resource_type, action,
                                         scope="out")
                    if action in allowed:
                        granted += 1
                        if (resource_type, role, action) == \
                                ("R01", Role.ORG_ADMIN, "U"):
                            # OD-05: sensitive config change stays
                            # blocked pending owner decision.
                            self.assertEqual(inside.decision, Decision.DENY)
                            self.assertEqual(inside.reason_code,
                                             ReasonCode.OD05_BLOCKED)
                        else:
                            self.assertEqual(
                                inside.decision, Decision.PERMIT,
                                (resource_type, role, action,
                                 inside.reason_code))
                        self.assertNotEqual(
                            outside.decision, Decision.PERMIT,
                            (resource_type, role, action, "out-of-scope"))
                    else:
                        denied += 1
                        self.assertNotEqual(
                            inside.decision, Decision.PERMIT,
                            (resource_type, role, action))
        self.assertEqual(granted + denied, 25 * 6 * 6)
        self.assertGreater(denied, granted)

    def test_ac203_tm_assigned_cohort_only(self):
        reader = pf.Reader()
        reader.set(user=pf.USER, cohort="C-A1")
        manager = pf.principal(Role.TRAINING_MANAGER)

        def decide(cohort):
            return authorize(
                principal=manager,
                resource=pf.resource("R22", cohort=cohort), action="R",
                purpose="teaching", as_of=pf.NOW,
                features=FeatureFlags(False, False, False),
                assignments=reader, assignment_duty=pf.DUTY, grant=None,
                resolve_audit_reference=pf.grant_audit,
                fresh_step_up=True, authority_current=lambda *a: True,
                artifact_parties=frozenset(),
                eligible_reviewers=frozenset(),
                record_event=lambda e: None)

        self.assertEqual(decide("C-A1").decision, Decision.PERMIT)
        self.assertNotEqual(decide("C-A2").decision, Decision.PERMIT)

    def test_ac209_foreign_result_uniform_not_found(self):
        service = ReportService(
            source=None, permit=lambda *a: True, proof_key="k",
            disclosure_proof=lambda scope: True,
            commit_report=lambda *a: None,
            commit_reproduction=lambda *a: None)
        service.reports["report-foreign"] = {
            "id": "report-foreign", "tenant_id": "tenant-b",
            "cohort_id": "cohort-b", "creator_id": "me-b",
            "projection": {"id": "report-foreign", "state": "available"}}
        principal = {"user_id": "me-a", "tenant_id": "tenant-a",
                     "cohort_id": "cohort-a", "role": "MEOfficer"}
        outcomes = []
        for report_id in ("report-foreign", "report-missing"):
            with self.assertRaises(ReportError) as caught:
                service.get_report(principal, report_id)
            outcomes.append((caught.exception.status,
                             caught.exception.code))
        self.assertEqual(outcomes, [(404, "not_found")] * 2)

    def test_ac216_ids_non_derivable_collision_unlinked(self):
        jobs = [request(Batch("staged", 1), "validate", 1).job
                for _ in range(20)]
        parsed = [uuid.UUID(job) for job in jobs]
        self.assertEqual(len(set(jobs)), 20)
        self.assertTrue(all(p.version == 4 for p in parsed))
        ints = [p.int for p in parsed]
        self.assertFalse(any(b - a == 1 for a, b in zip(ints, ints[1:])))
        body = b"TR-001"
        self.assertNotEqual(
            fingerprint({"tenant": "tenant-a", "pseudo": "TR-001"}, body),
            fingerprint({"tenant": "tenant-b", "pseudo": "TR-001"}, body))

    def test_ac218_foreign_import_and_report_not_found(self):
        foreign, missing = str(uuid.UUID(int=218)), str(uuid.UUID(int=219))

        class Store:
            def read(self, scope, batch_id=None, view="summary"):
                raise PermissionError

        app = import_application(
            lambda env, action, b: Store(),
            lambda env, b: {"program_id": "p", "cohort_id": "c"},
            lambda env, b: None)
        server, base = serve(app)
        try:
            outcomes = [http_get(base, f"/api/v1/import-batches/{batch}")
                        for batch in (foreign, missing)]
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(outcomes, [(404, {}), (404, {})])

    def test_ac219_foreign_missing_responses_identical(self):
        fixture = iso.ProgramReadIsolationTests()
        fixture.setUp()
        foreign = fixture.assert_generic_404(
            fixture.get(f"{iso.PROGRAMS}/{iso.FOREIGN_PROGRAM}"))
        missing = fixture.assert_generic_404(
            fixture.get(f"{iso.PROGRAMS}/{iso.MISSING}"))
        self.assertEqual(foreign, missing)
        serialized = json.dumps(foreign[1])
        self.assertNotIn("Synthetic institution", serialized)
        self.assertNotIn('"count"', serialized)

    def test_ac260_governance_version_event_and_refusals(self):
        events = []
        service = LifecycleService(permit=lambda p, s: True,
                                   record_event=events.append)
        admin = {"user_id": "oa-1", "tenant_id": "tenant-a",
                 "role": "OrgAdmin"}
        first = service.propose_schedule(
            admin, {"category": "results", "period": "P30D",
                    "justification_ref": "just-1"}, "k1")
        second = service.propose_schedule(
            admin, {"category": "results", "period": "P60D",
                    "justification_ref": "just-2"}, "k2")
        self.assertEqual((first["version"], second["version"]), (1, 2))
        self.assertEqual([e["version"] for e in events], [1, 2])
        self.assertTrue(all(e["event_type"] == "retention.proposed"
                            for e in events))
        listed = [i for i in service.list_schedules(admin)["items"]
                  if i["state"] == "proposed"]
        self.assertEqual([i["version"] for i in listed], [1, 2])
        self.assertTrue(all(not i["automatic_deletion"] for i in listed))

        def config(revision):
            return review_config_revision(
                revision=revision, principal=pf.principal(Role.ORG_ADMIN),
                current_version=1, threshold_floor=5,
                independent_approval=True, risk_review_recorded=True,
                institutional_authorization_recorded=True, as_of=pf.NOW,
                resolve_audit_reference=pf.config_audit,
                fresh_step_up=True, record_event=lambda e: None)

        low = config(ConfigRevision(1, 2, 4, False, False,
                                    pf.CONFIG_AUDIT))
        self.assertEqual((low.decision, low.reason_code),
                         (Decision.DENY, ReasonCode.THRESHOLD_FLOOR))
        for revision in (ConfigRevision(1, 2, 5, True, False,
                                        pf.CONFIG_AUDIT),
                         ConfigRevision(1, 2, 5, False, True,
                                        pf.CONFIG_AUDIT)):
            result = config(revision)
            self.assertEqual((result.decision, result.reason_code),
                             (Decision.DENY, ReasonCode.FEATURE_DISABLED))


if __name__ == "__main__":
    unittest.main()


import os as _os


@unittest.skipUnless(_os.getenv("QISHA_BATCH3_PG") == "1",
                     "requires disposable PostgreSQL Batch 3 runner")
class ImportPostgresEvidenceTests(unittest.TestCase):
    """AC-107/108/305 real PostgreSQL evidence as qisha_app."""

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

    def test_ac305_same_file_distinct_scopes_pg(self):
        from dataclasses import replace
        from json import dumps
        from types import SimpleNamespace
        from uuid import uuid4

        from qisha.modules.m05.storage import Store
        from test_f05_06_import_gate import NOW, PURPOSE, ImportGateTests

        body = b"pseudo_id\nSYN-L2-913\n"
        first = self.fixture.create()
        self.assertEqual(self.fixture.upload(first, body)["status"], 201)
        # Same file re-imported in scope A collapses to the first batch.
        duplicate = self.fixture.create("duplicate")
        self.assertEqual(
            self.fixture.upload(duplicate, body)["id"], first)
        # The identical file in institution B's overlapping
        # program/cohort scope is authorized separately: a distinct
        # batch and its own staged record, never A's.
        pg = self.pg
        actor_b = str(uuid4())
        self.fixture.db.rows(pg.ADMIN, f"""
            UPDATE f05_03_private.session_grant
               SET definition_actor='{actor_b}',
                   definition_role='MEOfficer'
             WHERE tenant_id='{pg.TENANT_B}' AND login_role='qisha_app';
            INSERT INTO defs.import_template_version
            VALUES ('{pg.TENANT_B}', '{self.fixture.template["id"]}',
                    'T-08', '{dumps(self.fixture.template)}',
                    '{self.fixture.digest}', 'approved');
        """)
        scope = self.fixture.scope

        def authority(db, requested, action):
            db.execute("SELECT app.bind_session('l2-session-b')")
            if requested == scope:
                return pg.TENANT_B, actor_b

        store_b = Store(self.fixture.connect, authority,
                        self.fixture.audit, lambda *args: True)
        batch_b = store_b.create(scope, self.fixture.template["id"],
                                 "scope-b")
        self.assertNotEqual(batch_b, first)
        gate = ImportGateTests()
        gate.setUp()
        principal = replace(gate.principal, tenant_id=pg.TENANT_B,
                            user_id=actor_b)
        resource = replace(gate.batch, tenant_id=pg.TENANT_B,
                           resource_id=batch_b,
                           program_id=scope["program_id"],
                           cohort_id=pg.COHORT,
                           state="awaiting_upload",
                           created_by=actor_b, owner_id=actor_b)
        result = store_b.upload(
            scope, resource, principal, PURPOSE, "text/csv",
            lambda limit: body[:limit],
            lambda **_: SimpleNamespace(decision="permit",
                                        reason_code=None),
            lambda: NOW)
        self.assertEqual(result["status"], 201)
        self.assertEqual(result["id"], batch_b)
        counts = self.fixture.db.rows(pg.ADMIN, """
            SELECT tenant_id, count(*) FROM "import".source_record
             GROUP BY tenant_id ORDER BY tenant_id""")
        self.assertEqual(counts, [f"{pg.TENANT_A}|1",
                                  f"{pg.TENANT_B}|1"])

    def test_ac107_diagnostics_real_postgres_store(self):
        from json import dumps
        from uuid import uuid4

        batch = str(uuid4())
        validation = {
            "result": {"counts": {"accepted": 1, "rejected": 1,
                                  "duplicate_collapsed": 1},
                       "fates": ["accepted", "rejected",
                                 "duplicate_collapsed"]},
            "reasons": [None, "EX-INVALID-RANGE", "EX-DUP-IDENTICAL"],
            "diagnostics": [
                {"row_locator": 2, "column_position": 1,
                 "permitted_header": "raw_score",
                 "reason_code": "EX-INVALID-RANGE",
                 "fate": "rejected", "severity": "error"},
                {"row_locator": 3, "column_position": 2,
                 "permitted_header": "trainee_pseudo_id",
                 "reason_code": "EX-DUP-IDENTICAL",
                 "fate": "duplicate_collapsed", "severity": "error"}]}
        pg = self.pg
        scope = self.fixture.scope
        self.fixture.db.rows(pg.ADMIN, f"""
            INSERT INTO "import".import_batch
                (tenant_id, id, program_id, cohort_id, template_id,
                 template_digest, creator, replay_key, request_digest,
                 state, version, validation, rows_read, trailing_blanks,
                 header_order)
            VALUES ('{pg.TENANT_A}', '{batch}',
                    '{scope["program_id"]}', '{scope["cohort_id"]}',
                    '{self.fixture.template["id"]}',
                    '{self.fixture.digest}', '{self.fixture.actor}',
                    'ac107', '{self.fixture.digest}', 'validated', 3,
                    '{dumps(validation)}'::jsonb, 3, 0,
                    '["raw_score","trainee_pseudo_id"]'::jsonb);
            INSERT INTO "import".source_record
                (tenant_id, batch_id, row_locator, cells) VALUES
                ('{pg.TENANT_A}', '{batch}', 1, '{{}}'),
                ('{pg.TENANT_A}', '{batch}', 2, '{{}}'),
                ('{pg.TENANT_A}', '{batch}', 3, '{{}}');
        """)
        rows = self.fixture.store.read(
            scope, batch=batch, view="diagnostics")
        self.assertEqual(rows, validation["diagnostics"])
        summary = self.fixture.store.read(
            scope, batch=batch, view="summary")
        self.assertEqual(sum(summary["fate_counts"].values()), 3)
