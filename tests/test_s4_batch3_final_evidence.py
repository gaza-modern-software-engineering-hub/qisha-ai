"""S4 Batch 3 final clusters: M07/M08, M13, privacy/audit/i18n.

Backend-local evidence only.  Frontend display and institutional
gate process remainders are asserted as gaps in the delivery report,
never claimed closed here.  Synthetic L2 values only.
"""
import copy
import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import (
    Action, Decision, FeatureFlags, Principal, Resource, authorize,
)
from qisha.modules.m05 import import_gate
from qisha.modules.m05.http import application as import_application
from qisha.modules.m07.http import create_feedback_app
from qisha.modules.m07.triage import TriageError
from qisha.modules.m08.recommendations import RecommendationError
from qisha.modules.m13.assessment import AssessmentError, AssessmentService
from qisha.modules.m13.survey import SurveyError, SurveyService
from qisha.modules.m15.catalog import catalog

from tests import test_s1_bl_017_privacy as privacy_fixture
from tests.test_s2_bl_006_recommendations import (
    EX, ME as REC_ME, RULE, RUN, RUNS, approved_rule, make_service,
)
from tests.test_s2_bl_011_report import PRINCIPAL, REQUEST, service as report_service
from tests.test_s2_bl_012_passport import TRAINEE, service as passport_service
from tests.test_s2_bl_015_triage import ME as TRI_ME, make_service as triage_service
from tests.test_s3_bl_018_assessment import (
    NOW as ASSESS_NOW, PAYLOAD as ASSESS_PAYLOAD, TE, TR, source as assess_source,
)
from tests.test_s3_bl_019_survey import ME as SURVEY_ME, PAYLOAD as SURVEY_PAYLOAD, te


def serve(app):
    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass
    server = make_server("127.0.0.1", 0, app, handler_class=Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


def call(base, method, path, body=None, headers=None, raw=None):
    req = urllib.request.Request(
        base + path, method=method,
        data=raw if raw is not None else (
            json.dumps(body).encode() if body is not None else None),
        headers=headers or {})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, json.loads(exc.read() or b"{}")


class RecommendationEvidenceTests(unittest.TestCase):
    def test_ac015_missing_evidence_field_blocks_reviewable_draft(self):
        # Complete draft carries every AC-015 field.
        service, store, _ = make_service()
        approved_rule(service)
        draft = service.generate(
            REC_ME, {"run_id": "run1"}, idempotency_key="complete")["drafts"][0]
        for field in ("evidence", "denominator", "coverage_pct",
                      "instrument_version", "rule_version", "period",
                      "limitations", "claim_type"):
            self.assertIn(field, draft)
        self.assertTrue(draft["evidence"]["run_id"])
        # Removing any run-sourced evidence field yields no draft.
        for field in ("denominator", "coverage_pct", "instrument_version",
                      "period", "limitations", "claim_type", "metrics"):
            with self.subTest(field=field):
                svc, svc_store, _ = make_service()
                approved_rule(svc)
                RUNS["run1"] = {k: v for k, v in RUN.items() if k != field}
                try:
                    try:
                        out = svc.generate(
                            REC_ME, {"run_id": "run1"},
                            idempotency_key=f"missing-{field}")
                        self.assertEqual(out["drafts"], [])
                    except RecommendationError as exc:
                        self.assertIn(exc.status, (404, 422))
                finally:
                    RUNS["run1"] = RUN
                self.assertFalse(any(
                    rec.state == "draft"
                    for rec in svc_store.recommendations.values()))

    def test_ac046_predictive_or_non_l2_input_refused_for_recommendation(self):
        service, store, _ = make_service()
        for bad in ({**RULE, "metric": "dropout_probability"},
                    {**RULE, "template_en": "Predicted risk is high."}):
            with self.assertRaises(RecommendationError) as ctx:
                service.create_rule(
                    REC_ME, bad, idempotency_key=f"p-{bad['metric']}")
            self.assertEqual(ctx.exception.status, 422)
        approved_rule(service)
        for level in ("L1", "L3"):
            with self.subTest(level=level):
                RUNS["run1"] = {**RUN, "privacy_level": level}
                try:
                    with self.assertRaises(RecommendationError) as ctx:
                        service.generate(
                            REC_ME, {"run_id": "run1"},
                            idempotency_key=f"level-{level}")
                    self.assertEqual(ctx.exception.status, 422)
                finally:
                    RUNS["run1"] = RUN
        self.assertFalse(any(rec.state == "draft"
                             for rec in store.recommendations.values()))

    def test_ac249_causal_certified_predictive_wording_refused(self):
        service, _, _ = make_service()
        templates = (
            ("template_ar", "سبب ضعف الأداء هو المدرب"),
            ("template_ar", "المتدربون مؤهلون"),
            ("template_ar", "تنبؤ بانسحاب المتدرب"),
            ("template_en", "This will predict dropout."),
            ("template_en", "Trainees are certified."),
            ("template_en", "The trainer caused the weak performance."),
        )
        for index, (field, template) in enumerate(templates):
            with self.subTest(template=template):
                with self.assertRaises(RecommendationError) as ctx:
                    service.create_rule(
                        REC_ME, {**RULE, field: template},
                        idempotency_key=f"w-{index}")
                self.assertEqual(ctx.exception.status, 422)
        approved_rule(service)
        draft = service.generate(
            REC_ME, {"run_id": "run1"}, idempotency_key="ok")["drafts"][0]
        self.assertEqual(draft["claim_type"], "descriptive")


class TriageEvidenceTests(unittest.TestCase):
    def test_ac038_ac140_no_applicable_theme_classifier_and_time(self):
        service, store, events = triage_service()
        label = service.label(
            TRI_ME, "r0",
            {"theme_code": "no_applicable_theme",
             "taxonomy_version": "tax-v1"},
            idempotency_key="na-1", if_match='"1"')
        self.assertEqual(label["theme_code"], "no_applicable_theme")
        self.assertEqual(label["label_source"], "manual")
        self.assertEqual(label["classifier_id"], "me1")
        self.assertEqual(label["labelled_at"], "2030-01-01T00:00:00+00:00")
        unclear = service.label(
            TRI_ME, "r1",
            {"theme_code": "unclear", "taxonomy_version": "tax-v1"},
            idempotency_key="na-2", if_match='"1"')
        self.assertEqual(unclear["theme_code"], "unclear")
        self.assertEqual(len(store.labels), 2)
        self.assertNotIn("auto", json.dumps(events).lower())

    def test_ac247_org_admin_nlp_refused_recorded_no_enable_route(self):
        service, store, events = triage_service()
        admin = {"tenant_id": "t1", "user_id": "oa1", "role": "OrgAdmin"}
        with self.assertRaises(TriageError) as ctx:
            service.label(
                admin, "r0",
                {"theme_code": "assessment", "taxonomy_version": "tax-v1",
                 "model": "auto"},
                idempotency_key="oa-nlp", if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(store.labels_for("r0"), ())
        self.assertIn("nlp.activation_refused",
                      [e["action"] for e in events])
        app = create_feedback_app(
            service,
            resolve_principal=lambda h: admin
            if h.get("x-test-principal") == "oa" else None,
            check_unsafe=lambda h: h.get("x-csrf-token") == "csrf")
        server, thread, base = serve(app)
        try:
            for path in ("/api/v1/nlp/enable",
                         "/api/v1/feedback/nlp-activation",
                         "/api/v1/triage/auto-classification"):
                status, _ = call(
                    base, "POST", path, body={"enabled": True},
                    headers={"x-test-principal": "oa",
                             "x-csrf-token": "csrf",
                             "content-type": "application/json"})
                self.assertEqual(status, 404, path)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class AssessmentSurveyEvidenceTests(unittest.TestCase):
    def make_assessment(self, clock):
        commits = []
        svc = AssessmentService(
            assess_source, permit=lambda p, s: True,
            record_event=lambda e: None,
            commit_attempt=lambda r, e: commits.append((r, e)),
            clock=clock)
        return svc, commits

    def test_ac040_submit_after_lock_and_out_of_window_refused(self):
        now = [ASSESS_NOW]
        svc, commits = self.make_assessment(lambda: now[0])
        session = svc.create_session(TR, ASSESS_PAYLOAD, "s-1")
        attempt = svc.start_attempt(
            TE, session["id"], {"purpose_notice_version": "pn-1"}, "a-1")
        # Pre-lock submit records the versioned observation.
        svc.submit_attempt(TE, session["id"], attempt["id"],
                           {"answers": {"i-1": 80}}, 1, "sub-1")
        self.assertEqual(commits[0][0]["observations"][0]["item_version"],
                         "iv-1")
        # A second started attempt cannot submit after locking.
        attempt2 = svc.start_attempt(
            TE, session["id"], {"purpose_notice_version": "pn-1"}, "a-2")
        svc.lock_session(TR, session["id"], 1)
        with self.assertRaises(AssessmentError) as ctx:
            svc.submit_attempt(TE, session["id"], attempt2["id"],
                               {"answers": {"i-1": 70}}, 1, "sub-2")
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, "assessment_locked"))
        self.assertEqual(len(commits), 1)
        # Out-of-window entry: before start and at/after end.
        now[0] = ASSESS_NOW - timedelta(days=2)
        svc2, _ = self.make_assessment(lambda: now[0])
        session2 = svc2.create_session(TR, ASSESS_PAYLOAD, "s-2")
        with self.assertRaises(AssessmentError) as ctx:
            svc2.start_attempt(TE, session2["id"],
                               {"purpose_notice_version": "pn-1"}, "a-3")
        self.assertEqual(ctx.exception.status, 409)
        now[0] = ASSESS_NOW + timedelta(days=2)
        with self.assertRaises(AssessmentError) as ctx:
            svc2.start_attempt(TE, session2["id"],
                               {"purpose_notice_version": "pn-1"}, "a-4")
        self.assertEqual(ctx.exception.status, 409)

    def test_ac232_survey_without_approved_notice_cannot_be_answered(self):
        def make_survey(**overrides):
            def source(kind, payload, principal):
                ctx = {"tenant_id": "t-1", "cohort_id": "c-1",
                       "instrument_version": "sat-1",
                       "instrument_approved": True,
                       "instrument_type": "satisfaction",
                       "purpose_notice_channel": "survey",
                       "purpose_notice_approved": True,
                       "purpose_notice_version": "pn-s1",
                       "invited_ids": ["tip-0"],
                       "items": [{"item_id": "q-1", "choices": [
                           "agree", "disagree", "not_applicable"]}]}
                ctx.update(overrides)
                return ctx
            return SurveyService(
                source, permit=lambda p, s: True,
                record_event=lambda e: None,
                clock=lambda: ASSESS_NOW,
                commit_response=lambda r, e: None)
        for overrides in ({"purpose_notice_approved": False},
                          {"purpose_notice_approved": None},
                          {"purpose_notice_version": None},
                          {"purpose_notice_version": ""},
                          {"purpose_notice_channel": "other"}):
            with self.subTest(overrides=overrides):
                svc = make_survey(**overrides)
                with self.assertRaises(SurveyError):
                    svc.create_survey(SURVEY_ME, SURVEY_PAYLOAD, "k-x")
                self.assertEqual(svc.my_surveys(te(0))["items"], [])
        # With an approved notice its version is visible before answering,
        # and a mismatched version cannot submit.
        svc = make_survey()
        survey = svc.create_survey(SURVEY_ME, SURVEY_PAYLOAD, "k-1")
        mine = svc.my_surveys(te(0))["items"]
        self.assertEqual(mine[0]["purpose_notice_version"], "pn-s1")
        with self.assertRaises(SurveyError):
            svc.submit_response(
                te(0), survey["id"],
                {"purpose_notice_version": "pn-old",
                 "answers": {"q-1": "agree"}}, "k-r0")


class PrivacyAuditI18nTests(unittest.TestCase):
    def test_ac229_import_endpoint_rejects_l1_and_l3_rows(self):
        fixture = privacy_fixture.UploadPrivacyTests("test_assigned_officer_can_stage_l2_input")
        fixture.setUp()
        batch_id = "11111111-1111-4111-8111-111111111111"

        class Store:
            def upload(self, scope, *, media_type, reader, **context):
                return import_gate.upload_file(
                    principal=fixture.principal, batch=fixture.batch,
                    purpose="synthetic-l2-verification",
                    template={
                        "id": "SYN-TEMPLATE-A", "status": "approved",
                        "format": "csv", "max_bytes": 1024, "max_rows": 5,
                        "max_columns": 5, "max_cell_chars": 64,
                        "fields": fixture.fields},
                    media_type=media_type,
                    read_upload=lambda limit: reader(limit),
                    redaction_review_ref=None, resolve_review=Mock(),
                    authorize_upload=fixture.authorize,
                    writes=fixture.writes,
                    as_of=datetime(2030, 1, 1, tzinfo=timezone.utc))
        store = Store()
        resource = Mock()
        resource.resource_id = batch_id
        app = import_application(
            authenticate=lambda env, action, batch: store,
            resolve_scope=lambda env, batch: {},
            upload_context=lambda env, batch: {"resource": resource})
        server, thread, base = serve(app)
        try:
            for level in ("L1", "L3"):
                with self.subTest(level=level):
                    fixture.writes.reset_mock()
                    body = (
                        "pseudo_id,raw_score,privacy_level\n"
                        "SYN-001,7.5,L2\n"
                        f"SYN-SECRET-{level},8.5,{level}\n").encode()
                    status, payload = call(
                        base, "PUT",
                        f"/api/v1/import-batches/{batch_id}/file",
                        raw=body, headers={"content-type": "text/csv"})
                    self.assertEqual(status, 422)
                    self.assertEqual(
                        payload["rejection"]["reasons"][0]["code"],
                        "IMP-REJ-PRIVACY-LEVEL")
                    fixture.writes.staging.assert_not_called()
                    self.assertNotIn(f"SYN-SECRET-{level}",
                                     json.dumps(payload))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_ac230_synthetic_label_on_passport_and_report(self):
        passport = passport_service().own(TRAINEE, "en")
        self.assertIs(passport["synthetic"], True)
        self.assertEqual(passport.get("data_label"), "SYNTHETIC L2")
        report = report_service().create(
            PRINCIPAL, REQUEST, idempotency_key="label-1")
        self.assertEqual(report.get("data_label"), "SYNTHETIC L2")
        self.assertNotIn("institutional", json.dumps(report).lower())

    def test_ac258_twenty_denied_requests_twenty_clean_events(self):
        events = []
        principal = Principal("synthetic-tenant", "synthetic-user",
                              Role.TRAINEE, "synthetic-session", 1)
        for index in range(20):
            resource = Resource(
                "synthetic-tenant", "R22", f"synthetic-resource-{index}",
                "target-secret-program", "target-secret-cohort",
                "target-secret-owner", "ready", "L2",
                created_by="target-secret-owner")
            result = authorize(
                principal=principal, resource=resource,
                action=Action.CREATE, purpose="synthetic-denial-check",
                as_of=datetime(2030, 1, 1, tzinfo=timezone.utc),
                features=FeatureFlags(False, False, False),
                assignments=Mock(assignments=Mock(return_value=())),
                assignment_duty=None, grant=None,
                resolve_audit_reference=None, fresh_step_up=False,
                authority_current=None, artifact_parties=None,
                eligible_reviewers=None, record_event=events.append)
            self.assertIs(result.decision, Decision.DENY)
        self.assertEqual(len(events), 20)
        serialized = json.dumps(events, default=str)
        self.assertNotIn("target-secret", serialized)
        for event in events:
            self.assertEqual(event.outcome.value, "denied")

    def test_ac265_every_diagnostic_code_has_ar_en_catalog_text(self):
        root = Path(__file__).resolve().parents[1]
        codes = set()
        for path in (root / "backend/qisha/modules/m05").glob("*.py"):
            codes.update(re.findall(
                r'"(IMP-[A-Z-]+|EX-[A-Z-]+)"',
                path.read_text(encoding="utf-8")))
        self.assertGreaterEqual(len(codes), 20)
        ar, en = catalog("ar"), catalog("en")
        for code in sorted(codes):
            with self.subTest(code=code):
                self.assertIn(code, ar.get("diagnostics", {}))
                self.assertIn(code, en.get("diagnostics", {}))
                self.assertTrue(ar["diagnostics"][code].strip())
                self.assertTrue(en["diagnostics"][code].strip())
                self.assertNotEqual(ar["diagnostics"][code],
                                    en["diagnostics"][code])


if __name__ == "__main__":
    unittest.main()
