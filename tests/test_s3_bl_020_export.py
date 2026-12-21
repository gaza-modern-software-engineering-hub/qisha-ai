"""S3-BL-020 aggregate CSV export under an independent EXPORT grant."""

import copy
import csv
import hashlib
import io
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from qisha.modules.m11.export import ExportService, neutralize_cell, render_csv
from qisha.modules.m11.report import ReportError, ReportService

TENANT = str(uuid.UUID(int=101))
PROGRAM = str(uuid.UUID(int=102))
COHORT = str(uuid.UUID(int=103))
GROUP = str(uuid.UUID(int=104))
ME_ID = str(uuid.UUID(int=105))
GRANT_ID = str(uuid.UUID(int=106))
ME = {"user_id": ME_ID, "tenant_id": TENANT, "cohort_id": COHORT,
      "role": "MEOfficer"}
SOURCE = {
    "tenant_id": TENANT, "cohort_id": COHORT, "program_id": PROGRAM,
    "group_id": GROUP, "calculation_run_id": "run1",
    "skill_code": "skill-1", "period": "2026-A",
    "result_status": "OK", "temporal_state": "current",
    "history_epoch": "epoch-1",
    "versions": {"roster": "roster-v2", "definitions": "defs-v3",
                 "instrument": "inst-v1", "target": "target-v1"},
    "source_refs": ["source-1"],
    "denominators": {"E": 40, "K": 24, "V": 32, "A": 16},
    "exclusions": {"EX-MISSING-POST": {"n": 6, "state": "available"}},
    "rows": [{
        "row_id": "tiny", "tenant_id": TENANT, "cohort_id": COHORT,
        "known_slot": True,
        "denominators": {"E": 3, "K": 3, "V": 3, "A": 3},
    }],
    "decision_traces": [],
}
REQUEST = {"report_type": "cohort", "calculation_run_id": "run1",
           "language": "ar"}


class Source:
    def load_report_source(self, principal, request):
        return copy.deepcopy(SOURCE)


NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
GRANT_FACTS = {
    "grant_id": GRANT_ID, "grant_type": "EXPORT", "state": "active",
    "tenant_id": TENANT, "grantee_user_id": ME_ID,
    "scope": {"program_id": PROGRAM, "cohort_id": COHORT,
              "group_id": GROUP},
    "valid_from": "2026-12-20T00:00:00Z",
    "valid_to": "2026-12-22T00:00:00Z",
}


def make_export(*, grant=True, step_up=True, fail_commit=False,
                proof=lambda scope: True, source=None, request=None,
                verify_override=None, step_up_fn=None, commit_fn=None,
                denial_fn=None, permit_fn=None, clock_fn=None):
    reports = ReportService(
        source or Source(),
        permit=permit_fn or (lambda *args: True),
        proof_key="test-proof-key", disclosure_proof=proof,
        commit_report=lambda record, event, entry: None,
        commit_reproduction=lambda *args: None)
    report = reports.create(ME, request or REQUEST,
                            idempotency_key="k1")
    committed, denials = [], []

    def verify(principal, grant_id, scope):
        if verify_override is not None:
            return verify_override(principal, grant_id, scope)
        if not grant or grant_id != GRANT_ID:
            return None
        return copy.deepcopy(GRANT_FACTS)

    def commit(record, event):
        if fail_commit:
            raise RuntimeError("audit unavailable")
        committed.append((record, event))
        if commit_fn is not None:
            commit_fn(record, event)

    service = ExportService(
        reports, verify_grant=verify,
        check_step_up=step_up_fn or (lambda principal: step_up),
        commit_export=commit,
        record_denial=denial_fn or denials.append,
        load_export_requests=lambda principal: [
            record for record, _event in committed],
        clock=clock_fn or (lambda: NOW))
    return service, report, committed, denials


def rows_of(payload):
    return list(csv.reader(io.StringIO(payload.decode("utf-8"))))


def valid_projection():
    # Consistent catalogue metrics over E=40, K=24, V=32, A=16:
    # pair K/E=60%, evidence V/E=80%, attainment A/V=50%,
    # missing_or_insufficient E-V=8.
    def metric(value):
        return {"exact": str(value), "unit": "%",
                "display": f"{value}.00",
                "display_text": f"{value}.00%",
                "state": "available"}
    return {
        "id": "report-" + "a" * 32, "state": "available",
        "report_type": "cohort",
        "context": {"calculation_run_id": "run1",
                    "cohort_id": COHORT, "skill_code": "skill-1",
                    "period": "2026-A", "result_status": "OK",
                    "temporal_state": "current"},
        "versions": {"roster": "roster-v2",
                     "definitions": "defs-v3",
                     "instrument": "inst-v1"},
        "source_refs": ["source-1"],
        "denominators": {"E": {"n": 40, "state": "available"},
                         "K": {"n": 24, "state": "available"},
                         "V": {"n": 32, "state": "available"},
                         "A": {"n": 16, "state": "available"}},
        "metrics": {
            "pair_coverage_pct": metric(60),
            "evidence_coverage_pct": metric(80),
            "attainment_pct": metric(50),
            "missing_or_insufficient": {"n": 8,
                                        "state": "available"}},
        "exclusions": {"EX-MISSING-POST": {"n": 6,
                                           "state": "available"},
                       "EX-MISSING-PRE": {"state": "withheld"}},
        "labels": {"pair_coverage_pct": "Pair coverage",
                   "evidence_coverage_pct": "Evidence coverage",
                   "attainment_pct": "Attainment",
                   "missing_or_insufficient": "Missing",
                   "withheld": "Suppressed for privacy",
                   "unavailable": "Unavailable"},
        "rows": [{"state": "withheld"}],
    }


class CsvTests(unittest.TestCase):
    def test_parity_withheld_arabic_common_projection(self):
        service, report, committed, _ = make_export()
        payload, record = service.export(
            ME, report["id"], {"format": "csv", "grant_id": GRANT_ID})
        text = payload.decode("utf-8")
        self.assertIn("SYNTHETIC L2", text)
        self.assertIn("تغطية الأزواج", text)  # Arabic exact, UTF-8
        self.assertIn("٦٠٫٠٠٪", text)
        rows = rows_of(payload)
        by_field = {(r[0], r[3]): r for r in rows[2:] if len(r) == 8}
        self.assertEqual(by_field[("report", "E")][4],
                         str(report["denominators"]["E"]["n"]))
        self.assertEqual(
            by_field[("report", "pair_coverage_pct")][4],
            report["metrics"]["pair_coverage_pct"]["display"])
        self.assertEqual(
            by_field[("report", "pair_coverage_pct")][6],
            report["metrics"]["pair_coverage_pct"]["display_text"])
        withheld = [r for r in rows if r[:3] == ["rows", "", "withheld"]]
        self.assertEqual(len(withheld), 1)
        self.assertEqual(withheld[0][3:], ["", "", "", "", ""])
        # Common-projection parity: proved context run/cohort,
        # versions and source refs are in the JSON, so they are
        # in the CSV; the withheld row id never appears and a
        # cohort report carries no decision traces.
        for present in ("source-1", "run1", COHORT, "roster-v2",
                        report["id"],
                        report["metrics"]["pair_coverage_pct"]
                        ["exact"]):
            self.assertIn(present, text)
        for forbidden in ("tiny", "decision_traces", "follow_up"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(
            by_field[("context", "calculation_run_id")][4], "run1")
        self.assertEqual(
            by_field[("versions", "roster")][4], "roster-v2")
        self.assertEqual(
            by_field[("report", "pair_coverage_pct.exact")][4],
            report["metrics"]["pair_coverage_pct"]["exact"])
        self.assertEqual(record["sha256"],
                         hashlib.sha256(payload).hexdigest())
        event = committed[0][1]
        self.assertEqual(event["action"], "export.executed")
        self.assertEqual(event["report_snapshot_id"], report["id"])
        self.assertEqual(event["grant_id"], GRANT_ID)
        self.assertEqual(event["sha256"], record["sha256"])

    def test_formula_neutralization(self):
        for raw in ("=2+2", "+cmd", "-cmd", "@cmd", "\t=2+2",
                    "\r=2+2", "\n=2+2", "  =2+2", "=مهارة",
                    "\ufeff=2+2", "\u200b=2+2", "\u200c+cmd",
                    "\u200d-cmd", "\u2060@cmd", "\u00a0=2+2",
                    "\u202f=2+2", "\u3000=2+2", "\x0b=2+2",
                    "\x0c=2+2", "\x01=2+2", "\x7f=2+2",
                    "\u202a=2+2", " \ufeff\u00a0\t=2+2"):
            self.assertTrue(neutralize_cell(raw).startswith("'"),
                            repr(raw))
        self.assertEqual(neutralize_cell("مهارة SQL-02"), "مهارة SQL-02")
        self.assertEqual(neutralize_cell("skill-1"), "skill-1")
        projection = valid_projection()
        projection["labels"]["pair_coverage_pct"] = "=2+2"
        text = render_csv(projection).decode("utf-8")
        self.assertIn("'=2+2", text)
        self.assertNotIn(",=2+2", text)

    def test_withheld_report_fixed_blank_slot(self):
        payload = render_csv({"id": "report-x", "state": "withheld"})
        rows = rows_of(payload)
        self.assertEqual(rows[0], ["data_label", "SYNTHETIC L2"])
        self.assertEqual(rows[2][:3], ["report", "", "withheld"])
        self.assertEqual(rows[2][3:], ["", "", "", "", ""])

    def test_renderer_floor_and_shape_fail_closed(self):
        # Withheld exclusion keeps a fixed blank slot: code blank.
        rows = rows_of(render_csv(valid_projection()))
        withheld = [r for r in rows
                    if r[:3] == ["exclusions", "skill-1", "withheld"]]
        self.assertEqual(len(withheld), 1)
        self.assertEqual(withheld[0][3:], ["", "", "", "", ""])
        self.assertNotIn("EX-MISSING-PRE",
                         render_csv(valid_projection()).decode())
        bad = []
        projection = valid_projection()
        projection["denominators"]["E"] = {"n": 4,
                                           "state": "available"}
        bad.append(projection)  # below disclosure floor
        projection = valid_projection()
        projection["exclusions"]["EX-MISSING-POST"] = {
            "n": 3, "state": "available"}
        bad.append(projection)
        projection = valid_projection()
        projection["metrics"]["missing_or_insufficient"] = {
            "n": 3, "state": "available"}
        bad.append(projection)
        projection = valid_projection()
        projection["denominators"]["K"] = {"n": 9,
                                           "state": "withheld"}
        bad.append(projection)  # withheld carrying a value
        projection = valid_projection()
        projection["metrics"]["pair_coverage_pct"]["raw"] = "x"
        bad.append(projection)  # unknown cell field
        projection = valid_projection()
        projection["raw_text"] = "individual"
        bad.append(projection)  # beyond the approved projection
        projection = valid_projection()
        projection["rows"] = [{"row_id": "r1", "state": "withheld"}]
        bad.append(projection)  # withheld row carrying an id
        for projection in bad:
            with self.assertRaises(ReportError) as caught:
                render_csv(projection)
            self.assertEqual(caught.exception.status, 422)
        # Definitional zero of a complete missing cell (E == V,
        # with the dependent percentages adjusted consistently)
        # is proved in the JSON and renders as 0.
        projection = valid_projection()
        projection["denominators"]["E"] = {"n": 32,
                                           "state": "available"}
        projection["metrics"]["pair_coverage_pct"] = {
            "exact": "75", "unit": "%", "display": "75.00",
            "display_text": "75.00%", "state": "available"}
        projection["metrics"]["evidence_coverage_pct"] = {
            "exact": "100", "unit": "%", "display": "100.00",
            "display_text": "100.00%", "state": "available"}
        projection["metrics"]["missing_or_insufficient"] = {
            "n": 0, "state": "available"}
        self.assertIn(b"missing_or_insufficient,0",
                      render_csv(projection))

    def test_renderer_metric_floor_consistency_fail_closed(self):
        # An available percentage requires available numerator and
        # denominator cells with exact/display consistent with
        # them; an available missing count (incl. 0) requires
        # available E/V and n == E - V.  Otherwise the metric
        # would pin a withheld small cell.
        def withheld(projection, *fields):
            for field in fields:
                projection["denominators"][field] = {
                    "state": "withheld"}

        def hide_metrics(projection, *fields):
            for field in fields:
                projection["metrics"][field] = {"state": "withheld"}

        bad = []
        # Pair coverage available while K (numerator) withheld.
        projection = valid_projection()
        withheld(projection, "K")
        bad.append(projection)
        # Pair/evidence available while E (denominator) withheld;
        # missing hidden so only the percentages are at fault.
        projection = valid_projection()
        withheld(projection, "E")
        hide_metrics(projection, "missing_or_insufficient")
        bad.append(projection)
        # Evidence available while V withheld.
        projection = valid_projection()
        withheld(projection, "V")
        hide_metrics(projection, "attainment_pct",
                     "missing_or_insufficient")
        bad.append(projection)
        # Attainment available while A withheld.
        projection = valid_projection()
        withheld(projection, "A")
        bad.append(projection)
        # Attainment available while V (its denominator) withheld.
        projection = valid_projection()
        withheld(projection, "V")
        hide_metrics(projection, "evidence_coverage_pct",
                     "missing_or_insufficient")
        bad.append(projection)
        # Exact inconsistent with K/E, non-canonical exact,
        # display inconsistent, display_text inconsistent.
        for change in ({"exact": "61"}, {"exact": "120/2"},
                       {"display": "60.01"},
                       {"display_text": "61.00%"},
                       {"display_text": "٦١٫٠٠٪"}):
            projection = valid_projection()
            projection["metrics"]["pair_coverage_pct"].update(change)
            bad.append(projection)
        # Numerator above denominator (exact would exceed 100).
        projection = valid_projection()
        projection["denominators"]["K"] = {"n": 48,
                                           "state": "available"}
        projection["metrics"]["pair_coverage_pct"] = {
            "exact": "120", "unit": "%", "display": "120.00",
            "display_text": "120.00%", "state": "available"}
        bad.append(projection)
        # Missing available while E or V withheld.
        projection = valid_projection()
        withheld(projection, "E")
        hide_metrics(projection, "pair_coverage_pct",
                     "evidence_coverage_pct")
        bad.append(projection)
        projection = valid_projection()
        withheld(projection, "V")
        hide_metrics(projection, "evidence_coverage_pct",
                     "attainment_pct")
        bad.append(projection)
        # Missing zero while E/V withheld.
        projection = valid_projection()
        withheld(projection, "E", "V")
        hide_metrics(projection, "pair_coverage_pct",
                     "evidence_coverage_pct", "attainment_pct")
        projection["metrics"]["missing_or_insufficient"] = {
            "n": 0, "state": "available"}
        bad.append(projection)
        # Missing inconsistent with E - V, including zero when
        # E != V.
        for n in (7, 9, 0):
            projection = valid_projection()
            projection["metrics"]["missing_or_insufficient"] = {
                "n": n, "state": "available"}
            bad.append(projection)
        # Row-level inconsistency fails closed too.
        projection = valid_projection()
        row = {"row_id": "r1",
               "denominators": copy.deepcopy(
                   projection["denominators"]),
               "metrics": copy.deepcopy(projection["metrics"])}
        row["denominators"]["K"] = {"state": "withheld"}
        projection["rows"] = [row]
        bad.append(projection)
        for projection in bad:
            with self.assertRaises(ReportError) as caught:
                render_csv(projection)
            self.assertEqual(caught.exception.status, 422)
        # Withheld metrics over available denominators, a
        # consistent row, and Arabic display_text all render.
        projection = valid_projection()
        hide_metrics(projection, "pair_coverage_pct",
                     "missing_or_insufficient")
        projection["rows"] = [{
            "row_id": "r1",
            "denominators": copy.deepcopy(
                valid_projection()["denominators"]),
            "metrics": copy.deepcopy(valid_projection()["metrics"])}]
        self.assertIn(b"rows,r1,available,pair_coverage_pct,60.00",
                      render_csv(projection))
        projection = valid_projection()
        for field, text in (
                ("pair_coverage_pct", "٦٠٫٠٠٪"),
                ("evidence_coverage_pct", "٨٠٫٠٠٪"),
                ("attainment_pct", "٥٠٫٠٠٪")):
            projection["metrics"][field]["display_text"] = text
        self.assertIn("٦٠٫٠٠٪", render_csv(projection).decode())
        # Fractional exact with half-up display rounding renders:
        # K/E = 5/32 = 15.625% -> exact 125/8, display 15.63.
        projection = valid_projection()
        projection["denominators"] = {
            "E": {"n": 32, "state": "available"},
            "K": {"n": 5, "state": "available"},
            "V": {"n": 16, "state": "available"},
            "A": {"n": 8, "state": "available"}}
        projection["metrics"]["pair_coverage_pct"] = {
            "exact": "125/8", "unit": "%", "display": "15.63",
            "display_text": "15.63%", "state": "available"}
        projection["metrics"]["evidence_coverage_pct"] = {
            "exact": "50", "unit": "%", "display": "50.00",
            "display_text": "50.00%", "state": "available"}
        projection["metrics"]["missing_or_insufficient"] = {
            "n": 16, "state": "available"}
        self.assertIn(b"pair_coverage_pct,15.63",
                      render_csv(projection))
        # Unavailable projection (withheld denominators,
        # unavailable metrics) still renders fixed slots.
        projection = valid_projection()
        projection["state"] = "unavailable"
        projection["denominators"] = {
            field: {"state": "withheld"} for field in "EKVA"}
        projection["metrics"] = {
            "pair_coverage_pct": {"state": "unavailable",
                                  "unit": "%"},
            "evidence_coverage_pct": {"state": "unavailable",
                                      "unit": "%"},
            "attainment_pct": {"state": "unavailable", "unit": "%"},
            "missing_or_insufficient": {"state": "unavailable",
                                        "unit": "count"}}
        projection["exclusions"] = {
            code: {"state": "withheld"}
            for code in projection["exclusions"]}
        projection["rows"] = []
        self.assertIn(b"pair_coverage_pct,,%",
                      render_csv(projection))

    def test_decision_loop_csv_parity(self):
        draft = str(uuid.UUID(int=301))
        decision = str(uuid.UUID(int=302))
        source_data = copy.deepcopy(SOURCE)
        source_data["decision_traces"] = [{
            "tenant_id": TENANT, "cohort_id": COHORT,
            "loop_id": "loop1", "draft_id": draft,
            "state": "accepted", "decision_id": decision,
            "action_id": "action-1", "follow_up_id": "follow-1",
            "follow_up_label": "descriptive"}]

        class LoopSource:
            def load_report_source(self, principal, request):
                return copy.deepcopy(source_data)

        service, report, _committed, _ = make_export(
            source=LoopSource(),
            request={"report_type": "decision_loop",
                     "calculation_run_id": "run1", "loop_id": "loop1",
                     "language": "en"})
        self.assertEqual(report["decision_traces"][0]["draft_id"],
                         draft)
        payload, _record = service.export(
            ME, report["id"], {"grant_id": GRANT_ID})
        rows = rows_of(payload)
        trace_rows = {(r[1], r[3]): r[4] for r in rows
                      if r[0] == "decision_traces"}
        self.assertEqual(trace_rows[(draft, "draft_id")], draft)
        self.assertEqual(trace_rows[(draft, "state")], "accepted")
        self.assertEqual(trace_rows[(draft, "decision_id")],
                         decision)
        self.assertEqual(trace_rows[(draft, "action_id")],
                         "action-1")
        self.assertEqual(trace_rows[(draft, "follow_up_id")],
                         "follow-1")
        self.assertEqual(trace_rows[(draft, "follow_up_label")],
                         "descriptive")

    def test_english_parity(self):
        service, report, _committed, _ = make_export(
            request=dict(REQUEST, language="en"))
        payload, _record = service.export(
            ME, report["id"], {"grant_id": GRANT_ID})
        text = payload.decode("utf-8")
        self.assertIn("Pair coverage", text)
        self.assertIn("60.00%", text)
        self.assertIn("Suppressed for privacy", text)
        self.assertNotIn("تغطية الأزواج", text)
        rows = rows_of(payload)
        by_field = {(r[0], r[3]): r for r in rows[2:]
                    if len(r) == 8}
        self.assertEqual(
            by_field[("report", "pair_coverage_pct")][6],
            report["metrics"]["pair_coverage_pct"]["display_text"])
        self.assertEqual(
            by_field[("labels", "withheld")][4],
            "Suppressed for privacy")


class ExportServiceTests(unittest.TestCase):
    def test_no_replay_each_call_new_request(self):
        service, report, committed, _ = make_export()
        first, rec1 = service.export(
            ME, report["id"], {"grant_id": GRANT_ID})
        second, rec2 = service.export(
            ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(first, second)
        self.assertNotEqual(rec1["id"], rec2["id"])
        self.assertEqual(len(committed), 2)
        self.assertEqual(
            len(service.list_export_requests(ME)["items"]), 2)

    def test_refusals(self):
        service, report, _, denials = make_export(grant=False)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(denials[-1]["action"], "export.denied")

        service, report, _, _ = make_export(step_up=False)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.code, "step_up_required")

        service, report, _, denials = make_export()
        for role in ("TrainingManager", "OrgAdmin", "Trainer"):
            with self.assertRaises(ReportError) as caught:
                service.export(dict(ME, role=role), report["id"],
                               {"grant_id": GRANT_ID})
            self.assertEqual(caught.exception.status, 403)
        # Cross-tenant and unknown reports are identical 404s.
        for principal, rid in ((dict(ME, tenant_id=str(uuid.UUID(int=999))),
                                report["id"]),
                               (ME, "report-unknown")):
            with self.assertRaises(ReportError) as caught:
                service.export(principal, rid, {"grant_id": GRANT_ID})
            self.assertEqual(caught.exception.status, 404)
        # Individual rows / raw text requests are refused and the
        # extra-field 422 is denial-audited.
        before = len(denials)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"],
                           {"grant_id": GRANT_ID, "rows": "individual"})
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(len(denials), before + 1)
        self.assertEqual(denials[-1]["reason_code"],
                         "validation_failed")

    def test_audit_failure_releases_nothing(self):
        service, report, committed, _ = make_export(fail_commit=True)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(committed, [])
        self.assertEqual(
            service.list_export_requests(ME)["items"], [])

    def test_clock_and_commit_503_record_denial(self):
        # Commit failure: 503, no CSV, export.denied recorded.
        service, report, committed, denials = make_export(
            fail_commit=True)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(committed, [])
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[-1]["action"], "export.denied")
        self.assertEqual(denials[-1]["reason_code"], "unavailable")
        self.assertEqual(denials[-1]["report_snapshot_id"],
                         report["id"])
        self.assertEqual(denials[-1]["grant_id"], GRANT_ID)
        # Clock failure (raising, naive or garbage) during grant
        # window validation: 503 with a denial, nothing committed.
        for clock in (lambda: (_ for _ in ()).throw(
                          RuntimeError("clock down")),
                      lambda: datetime(2026, 12, 21),
                      lambda: "not-a-moment"):
            service, report, committed, denials = make_export(
                clock_fn=clock)
            with self.assertRaises(ReportError) as caught:
                service.export(ME, report["id"],
                               {"grant_id": GRANT_ID})
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(committed, [])
            self.assertEqual(len(denials), 1)
            self.assertEqual(denials[-1]["reason_code"],
                             "unavailable")
        # Clock failing after the commit (post-commit
        # revalidation): the committed record stands, no CSV is
        # released, and the 503 refusal is denial-audited.
        calls = {"now": 0}

        def late_clock():
            calls["now"] += 1
            if calls["now"] > 3:
                raise RuntimeError("clock down")
            return NOW

        service, report, committed, denials = make_export(
            clock_fn=late_clock)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(len(committed), 1)
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[-1]["reason_code"], "unavailable")
        # A binder commit raising ReportError is likewise
        # denial-audited with its own reason code.
        def conflict_commit(record, event):
            raise ReportError(409, "conflict")

        service, report, committed, denials = make_export(
            commit_fn=conflict_commit)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[-1]["reason_code"], "conflict")
        # Denial recording is attempted exactly once even when
        # the sink itself fails on a 503 refusal.
        attempts = {"n": 0}

        def broken_denial(event):
            attempts["n"] += 1
            raise RuntimeError("denial sink unavailable")

        service, report, committed, _ = make_export(
            fail_commit=True, denial_fn=broken_denial)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(attempts["n"], 1)

    def test_export_requests_metadata_only(self):
        service, report, _, _ = make_export()
        service.export(ME, report["id"], {"grant_id": GRANT_ID})
        own = service.list_export_requests(ME)["items"]
        self.assertEqual(len(own), 1)
        self.assertNotIn("content", own[0])
        other_me = dict(ME, user_id=str(uuid.UUID(int=777)))
        self.assertEqual(
            service.list_export_requests(other_me)["items"], [])
        oa = {"user_id": str(uuid.UUID(int=778)),
              "tenant_id": TENANT, "role": "OrgAdmin"}
        self.assertEqual(
            len(service.list_export_requests(oa)["items"]), 1)
        with self.assertRaises(ReportError):
            service.list_export_requests(dict(ME, role="Trainer"))

    def test_uppercase_uuid_grant_and_tenant(self):
        service, report, committed, _ = make_export(
            verify_override=lambda principal, grant_id, scope: dict(
                GRANT_FACTS, grant_id=GRANT_ID.upper(),
                tenant_id=TENANT.upper(),
                grantee_user_id=ME_ID.upper(),
                scope={"program_id": PROGRAM.upper(),
                       "cohort_id": COHORT.upper(),
                       "group_id": GROUP.upper()}))
        payload, record = service.export(
            dict(ME, tenant_id=TENANT.upper(),
                 user_id=ME_ID.upper(), cohort_id=COHORT.upper()),
            report["id"], {"grant_id": GRANT_ID.upper()})
        self.assertIn(b"SYNTHETIC L2", payload)
        self.assertEqual(record["grant_id"], GRANT_ID)
        self.assertEqual(committed[0][1]["grant_id"], GRANT_ID)

    def test_verifier_facts_independently_validated(self):
        # A verifier claiming "active" cannot widen scope/window:
        # expired, not-yet-valid, wrong-scope, missing-window and
        # other-grantee facts are refused by the service itself.
        variants = [
            dict(GRANT_FACTS, valid_to="2026-12-21T00:00:00Z"),
            dict(GRANT_FACTS, valid_from="2026-12-22T00:00:00Z",
                 valid_to="2026-12-23T00:00:00Z"),
            dict(GRANT_FACTS, scope={
                "program_id": PROGRAM,
                "cohort_id": str(uuid.UUID(int=999)),
                "group_id": GROUP}),
            dict(GRANT_FACTS, scope={
                "program_id": str(uuid.UUID(int=998))}),
            {k: v for k, v in GRANT_FACTS.items()
             if k != "valid_to"},
            {k: v for k, v in GRANT_FACTS.items() if k != "scope"},
            dict(GRANT_FACTS,
                 grantee_user_id=str(uuid.UUID(int=997))),
        ]
        for facts in variants:
            service, report, committed, denials = make_export(
                verify_override=lambda p, g, s, f=facts:
                copy.deepcopy(f))
            with self.assertRaises(ReportError) as caught:
                service.export(ME, report["id"],
                               {"grant_id": GRANT_ID})
            self.assertEqual(caught.exception.status, 403, facts)
            self.assertEqual(committed, [])
            self.assertEqual(denials[-1]["action"], "export.denied")

    def test_step_up_and_permit_flip_revalidation(self):
        # Step-up lapsing after the first check blocks the commit.
        calls = {"step": 0}

        def flipping_step_up(principal):
            calls["step"] += 1
            return calls["step"] == 1

        service, report, committed, _ = make_export(
            step_up_fn=flipping_step_up)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.code, "step_up_required")
        self.assertEqual(committed, [])

        # Revocation during commit: record stands, no CSV released.
        state = {"step": True}
        service, report, committed, denials = make_export(
            step_up_fn=lambda principal: state["step"],
            commit_fn=lambda record, event:
            state.update(step=False))
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(len(committed), 1)  # metadata/audit stand
        self.assertEqual(denials[-1]["reason_code"],
                         "step_up_required")

        # Permit flip during commit likewise refuses release.
        permit_state = {"ok": True}

        def permit(principal, resource, action, scope):
            return permit_state["ok"] or resource != "R23"

        service, report, committed, _ = make_export(
            permit_fn=permit,
            commit_fn=lambda record, event:
            permit_state.update(ok=False))
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(len(committed), 1)

    def test_denial_audit_failure_is_503_no_export(self):
        def broken_denial(event):
            raise RuntimeError("denial sink unavailable")

        service, report, committed, _ = make_export(
            grant=False, denial_fn=broken_denial)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"], {"grant_id": GRANT_ID})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(committed, [])
        # Extra-field 422 with a broken denial sink is also 503.
        service, report, committed, _ = make_export(
            denial_fn=broken_denial)
        with self.assertRaises(ReportError) as caught:
            service.export(ME, report["id"],
                           {"grant_id": GRANT_ID, "rows": "x"})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(committed, [])

    def test_loader_ordering_bounds_and_filtering(self):
        service, report, committed, _ = make_export()
        service.export(ME, report["id"], {"grant_id": GRANT_ID})
        base = dict(committed[0][0])
        later = dict(base, id="export-" + "b" * 32,
                     created_at="2026-12-21T01:00:00+00:00")
        earlier = dict(base, id="export-" + "a" * 32,
                       created_at="2026-12-21T01:00:00+00:00")
        other_tenant = dict(
            base, id="export-" + "c" * 32,
            tenant_id=str(uuid.UUID(int=999)))
        service.load_export_requests = lambda principal: [
            later, other_tenant, earlier, base]
        items = service.list_export_requests(ME)["items"]
        self.assertEqual([item["id"] for item in items],
                         [base["id"], earlier["id"], later["id"]])
        self.assertEqual(
            len(service.list_export_requests(ME, limit=2)["items"]),
            2)
        with self.assertRaises(ReportError):
            service.list_export_requests(ME, limit=201)
        service.load_export_requests = lambda principal: [
            dict(base, sha256="xyz")]
        with self.assertRaises(ReportError) as caught:
            service.list_export_requests(ME)
        self.assertEqual(caught.exception.status, 503)
        service.load_export_requests = lambda principal: [
            dict(base) for _ in range(5001)]
        with self.assertRaises(ReportError) as caught:
            service.list_export_requests(ME)
        self.assertEqual(caught.exception.status, 503)

    def test_partial_export_bindings_refused(self):
        from qisha.composition import create_report_profile
        from qisha.modules.m11.report_http import create_report_app
        common = dict(
            source=Source(), resolve_principal=lambda e: ME,
            permit=lambda *args: True, proof_key="k",
            disclosure_proof=lambda scope: True,
            commit_report=lambda *args: None,
            commit_reproduction=lambda *args: None,
            check_unsafe=lambda e, p: True)
        full = dict(
            verify_export_grant=lambda *args: None,
            check_step_up=lambda principal: True,
            commit_export=lambda *args: None,
            record_export_denial=lambda event: None,
            load_export_requests=lambda principal: [],
            export_clock=lambda: NOW)
        for missing in full:
            partial = {k: v for k, v in full.items() if k != missing}
            with self.assertRaises(ValueError, msg=missing):
                create_report_profile(**common, **partial)
            with self.assertRaises(ValueError, msg=missing):
                create_report_app(**common, **partial)
        # Complete set composes; empty set leaves routes unbound.
        create_report_profile(**common, **full)
        create_report_app(**common)


class ExportHttpTests(unittest.TestCase):
    def test_http_socket_journey(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from wsgiref.simple_server import WSGIRequestHandler, make_server
        from qisha.composition import create_report_profile

        committed, denials, records = [], [], []
        principals = {"me": ME,
                      "tm": dict(ME, role="TrainingManager")}
        app = create_report_profile(
            source=Source(),
            resolve_principal=lambda e: principals.get(
                e.get("HTTP_X_USER")),
            permit=lambda *args: True, proof_key="test-proof-key",
            disclosure_proof=lambda scope: True,
            commit_report=lambda record, event, entry: None,
            commit_reproduction=lambda *args: None,
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok",
            verify_export_grant=lambda principal, grant_id, scope: (
                copy.deepcopy(GRANT_FACTS)
                if grant_id == GRANT_ID else None),
            check_step_up=lambda principal: True,
            commit_export=lambda record, event: (
                records.append(record), committed.append(event)),
            record_export_denial=denials.append,
            load_export_requests=lambda principal: list(records),
            export_clock=lambda: NOW)

        class Quiet(WSGIRequestHandler):
            def log_message(self, *args):
                pass

        server = make_server("127.0.0.1", 0, app, handler_class=Quiet)
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(method, path, user, payload=None, headers=None):
            req = urllib.request.Request(
                base + path, method=method,
                data=json.dumps(payload).encode()
                if payload is not None else None,
                headers={"X-User": user, "X-CSRF": "ok",
                         "Content-Type": "application/json",
                         **(headers or {})})
            try:
                with urllib.request.urlopen(req) as resp:
                    return resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as exc:
                with exc:
                    return exc.code, exc.headers, exc.read()

        try:
            status, _, raw = call(
                "POST", "/api/v1/reports?language=ar", "me", REQUEST,
                {"Idempotency-Key": "h1"})
            self.assertEqual(status, 201)
            report = json.loads(raw)
            status, headers, raw = call(
                "POST", f"/api/v1/reports/{report['id']}/exports", "me",
                {"format": "csv", "grant_id": GRANT_ID})
            self.assertEqual(status, 200)
            self.assertTrue(headers["Content-Type"].startswith(
                "text/csv; charset=utf-8"))
            self.assertIn("qisha_aggregate_SYNTHETIC.csv",
                          headers["Content-Disposition"])
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("ETag", headers)
            self.assertIn("SYNTHETIC L2", raw.decode("utf-8"))
            status, _, raw = call(
                "POST", f"/api/v1/reports/{report['id']}/exports", "tm",
                {"format": "csv", "grant_id": GRANT_ID})
            self.assertEqual(status, 403)
            status, _, raw = call("GET", "/api/v1/export-requests", "me")
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(raw)["items"]), 1)
            # CSRF refusal for an identified principal is
            # denial-audited; unauthenticated is 401 and cannot be
            # attributed at this layer (session binder owns it).
            before = len(denials)
            status, _, raw = call(
                "POST", f"/api/v1/reports/{report['id']}/exports",
                "me", {"format": "csv", "grant_id": GRANT_ID},
                {"X-CSRF": "bad"})
            self.assertEqual(status, 403)
            self.assertEqual(len(denials), before + 1)
            self.assertEqual(denials[-1]["reason_code"], "forbidden")
            status, _, raw = call(
                "POST", f"/api/v1/reports/{report['id']}/exports",
                "nobody", {"format": "csv", "grant_id": GRANT_ID})
            self.assertEqual(status, 401)
            self.assertEqual(len(denials), before + 1)
            # Extra-field body over HTTP: 422 + denial record.
            status, _, raw = call(
                "POST", f"/api/v1/reports/{report['id']}/exports",
                "me", {"grant_id": GRANT_ID, "rows": "individual"})
            self.assertEqual(status, 422)
            self.assertEqual(len(denials), before + 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


    def test_http_pre_routing_export_denials(self):
        # Pre-routing refusals of an export attempt by an
        # identified principal (bad/duplicate/extra query, slash
        # id, wrong method) record export.denied exactly once.
        # Unauthenticated attempts are the documented exception:
        # no denial can be attributed (well-formed POST is 401).
        import io as _io
        import json
        from qisha.modules.m11.report_http import create_report_app

        denials, records = [], []
        principals = {"me": ME,
                      "tm": dict(ME, role="TrainingManager")}
        app = create_report_app(
            source=Source(),
            resolve_principal=lambda e: principals.get(
                e.get("HTTP_X_USER")),
            permit=lambda *args: True, proof_key="test-proof-key",
            disclosure_proof=lambda scope: True,
            commit_report=lambda record, event, entry: None,
            commit_reproduction=lambda *args: None,
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok",
            verify_export_grant=lambda principal, grant_id, scope: (
                copy.deepcopy(GRANT_FACTS)
                if grant_id == GRANT_ID else None),
            check_step_up=lambda principal: True,
            commit_export=lambda record, event: records.append(record),
            record_export_denial=denials.append,
            load_export_requests=lambda principal: list(records),
            export_clock=lambda: NOW)

        def call(method, path, user="me", query="", payload=None,
                 headers=None):
            raw = json.dumps(payload).encode() \
                if payload is not None else b""
            environ = {
                "REQUEST_METHOD": method, "PATH_INFO": path,
                "QUERY_STRING": query, "HTTP_X_USER": user,
                "HTTP_X_CSRF": "ok",
                "CONTENT_LENGTH": str(len(raw)),
                "wsgi.input": _io.BytesIO(raw), **(headers or {})}
            captured = {}

            def start_response(status, response_headers):
                captured["status"] = int(status.split()[0])

            body = b"".join(app(environ, start_response))
            return captured["status"], body

        status, raw = call(
            "POST", "/api/v1/reports", query="language=en",
            payload=dict(REQUEST, language="en"),
            headers={"HTTP_IDEMPOTENCY_KEY": "pre-routing-1"})
        self.assertEqual(status, 201)
        report_id = json.loads(raw)["id"]
        exports = f"/api/v1/reports/{report_id}/exports"
        body = {"format": "csv", "grant_id": GRANT_ID}

        cases = [
            # (method, path, query, status, reason_code)
            ("POST", exports, "language=xx", 422,
             "validation_failed"),          # bad language
            ("POST", exports, "language=en&language=ar", 422,
             "validation_failed"),          # duplicate language
            ("POST", exports, "language=", 422,
             "validation_failed"),          # blank language
            ("POST", exports, "language=en&foo=1", 422,
             "validation_failed"),          # extra query key
            ("POST", exports, "limit=5", 422,
             "validation_failed"),          # limit extra on export
            ("POST", exports, "cursor=abc", 422,
             "validation_failed"),          # cursor extra on export
            ("POST", "/api/v1/reports/a%2Fb/exports", "", 404,
             "not_found"),                  # encoded slash id
            ("POST", "/api/v1/reports/a%5Cb/exports", "", 404,
             "not_found"),                  # encoded backslash id
            ("POST", "/api/v1/reports/a/b/exports", "", 404,
             "not_found"),                  # literal slash id
            ("POST", exports + "/", "", 404,
             "not_found"),                  # trailing slash
            ("POST", exports + "//", "", 404,
             "not_found"),                  # double trailing slash
            ("POST", exports + "/.", "", 404,
             "not_found"),                  # trailing dot segment
            ("POST", exports + "/./", "", 404,
             "not_found"),                  # dot segment + slash
            ("POST", exports + "/..", "", 404,
             "not_found"),                  # dot-dot segment
            ("POST", exports + ".", "", 404,
             "not_found"),                  # trailing dot, no slash
            ("POST", exports + "./", "", 404,
             "not_found"),                  # dot then slash
            ("POST", exports + "//.", "", 404,
             "not_found"),                  # mixed slash/dot repeat
            ("POST", exports + "/.//", "", 404,
             "not_found"),                  # mixed dot/slash repeat
            ("POST", exports + "%2F", "", 404,
             "not_found"),                  # encoded trailing slash
            ("POST", exports + "/%2e", "", 404,
             "not_found"),                  # encoded trailing dot
            ("POST", exports + "%2E", "", 404,
             "not_found"),                  # encoded dot, no slash
            ("POST", exports + "\\", "", 404,
             "not_found"),                  # trailing backslash
            ("POST", exports + "//", "language=xx", 422,
             "validation_failed"),          # variant + bad query: one
            ("GET", exports + "//", "", 404,
             "not_found"),                  # wrong method on variant
            ("PUT", exports + "/.", "", 422,
             "validation_failed"),          # wrong method on variant
            ("GET", exports, "", 404, "not_found"),   # wrong method
            ("PUT", exports, "", 422, "validation_failed"),
            ("DELETE", exports, "", 422, "validation_failed"),
            ("GET", exports, "language=xx", 422,
             "validation_failed"),          # one denial, not two
        ]
        for method, path, query, expected, reason in cases:
            before = len(denials)
            status, _raw = call(method, path, query=query,
                                payload=body)
            self.assertEqual(status, expected, (method, path, query))
            self.assertEqual(len(denials), before + 1,
                             (method, path, query))
            self.assertEqual(denials[-1]["action"], "export.denied")
            self.assertEqual(denials[-1]["reason_code"], reason,
                             (method, path, query))
            self.assertEqual(denials[-1]["tenant_id"], TENANT)
            self.assertEqual(denials[-1]["actor_id"], ME_ID)
        # The slash-id denial names the attempted id.
        self.assertIn("a/b", [d["report_snapshot_id"]
                              for d in denials])
        # An identified non-ME principal is denial-audited too.
        before = len(denials)
        status, _ = call("POST", exports, user="tm",
                         query="language=xx", payload=body)
        self.assertEqual(status, 422)
        self.assertEqual(len(denials), before + 1)
        self.assertEqual(records, [])  # nothing was exported
        # Unauthenticated: documented exception, no denial.
        before = len(denials)
        status, _ = call("POST", exports, user="nobody",
                         payload=body)
        self.assertEqual(status, 401)
        status, _ = call("POST", exports, user="nobody",
                         query="language=xx", payload=body)
        self.assertEqual(status, 422)
        status, _ = call("GET", exports, user="nobody")
        self.assertEqual(status, 404)
        status, _ = call("POST", exports + "//", user="nobody",
                         payload=body)
        self.assertEqual(status, 404)
        status, _ = call("POST", exports + "/.", user="nobody",
                         payload=body)
        self.assertEqual(status, 404)
        self.assertEqual(len(denials), before)
        # A valid export (single language query) still succeeds
        # with no denial.
        status, raw = call("POST", exports, query="language=ar",
                           payload=body)
        self.assertEqual(status, 200)
        self.assertIn(b"SYNTHETIC L2", raw)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(denials), before)
        # Denial-sink failure on a pre-routing refusal is 503.
        broken = create_report_app(
            source=Source(),
            resolve_principal=lambda e: ME,
            permit=lambda *args: True, proof_key="test-proof-key",
            disclosure_proof=lambda scope: True,
            commit_report=lambda record, event, entry: None,
            commit_reproduction=lambda *args: None,
            check_unsafe=lambda e, p: True,
            verify_export_grant=lambda *args: None,
            check_step_up=lambda principal: True,
            commit_export=lambda record, event: None,
            record_export_denial=lambda event: (_ for _ in ()).throw(
                RuntimeError("denial sink unavailable")),
            load_export_requests=lambda principal: [],
            export_clock=lambda: NOW)
        captured = {}
        raw = json.dumps(body).encode()
        environ = {"REQUEST_METHOD": "POST", "PATH_INFO": exports,
                   "QUERY_STRING": "language=xx",
                   "CONTENT_LENGTH": str(len(raw)),
                   "wsgi.input": _io.BytesIO(raw)}
        b"".join(broken(environ, lambda status, headers:
                        captured.update(
                            status=int(status.split()[0]))))
        self.assertEqual(captured["status"], 503)
        # Same 503 when the refusal is a trailing slash/dot
        # variant: the denial audit is attempted, not skipped.
        for variant in ("//", "/."):
            captured = {}
            environ = {"REQUEST_METHOD": "POST",
                       "PATH_INFO": exports + variant,
                       "QUERY_STRING": "",
                       "CONTENT_LENGTH": str(len(raw)),
                       "wsgi.input": _io.BytesIO(raw)}
            b"".join(broken(environ, lambda status, headers:
                            captured.update(
                                status=int(status.split()[0]))))
            self.assertEqual(captured["status"], 503, variant)


class GrantExportJourneyTests(unittest.TestCase):
    """OA requests EXPORT, EX approves, grant verifies, then lapses."""

    def test_export_grant_lifecycle(self):
        from secrets import token_urlsafe
        from qisha.modules.m01 import session
        from qisha.modules.m01.contracts import Role
        from qisha.modules.m02.authority import (
            AuthorityScope, IndependentAuthority)
        from qisha.modules.m02.grants_http import create_grants_handler
        from qisha.modules.m02.ports import StaffAssignmentView
        from qisha.modules.m12.atomic import run_audited

        origin = "https://qisha.example.test"
        now = [datetime(2030, 1, 1, tzinfo=timezone.utc)]
        start, end = now[0] - timedelta(minutes=5), \
            now[0] + timedelta(hours=2)
        oa, me, ex = (str(uuid.UUID(int=n)) for n in (201, 202, 203))
        program, cohort, group = (str(uuid.UUID(int=n))
                                  for n in (204, 205, 206))
        other_group = str(uuid.UUID(int=207))
        scope = {"program_id": program, "cohort_id": cohort,
                 "group_id": group}
        identities = {
            (TENANT, oa): session.Identity(TENANT, oa,
                                           Role.ORG_ADMIN, 1),
            (TENANT, me): session.Identity(TENANT, me,
                                           Role.ME_OFFICER, 1),
            (TENANT, ex): session.Identity(TENANT, ex,
                                           Role.EXPERT_APPROVER, 1),
            (TENANT, str(uuid.UUID(int=216))): session.Identity(
                TENANT, str(uuid.UUID(int=216)),
                Role.ME_OFFICER, 1),
        }
        password, factor = token_urlsafe(24), token_urlsafe(24)
        audit = []
        sessions = session.SessionService(
            policy=session.SessionPolicy(
                idle_lifetime=timedelta(minutes=10),
                absolute_lifetime=timedelta(hours=1),
                pre_session_lifetime=timedelta(minutes=2),
                reauthentication_window=timedelta(minutes=1),
                mfa_option=session.MfaOption.TOTP, http_only=True,
                secure=True, same_site="Strict",
                same_site_exception=None,
                allowed_origins=frozenset({origin}),
                allow_referer_fallback=False,
                referer_fallback_reference=None),
            clock=lambda: now[0],
            current_identity=lambda t, u: identities.get((t, u)),
            authenticate=lambda handle, pw: (
                identities.get(tuple(handle.split("/", 1)))
                if pw == password else None),
            reauthenticate_identity=lambda identity, pw: pw == password,
            verify_factor=lambda identity, option, proof: proof == factor,
            record_event=audit.append,
            assigned_roles=lambda identity: frozenset({identity.role}))
        assignments = (
            StaffAssignmentView(TENANT, ex, program, cohort, "reviewer",
                                start, end, None, group),
            StaffAssignmentView(TENANT, me, program, cohort,
                                "me_officer", start, end, None, group),
            StaffAssignmentView(TENANT, me, program, cohort,
                                "me_officer", start, end, None,
                                other_group),
            StaffAssignmentView(TENANT, str(uuid.UUID(int=216)),
                                program, cohort, "me_officer",
                                start, end, None, group),
        )
        authority = IndependentAuthority(
            tenant_id=TENANT, user_id=ex, role=Role.EXPERT_APPROVER,
            scope=AuthorityScope(institution_wide=False,
                                 scope_refs=frozenset({group})),
            valid_from=start, valid_until=end, revoked_at=None,
            delegated_by=str(uuid.UUID(int=208)),
            approval_reference=str(uuid.UUID(int=209)),
            independent=True, auth_epoch=1)
        handler = create_grants_handler(
            sessions=sessions, clock=lambda: now[0],
            identities=identities, tenant_data_levels={TENANT: "L2"},
            staff_assignments=type("Assignments", (), {
                "assignments": lambda self, *, tenant_id, user_id,
                as_of: tuple(
                    row for row in assignments
                    if (row.tenant_id, row.user_id)
                    == (tenant_id, user_id))})(),
            current_authority=lambda t, u: authority
            if u == ex else None,
            current_revocation_authority=lambda t, u: authority
            if u == ex else None,
            calculation_runs={(TENANT, str(uuid.UUID(int=210))): {
                "scope": scope, "data_level": "L2", "results": []}},
            reason_codes=frozenset({"synthetic_access_governance"}),
            run_audited=run_audited, record_audit=audit.append)
        self.addCleanup(handler.close)

        def sign_in(user, step_up=False):
            pre = sessions.issue_pre_session()
            result = sessions.sign_in(
                pre_session_id=pre.identifier, handle=f"{TENANT}/{user}",
                password=password,
                proof=session.RequestProof(pre.csrf_token, origin, None,
                                           "same-origin"))
            if result.status is session.SessionStatus.MFA_PENDING:
                result = sessions.complete_mfa(
                    result.session.identifier, factor,
                    session.RequestProof(result.session.csrf_token,
                                         origin, None, "same-origin"))
            issued = result.session
            if step_up:
                result = sessions.reauthenticate(
                    issued.identifier, password,
                    session.RequestProof(issued.csrf_token, origin, None,
                                         "same-origin"),
                    factor_proof=factor)
                issued = result.session
            return issued

        def send(method, path, actor, body=None, headers=None):
            hdrs = {"Accept-Language": "en",
                    "Cookie": f"__Host-qisha_session={actor.identifier}"}
            if method == "POST":
                hdrs.update({"X-CSRF-Token": actor.csrf_token,
                             "Origin": origin,
                             "Sec-Fetch-Site": "same-origin"})
            hdrs.update(headers or {})
            status, resp_headers, payload = handler(
                method, path, hdrs, body)
            return status, {k.lower(): v for k, v in
                            resp_headers.items()}, payload

        oa_session = sign_in(oa)
        body = {"grant_type": "EXPORT", "grantee_user_id": me,
                "scope": scope,
                "valid_from": start.isoformat().replace("+00:00", "Z"),
                "valid_to": end.isoformat().replace("+00:00", "Z"),
                "reason": {"code": "synthetic_access_governance"}}
        # Client-supplied purpose is refused (derived server-side).
        status, _, payload = send(
            "POST", "/api/v1/grants", oa_session,
            dict(body, purpose_code="AGGREGATE_EXPORT"),
            {"Idempotency-Key": str(uuid.UUID(int=211))})
        self.assertEqual(status, 422)
        # OA can never be grantee of EXPORT; SENSITIVE_ROLE refused.
        status, _, _ = send(
            "POST", "/api/v1/grants", oa_session,
            dict(body, grantee_user_id=oa),
            {"Idempotency-Key": str(uuid.UUID(int=212))})
        self.assertEqual(status, 403)
        status, _, _ = send(
            "POST", "/api/v1/grants", oa_session,
            dict(body, grant_type="SENSITIVE_ROLE"),
            {"Idempotency-Key": str(uuid.UUID(int=213))})
        self.assertEqual(status, 403)
        # valid_to must exceed valid_from.
        status, _, _ = send(
            "POST", "/api/v1/grants", oa_session,
            dict(body, valid_to=body["valid_from"]),
            {"Idempotency-Key": str(uuid.UUID(int=214))})
        self.assertEqual(status, 422)

        status, _, grant = send(
            "POST", "/api/v1/grants", oa_session, body,
            {"Idempotency-Key": str(uuid.UUID(int=215))})
        self.assertEqual(status, 201)
        self.assertEqual(grant["purpose_code"], "AGGREGATE_EXPORT")
        self.assertEqual(grant["state"], "AWAITING_DECISION")
        # Idempotent replay returns the same grant.
        status, headers, replay = send(
            "POST", "/api/v1/grants", oa_session, body,
            {"Idempotency-Key": str(uuid.UUID(int=215))})
        self.assertEqual(replay["id"], grant["id"])

        status, headers, fetched = send(
            "GET", f"/api/v1/grants/{grant['id']}", oa_session)
        self.assertEqual(status, 200)
        etag = headers["etag"]
        ex_session = sign_in(ex, step_up=True)
        status, headers, approved = send(
            "POST", f"/api/v1/grants/{grant['id']}/approve", ex_session,
            {"reason": {"code": "synthetic_access_governance"}},
            {"If-Match": etag})
        self.assertEqual(status, 200)
        self.assertEqual(approved["state"], "ACTIVE")
        self.assertTrue(approved["audit_ref"])

        me_session = sign_in(me, step_up=True)
        verified = handler.authorize_export(
            tenant_id=TENANT, user_id=me,
            session_id=me_session.identifier, grant_id=grant["id"],
            scope=scope)
        self.assertIsNotNone(verified)
        self.assertEqual(verified["grant_type"], "EXPORT")
        # Out-of-scope and unknown grants refuse identically.
        self.assertIsNone(handler.authorize_export(
            tenant_id=TENANT, user_id=me,
            session_id=me_session.identifier, grant_id=grant["id"],
            scope=dict(scope, group_id=other_group)))
        self.assertIsNone(handler.authorize_export(
            tenant_id=TENANT, user_id=me,
            session_id=me_session.identifier,
            grant_id=str(uuid.UUID(int=999)), scope=scope))
        # Uppercase UUID grant_id is canonical and valid.
        self.assertIsNotNone(handler.authorize_export(
            tenant_id=TENANT.upper(), user_id=me.upper(),
            session_id=me_session.identifier,
            grant_id=grant["id"].upper(), scope=scope))
        # No fresh step-up: authorize_export refuses.
        plain_session = sign_in(me)
        self.assertIsNone(handler.authorize_export(
            tenant_id=TENANT, user_id=me,
            session_id=plain_session.identifier,
            grant_id=grant["id"], scope=scope))
        # Another ME grantee with step-up and assignment refuses.
        other_me = str(uuid.UUID(int=216))
        other_session = sign_in(other_me, step_up=True)
        self.assertIsNone(handler.authorize_export(
            tenant_id=TENANT, user_id=other_me,
            session_id=other_session.identifier,
            grant_id=grant["id"], scope=scope))
        # A-11 list filter parity: SENSITIVE_ROLE is a valid
        # filter (empty here), EXPORT lists the active grant.
        status, _, listed = send(
            "GET", "/api/v1/grants?grant_type=SENSITIVE_ROLE",
            oa_session)
        self.assertEqual(status, 200)
        status, _, listed = send(
            "GET", "/api/v1/grants?grant_type=EXPORT", oa_session)
        self.assertEqual(status, 200)
        listed_ids = [item["id"] for item in
                      listed.get("data", listed.get("items", []))]
        self.assertIn(grant["id"], listed_ids)

        # OA revoke is blocked while OD-06 is pending.
        status, headers, fetched = send(
            "GET", f"/api/v1/grants/{grant['id']}", oa_session)
        status, _, payload = send(
            "POST", f"/api/v1/grants/{grant['id']}/revoke", oa_session,
            {"reason": {"code": "synthetic_access_governance"}},
            {"If-Match": headers["etag"]})
        self.assertEqual(status, 403)
        # Independently scoped EX revocation works and ends export.
        status, _, revoked = send(
            "POST", f"/api/v1/grants/{grant['id']}/revoke", ex_session,
            {"reason": {"code": "synthetic_access_governance"}},
            {"If-Match": headers["etag"]})
        self.assertEqual(status, 200)
        self.assertEqual(revoked["state"], "REVOKED")
        self.assertIsNone(handler.authorize_export(
            tenant_id=TENANT, user_id=me,
            session_id=me_session.identifier, grant_id=grant["id"],
            scope=scope))
        # Expired EXPORT grant: short window, then time passes;
        # a fresh step-up session still cannot authorize export.
        short_body = dict(
            body, valid_to=(now[0] + timedelta(minutes=30))
            .isoformat().replace("+00:00", "Z"))
        status, _, short_grant = send(
            "POST", "/api/v1/grants", oa_session, short_body,
            {"Idempotency-Key": str(uuid.UUID(int=217))})
        self.assertEqual(status, 201)
        status, headers, _ = send(
            "GET", f"/api/v1/grants/{short_grant['id']}", oa_session)
        status, _, approved = send(
            "POST", f"/api/v1/grants/{short_grant['id']}/approve",
            ex_session,
            {"reason": {"code": "synthetic_access_governance"}},
            {"If-Match": headers["etag"]})
        self.assertEqual(status, 200)
        now[0] = now[0] + timedelta(minutes=31)
        fresh_session = sign_in(me, step_up=True)
        self.assertIsNone(handler.authorize_export(
            tenant_id=TENANT, user_id=me,
            session_id=fresh_session.identifier,
            grant_id=short_grant["id"], scope=scope))
        event_types = [getattr(e, "event_type", None) for e in audit]
        for expected in ("grant.requested", "grant.approved",
                         "grant.revoked"):
            self.assertIn(expected, event_types)


if __name__ == "__main__":
    unittest.main()
