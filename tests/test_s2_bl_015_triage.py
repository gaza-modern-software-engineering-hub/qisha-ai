"""S2-BL-015: manual triage and sanitized feedback (API-F-01..04)."""
import json
import threading
import unittest
import urllib.request
from datetime import datetime, timezone
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m07.triage import (
    FeedbackResponse, InMemoryTriageStore, TaxonomyVersion,
    TriageError, TriageService,
)
from qisha.modules.m07.http import create_feedback_app

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
ME = {"tenant_id": "t1", "user_id": "me1", "role": "MEOfficer"}
TRAINER = {"tenant_id": "t1", "user_id": "tr1", "role": "Trainer"}


def permit(principal, resource, action, scope):
    if principal["tenant_id"] != scope["tenant_id"]:
        return False
    if resource == "R14":
        return principal["role"] == "MEOfficer" and action == "R"
    if resource == "R15" and action in ("C", "U"):
        return principal["role"] == "MEOfficer"
    if resource == "R15" and action == "R":
        return principal["role"] in (
            "OrgAdmin", "TrainingManager", "Trainer", "ExpertApprover")
    return False


def make_service(audit=None):
    store = InMemoryTriageStore()
    store.add_taxonomy(TaxonomyVersion(
        "t1", "tax-v1", frozenset({"assessment", "content"}), approved=True))
    for i in range(12):
        store.add_response(FeedbackResponse(
            id=f"r{i}", tenant_id="t1", program_id="p1", cohort_id="c1",
            redacted_text=f"redacted {i}", redaction_status="redacted",
            response_state="responded"))
    store.add_response(FeedbackResponse(
        id="raw1", tenant_id="t1", program_id="p1", cohort_id="c1",
        redacted_text="secret", redaction_status="pending",
        response_state="responded"))
    store.add_response(FeedbackResponse(
        id="nr1", tenant_id="t1", program_id="p1", cohort_id="c1",
        redacted_text=None, redaction_status="redacted",
        response_state="no_response"))
    store.add_response(FeedbackResponse(
        id="na1", tenant_id="t1", program_id="p1", cohort_id="c1",
        redacted_text=None, redaction_status="redacted",
        response_state="not_applicable"))
    events = audit if audit is not None else []
    service = TriageService(store, permit=permit,
                            record_event=events.append,
                            clock=lambda: NOW,
                            history_proof=lambda *a: True)
    return service, store, events


class TriageTests(unittest.TestCase):
    def test_me_reads_only_redacted_trainer_denied(self):
        service, _, events = make_service()
        items = service.list_responses(ME, cohort_id="c1")
        self.assertEqual(len(items), 12)
        self.assertTrue(all(i["redacted_text"] for i in items))
        with self.assertRaises(TriageError) as ctx:
            service.list_responses(TRAINER, cohort_id="c1")
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(TriageError) as ctx:
            service.get_response(ME, "raw1")
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("feedback.text_viewed",
                      [e["action"] for e in events])

    def test_single_manual_label_taxonomy_and_append_only(self):
        service, store, events = make_service()
        label = service.label(ME, "r0", {"theme_code": "assessment",
                                         "taxonomy_version": "tax-v1"},
                              idempotency_key="k1", if_match='"1"')
        self.assertEqual(label["label_source"], "manual")
        self.assertEqual(label["classifier_id"], "me1")
        again = service.label(ME, "r0", {"theme_code": "assessment",
                                         "taxonomy_version": "tax-v1"},
                              idempotency_key="k1", if_match='"1"')
        self.assertEqual(again["id"], label["id"])
        relabel = service.label(ME, "r0", {"theme_code": "unclear",
                                           "taxonomy_version": "tax-v1"},
                                idempotency_key="k2", if_match='"2"')
        self.assertEqual(relabel["theme_code"], "unclear")
        self.assertEqual(len(store.labels_for("r0")), 2)
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r1", {"theme_code": "nope",
                                     "taxonomy_version": "tax-v1"},
                          idempotency_key="k3", if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)

    def test_nlp_keys_refused_and_audited(self):
        service, _, events = make_service()
        for key in ("label_source", "confidence", "model", "suggestion"):
            with self.assertRaises(TriageError) as ctx:
                service.label(ME, "r0",
                              {"theme_code": "assessment",
                               "taxonomy_version": "tax-v1", key: "x"},
                              idempotency_key=f"n-{key}", if_match='"1"')
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, "field_not_permitted")
        self.assertEqual(
            [e["action"] for e in events].count(
                "nlp.activation_refused"), 4)

    def test_aggregates_suppressed_and_states_separate(self):
        service, _, _ = make_service()
        for i in range(6):
            service.label(ME, f"r{i}", {"theme_code": "assessment",
                                        "taxonomy_version": "tax-v1"},
                          idempotency_key=f"a{i}", if_match='"1"')
        for i in range(6, 9):
            service.label(ME, f"r{i}", {"theme_code": "content",
                                        "taxonomy_version": "tax-v1"},
                          idempotency_key=f"c{i}", if_match='"1"')
        out = service.aggregates(TRAINER, cohort_id="c1",
                                 taxonomy_version="tax-v1")
        self.assertEqual(out["themes"]["assessment"],
                         {"n": 6, "state": "available"})
        self.assertEqual(out["themes"]["content"], {"state": "withheld"})
        # Complementary suppression: a withheld theme cell withholds
        # the respondent denominator so complements cannot be derived.
        self.assertEqual(out["respondents"], {"state": "withheld"})
        self.assertEqual(out["no_response"], {"state": "withheld"})
        self.assertEqual(out["not_applicable"], {"state": "withheld"})
        self.assertNotIn("redacted", json.dumps(out))

    def test_audit_failure_rolls_back_label(self):
        def boom(event):
            if event["action"] == "triage.labelled":
                raise RuntimeError("audit down")
        service, store, _ = make_service(audit=[])
        service._record = boom
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r0", {"theme_code": "assessment",
                                     "taxonomy_version": "tax-v1"},
                          idempotency_key="k1", if_match='"1"')
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(store.labels_for("r0"), ())

    def test_real_http_journey(self):
        service, _, _ = make_service()
        principals = {"me-token": ME, "tr-token": TRAINER}
        app = create_feedback_app(
            service, resolve_principal=lambda h: principals.get(
                h.get("x-test-principal")),
            check_unsafe=lambda h: h.get("x-csrf-token") == "csrf")
        server = make_server("127.0.0.1", 0, app,
                             handler_class=type("Q", (WSGIRequestHandler,),
                                                {"log_message":
                                                 lambda *a: None}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            def call(path, token, method="GET", body=None, extra=None):
                req = urllib.request.Request(
                    base + path, method=method,
                    data=json.dumps(body).encode() if body else None,
                    headers={"x-test-principal": token,
                             "content-type": "application/json",
                             **(extra or {})})
                try:
                    with urllib.request.urlopen(req) as resp:
                        return resp.status, json.loads(resp.read())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())
            status, body = call("/api/v1/feedback-responses?cohort_id=c1",
                                "me-token")
            self.assertEqual(status, 200)
            self.assertEqual(len(body["items"]), 12)
            status, _ = call("/api/v1/feedback-responses?cohort_id=c1",
                             "tr-token")
            self.assertEqual(status, 403)
            status, body = call(
                "/api/v1/feedback-responses/r0/triage-labels", "me-token",
                method="POST",
                body={"theme_code": "assessment",
                      "taxonomy_version": "tax-v1"},
                extra={"x-csrf-token": "csrf", "idempotency-key": "h1",
                       "if-match": '"1"'})
            self.assertEqual(status, 201)
            self.assertEqual(body["label_source"], "manual")
        finally:
            server.shutdown()


class TriageRegressionTests(unittest.TestCase):
    def test_org_admin_nlp_attempt_refused_and_recorded(self):
        service, _, events = make_service()
        admin = {"tenant_id": "t1", "user_id": "oa1",
                 "role": "OrgAdmin"}
        with self.assertRaises(TriageError) as ctx:
            service.label(admin, "r0",
                          {"theme_code": "assessment",
                           "taxonomy_version": "tax-v1",
                           "model": "auto"},
                          idempotency_key="oa1", if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)
        self.assertIn("nlp.activation_refused",
                      [e["action"] for e in events])

    def test_cross_tenant_taxonomy_not_resolvable(self):
        service, store, _ = make_service()
        store.add_response(FeedbackResponse(
            id="x1", tenant_id="t2", program_id="p1", cohort_id="c1",
            redacted_text="redacted", redaction_status="redacted",
            response_state="responded"))
        other = {"tenant_id": "t2", "user_id": "me2",
                 "role": "MEOfficer"}
        with self.assertRaises(TriageError) as ctx:
            service.label(other, "x1",
                          {"theme_code": "assessment",
                           "taxonomy_version": "tax-v1"},
                          idempotency_key="x1", if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)

    def test_malformed_label_fields_are_422_not_crash(self):
        service, _, _ = make_service()
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r0",
                          {"theme_code": ["assessment"],
                           "taxonomy_version": "tax-v1"},
                          idempotency_key="m1", if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)


class PrincipalValidationTests(unittest.TestCase):
    def test_malformed_principal_is_403_not_crash(self):
        service, _, _ = make_service()
        for bad in (None, "x", {**ME, "user_id": ["x"]},
                    {**ME, "user_id": 7}, {**ME, "user_id": ""},
                    {k: v for k, v in ME.items() if k != "user_id"}):
            with self.assertRaises(TriageError) as ctx:
                service.label(bad, "r0",
                              {"theme_code": "assessment",
                               "taxonomy_version": "tax-v1",
                               "model": "auto"},
                              idempotency_key="p1", if_match='"1"')
            self.assertEqual(ctx.exception.status, 403)


class P10AndSup09Tests(unittest.TestCase):
    def test_failed_mutation_leaves_no_success_event(self):
        service, store, events = make_service()
        with self.assertRaises(TriageError):
            service.label(ME, "r0", {"theme_code": "unknown",
                                     "taxonomy_version": "tax-v1"},
                          idempotency_key="f1", if_match='"1"')
        self.assertNotIn("triage.labelled",
                         [e["action"] for e in events])
        self.assertEqual(store.labels_for("r0"), ())

    def test_aggregates_held_without_history_proof(self):
        service, store, events = make_service()
        for i in range(6):
            service.label(ME, f"r{i}", {"theme_code": "assessment",
                                        "taxonomy_version": "tax-v1"},
                          idempotency_key=f"h{i}", if_match='"1"')
        unproved = TriageService(store, permit=permit,
                                 record_event=events.append,
                                 clock=lambda: NOW)
        out = unproved.aggregates(TRAINER, cohort_id="c1",
                                  taxonomy_version="tax-v1")
        cells = [out["respondents"], out["no_response"],
                  out["not_applicable"], *out["themes"].values()]
        self.assertTrue(all(c == {"state": "withheld"}
                            for c in cells))
