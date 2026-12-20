import copy
import io
import json
import unittest
import uuid

from qisha.composition import create_report_profile
from qisha.modules.m11.report import ReportError, ReportService
from qisha.modules.m11.report_http import create_report_app


TENANT = "t1"
COHORT = "c1"
LOOP = "loop1"
DRAFT_A = str(uuid.UUID(int=1))
DRAFT_B = str(uuid.UUID(int=2))
DECISION_A = str(uuid.UUID(int=3))
DECISION_B = str(uuid.UUID(int=4))
PRINCIPAL = {"user_id": "me1", "tenant_id": TENANT,
             "cohort_id": COHORT, "role": "MEOfficer"}
SOURCE = {
    "tenant_id": TENANT, "cohort_id": COHORT,
    "calculation_run_id": "run1", "skill_code": "skill-1",
    "period": "2026-A", "result_status": "OK",
    "temporal_state": "current", "history_epoch": "epoch-1",
    "versions": {"roster": "roster-v2",
                 "definitions": "defs-v3",
                 "instrument": "inst-v1", "target": "target-v1"},
    "source_refs": ["source-1"],
    "denominators": {"E": 40, "K": 24, "V": 32, "A": 16},
    "exclusions": {"EX-MISSING-POST": {"n": 6, "state": "available"}},
    "rows": [{
        "row_id": "tiny", "tenant_id": TENANT, "cohort_id": COHORT,
        "known_slot": True,
        "denominators": {"E": 4, "K": 4, "V": 4, "A": 4},
    }],
    "decision_traces": [
        {"tenant_id": TENANT, "cohort_id": COHORT, "loop_id": LOOP,
         "draft_id": DRAFT_B, "state": "rejected",
         "decision_id": DECISION_B},
        {"tenant_id": TENANT, "cohort_id": COHORT, "loop_id": LOOP,
         "draft_id": DRAFT_A, "state": "accepted",
         "decision_id": DECISION_A, "action_id": "action-1",
         "follow_up_id": "follow-1", "follow_up_label": "no_data"},
    ],
}
REQUEST = {"report_type": "decision_loop",
           "calculation_run_id": "run1", "loop_id": LOOP,
           "language": "en"}


class Source:
    def __init__(self, source=None, match=True):
        self.source = copy.deepcopy(SOURCE if source is None else source)
        self.match = match
        self.saved = []
        self.blocked = []

    def load_report_source(self, principal, request):
        return copy.deepcopy(self.source)

    def save_report(self, record):
        self.saved.append(record)

    def reproduce_run(self, principal, run_id):
        return {"tenant_id": TENANT, "cohort_id": COHORT,
                "match": self.match,
                "state": "current" if self.match else "mismatch"}

    def block_publication(self, principal, run_id):
        self.blocked.append(run_id)


def service(source=None, proof=lambda scope: True, events=None,
            ledger=None):
    def commit_report(record, event, entry):
        if events is not None:
            events.append(event)
        if ledger is not None and entry is not None:
            ledger.append(entry)

    def commit_reproduction(event, job, block, identity=None):
        if events is not None:
            events.append(event)
        source_obj = source
        if block and source_obj is not None:
            source_obj.blocked.append(job["calculation_run_id"])

    return ReportService(
        source or Source(), permit=lambda *args: True,
        proof_key="test-proof-key", disclosure_proof=proof,
        commit_report=commit_report,
        commit_reproduction=commit_reproduction)


def call(app, path, method="GET", body=None, query="",
         idempotency="key-1"):
    raw = json.dumps(body).encode() if body is not None else b""
    environ = {
        "REQUEST_METHOD": method, "PATH_INFO": path,
        "QUERY_STRING": query, "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "HTTP_IDEMPOTENCY_KEY": idempotency,
    }
    captured = {}

    def start(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    payload = b"".join(app(environ, start))
    return captured["status"], captured["headers"], json.loads(payload)


def app(source=None, proof=lambda scope: True, principal=None):
    return create_report_app(
        source or Source(), resolve_principal=lambda environ: copy.deepcopy(
            principal or PRINCIPAL),
        permit=lambda *args: True, proof_key="test-proof-key",
        disclosure_proof=proof,
        commit_report=lambda record, event, entry: None,
        commit_reproduction=lambda event, job, block, identity=None: None,
        check_unsafe=lambda environ, principal: True)


class ReportTests(unittest.TestCase):
    def test_decision_report_two_traces_tiny_row_and_idempotency(self):
        events, ledger = [], []
        svc = service(events=events, ledger=ledger)
        report = svc.create(PRINCIPAL, REQUEST, idempotency_key="k1")
        self.assertEqual(report["state"], "available")
        self.assertEqual(report["denominators"]["E"],
                         {"n": 40, "state": "available"})
        self.assertEqual(report["rows"], [{"state": "withheld"}])
        self.assertEqual(
            [trace["draft_id"] for trace in report["decision_traces"]],
            [DRAFT_A, DRAFT_B])
        self.assertEqual(report["decision_traces"][0]["follow_up_label"],
                         "no_data")
        self.assertNotIn("action_id", report["decision_traces"][1])
        self.assertEqual(events[0]["action"], "report.generated")
        self.assertEqual(len(ledger), 1)
        replay = svc.create(PRINCIPAL, REQUEST, idempotency_key="k1")
        self.assertEqual(replay["id"], report["id"])
        with self.assertRaises(ReportError):
            svc.create(PRINCIPAL, dict(REQUEST, language="ar"),
                       idempotency_key="k1")

    def test_unproved_report_trace_and_read_omission(self):
        svc = service(proof=lambda scope: False)
        report = svc.create(PRINCIPAL, REQUEST, idempotency_key="k1")
        self.assertEqual(set(report), {"id", "state"})
        self.assertEqual(report["state"], "withheld")
        self.assertEqual(svc.list_reports(PRINCIPAL)["items"],
                         [{"id": report["id"], "state": "withheld"}])

        def trace_denied(scope):
            return scope[3] != "decision-trace"

        report = service(proof=trace_denied).create(
            PRINCIPAL, REQUEST, idempotency_key="k2")
        self.assertNotIn("decision_traces", report)

    def test_stale_foreign_duplicate_and_rejected_action_refused(self):
        stale = copy.deepcopy(SOURCE)
        stale["temporal_state"] = "stale"
        with self.assertRaises(ReportError) as caught:
            service(Source(stale)).create(
                PRINCIPAL, REQUEST, idempotency_key="k")
        self.assertEqual(caught.exception.status, 409)

        foreign = copy.deepcopy(SOURCE)
        foreign["decision_traces"][0]["loop_id"] = "other"
        with self.assertRaises(ReportError):
            service(Source(foreign)).create(
                PRINCIPAL, REQUEST, idempotency_key="k")

        duplicate = copy.deepcopy(SOURCE)
        duplicate["decision_traces"].append(
            dict(duplicate["decision_traces"][0], state="accepted",
                 action_id="action-2"))
        with self.assertRaises(ReportError):
            service(Source(duplicate)).create(
                PRINCIPAL, REQUEST, idempotency_key="k")

        rejected_action = copy.deepcopy(SOURCE)
        rejected_action["decision_traces"][0]["action_id"] = "action-9"
        with self.assertRaises(ReportError):
            service(Source(rejected_action)).create(
                PRINCIPAL, REQUEST, idempotency_key="k")

    def test_cohort_report_has_no_traces_and_arabic(self):
        source = copy.deepcopy(SOURCE)
        source["decision_traces"] = []
        report = service(Source(source)).create(
            PRINCIPAL,
            {"report_type": "cohort", "calculation_run_id": "run1",
             "language": "ar"},
            idempotency_key="k")
        self.assertNotIn("decision_traces", report)
        self.assertEqual(
            report["metrics"]["pair_coverage_pct"]["display_text"],
            "٦٠٫٠٠٪")

    def test_audit_failure_leaves_no_snapshot(self):
        svc = ReportService(
            Source(), permit=lambda *args: True,
            proof_key="test-proof-key",
            disclosure_proof=lambda scope: True,
            commit_report=lambda record, event, entry: (
                _ for _ in ()).throw(RuntimeError("commit")),
            commit_reproduction=lambda event, job, block, identity=None: None)
        with self.assertRaises(ReportError):
            svc.create(PRINCIPAL, REQUEST, idempotency_key="k")
        self.assertEqual(svc.reports, {})
        self.assertEqual(svc.idempotency, {})

    def test_reproduce_match_mismatch_and_idempotency(self):
        events = []
        svc = service(events=events)
        job = svc.reproduce(PRINCIPAL, "run1", idempotency_key="r1")
        self.assertTrue(job["match"])
        self.assertFalse(job["publication_blocked"])
        self.assertEqual(
            svc.reproduce(PRINCIPAL, "run1", idempotency_key="r1"), job)

        source = Source(match=False)
        svc = service(source)
        job = svc.reproduce(PRINCIPAL, "run1", idempotency_key="r2")
        self.assertFalse(job["match"])
        self.assertTrue(job["publication_blocked"])
        self.assertEqual(source.blocked, ["run1"])

    def test_http_create_list_get_reproduce_no_export(self):
        http = app()
        status, headers, report = call(
            http, "/api/v1/reports", "POST", REQUEST)
        self.assertTrue(status.startswith("201"))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertNotIn("etag", headers)
        status, _, listing = call(http, "/api/v1/reports")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(listing["items"][0]["id"], report["id"])
        status, _, fetched = call(
            http, f"/api/v1/reports/{report['id']}")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(fetched["id"], report["id"])
        status, _, job = call(
            http, "/api/v1/calculation-runs/run1/reproduce", "POST",
            idempotency="repro-1")
        self.assertTrue(status.startswith("202"))
        self.assertTrue(job["match"])
        status, _, _ = call(
            http, f"/api/v1/reports/{report['id']}/exports", "POST")
        self.assertTrue(status.startswith("404"))

    def test_withheld_existence_and_replay_reauthorization(self):
        svc = service(proof=lambda scope: False)
        report = svc.create(PRINCIPAL, REQUEST, idempotency_key="k1")
        other = dict(PRINCIPAL, user_id="trainer1", role="Trainer")
        self.assertEqual(svc.list_reports(other)["items"], [])
        with self.assertRaises(ReportError):
            svc.get_report(other, report["id"])
        self.assertEqual(
            svc.list_reports(PRINCIPAL)["items"][0]["id"],
            report["id"])

        allowed = {"permit": True, "proof": True}
        svc = ReportService(
            Source(),
            permit=lambda *args: allowed["permit"],
            proof_key="test-proof-key",
            disclosure_proof=lambda scope: allowed["proof"],
            commit_report=lambda record, event, entry: None,
            commit_reproduction=lambda event, job, block, identity=None: None)
        report = svc.create(PRINCIPAL, REQUEST, idempotency_key="k2")
        allowed["proof"] = False
        replay = svc.create(PRINCIPAL, REQUEST, idempotency_key="k2")
        self.assertEqual(replay, {"id": report["id"],
                                  "state": "withheld"})
        allowed["permit"] = False
        with self.assertRaises(ReportError):
            svc.create(PRINCIPAL, REQUEST, idempotency_key="k2")

    def test_commit_record_complete_and_root_closed(self):
        captured = []
        svc = ReportService(
            Source(), permit=lambda *args: True,
            proof_key="test-proof-key",
            disclosure_proof=lambda scope: False,
            commit_report=lambda record, event, entry:
                captured.append(record),
            commit_reproduction=lambda *args: None)
        report = svc.create(PRINCIPAL, REQUEST, idempotency_key="kw")
        self.assertEqual(set(report), {"id", "state"})
        self.assertEqual(captured[0]["calculation_run_id"], "run1")
        self.assertEqual(captured[0]["loop_id"], LOOP)
        self.assertEqual(captured[0]["idempotency_key"], "kw")
        self.assertTrue(captured[0]["request_fingerprint"])

        report = service().create(
            PRINCIPAL, REQUEST, idempotency_key="ka")
        self.assertNotIn("creator_id", report)
        self.assertNotIn("history_epoch", report)

    def test_pending_reviewer_trace_projected(self):
        source = copy.deepcopy(SOURCE)
        source["decision_traces"] = [{
            "tenant_id": TENANT, "cohort_id": COHORT,
            "loop_id": LOOP, "draft_id": DRAFT_A,
            "state": "pending_reviewer"}]
        report = service(Source(source)).create(
            PRINCIPAL, REQUEST, idempotency_key="pending")
        self.assertEqual(report["decision_traces"], [{
            "draft_id": DRAFT_A, "state": "pending_reviewer"}])

    def test_complete_available_row_and_long_period(self):
        source = copy.deepcopy(SOURCE)
        source["period"] = "p" * 128
        source["rows"] = [{
            "row_id": "row-complete", "tenant_id": TENANT,
            "cohort_id": COHORT, "known_slot": True,
            "denominators": {"E": 10, "K": 10, "V": 10, "A": 10}}]
        report = service(Source(source)).create(
            PRINCIPAL, REQUEST, idempotency_key="complete-row")
        self.assertEqual(report["rows"][0]["metrics"]
                         ["missing_or_insufficient"],
                         {"n": 0, "state": "available"})

    def test_stale_reproduction_blocked(self):
        source = Source()
        source.reproduce_run = lambda principal, run_id: {
            "tenant_id": TENANT, "cohort_id": COHORT,
            "match": True, "state": "stale"}
        job = service(source).reproduce(
            PRINCIPAL, "run1", idempotency_key="stale")
        self.assertFalse(job["match"])
        self.assertTrue(job["publication_blocked"])
        self.assertEqual(source.blocked, ["run1"])

    def test_composition_requires_complete_bindings(self):
        with self.assertRaises(ValueError):
            create_report_profile(
                source=Source(), resolve_principal=lambda environ: {},
                permit=lambda *args: True, proof_key="",
                disclosure_proof=lambda scope: True,
                commit_report=lambda record, event, entry: None,
                commit_reproduction=lambda event, job, block, identity=None: None,
                check_unsafe=lambda environ, principal: True)


if __name__ == "__main__":
    unittest.main()
