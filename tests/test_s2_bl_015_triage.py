"""S2-BL-015: manual triage and sanitized feedback (API-F-01..04)."""
import json
import threading
import unittest
import urllib.request
from io import BytesIO
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5
from datetime import datetime, timedelta, timezone
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m07.triage import (
    FeedbackResponse, InMemoryTriageStore, TaxonomyVersion,
    TriageError, TriageService,
)
from qisha.modules.m07.http import create_feedback_app

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
ME = {"tenant_id": "t1", "user_id": "me1", "role": "MEOfficer"}
TRAINER = {"tenant_id": "t1", "user_id": "tr1", "role": "Trainer"}


def key(value):
    return str(uuid5(NAMESPACE_URL, value))


def command(theme="assessment"):
    return {"label_kind": "theme", "theme_code": theme, "taxonomy_version_id": "tax-v1"}


def permit(principal, resource, action, scope):
    if (principal["tenant_id"] != scope["tenant_id"]
            or scope["program_id"] != "p1" or scope["cohort_id"] not in ("c1", "empty")):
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
    store.add_cohort("t1", "p1", "c1")
    store.add_cohort("t1", "p1", "empty")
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
                            clock=lambda: NOW)
    return service, store, events


class TriageTests(unittest.TestCase):
    def test_me_reads_only_redacted_trainer_denied(self):
        service, _, events = make_service()
        items, has_more = service.list_responses(ME, cohort_id="c1")
        self.assertFalse(has_more)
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
        label, original_version, replayed = service.label(ME, "r0", command("assessment"),
                              idempotency_key=key("k1"), if_match='"1"')
        self.assertEqual(label["label_source"], "manual")
        self.assertFalse(replayed)
        self.assertEqual(store.labels_for("r0", "t1")[0].classifier_id, "me1")
        self.assertNotIn("classifier_id", label)
        again, version, replayed = service.label(ME, "r0", command("assessment"),
                              idempotency_key=key("k1"), if_match='"1"')
        self.assertEqual(again["id"], label["id"])
        self.assertTrue(replayed)
        self.assertEqual(version, original_version)
        relabel, _, _ = service.label(ME, "r0", {"label_kind": "unclear",
                                                 "taxonomy_version_id": "tax-v1"},
                                idempotency_key=key("k2"), if_match='"2"')
        self.assertEqual(relabel["label_kind"], "unclear")
        self.assertIsNone(relabel["theme_code"])
        self.assertEqual(service.label(ME, "r0", command(), idempotency_key=key("k1"),
                                       if_match='"1"'), (label, original_version, True))
        self.assertEqual(len(store.labels_for("r0", "t1")), 2)
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r1", command("nope"),
                          idempotency_key=key("k3"), if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)

    def test_nlp_keys_refused_and_audited(self):
        service, _, events = make_service()
        for field in ("label_source", "confidence", "model", "suggestion"):
            with self.assertRaises(TriageError) as ctx:
                service.label(ME, "r0",
                              {**command(), field: "x"},
                              idempotency_key=key(f"n-{field}"), if_match='"1"')
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, "field_not_permitted")
        self.assertEqual(
            [e["action"] for e in events].count(
                "nlp.activation_refused"), 4)

    def test_aggregates_suppressed_and_states_separate(self):
        service, _, _ = make_service()
        for i in range(6):
            service.label(ME, f"r{i}", command("assessment"),
                          idempotency_key=key(f"a{i}"), if_match='"1"')
        for i in range(6, 9):
            service.label(ME, f"r{i}", command("content"),
                          idempotency_key=key(f"c{i}"), if_match='"1"')
        out = service.aggregates(TRAINER, cohort_id="c1",
                                 taxonomy_version="tax-v1")
        self.assertEqual(out, {"state": "withheld"})
        self.assertNotIn("redacted", json.dumps(out))
        with self.assertRaises(TriageError) as ctx:
            service.aggregates(ME, cohort_id="c1", taxonomy_version="tax-v1")
        self.assertEqual(ctx.exception.status, 403)

    def test_audit_failure_rolls_back_label(self):
        def boom(event):
            if event["action"] == "triage.labelled":
                raise RuntimeError("audit down")
        service, store, _ = make_service(audit=[])
        service._record = boom
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r0", command("assessment"),
                          idempotency_key=key("k1"), if_match='"1"')
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(store.labels_for("r0", "t1"), ())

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
                        return resp.status, json.loads(resp.read()), resp.headers
                except urllib.error.HTTPError as e:
                    with e:
                        return e.code, json.loads(e.read()), e.headers
            collection = "/api/v1/feedback-responses?cohort_id=c1"
            status, body, _ = call(collection,
                                "me-token")
            self.assertEqual(status, 200)
            self.assertEqual(len(body["data"]), 12)
            status, _, _ = call(collection, "tr-token")
            self.assertEqual(status, 403)
            _, first, _ = call(collection + "&limit=5", "me-token")
            cursor = quote(first["page"]["next_cursor"])
            _, second, _ = call(collection + f"&limit=5&cursor={cursor}", "me-token")
            self.assertTrue({row["id"] for row in first["data"]}.isdisjoint(
                row["id"] for row in second["data"]))
            status, error, _ = call(collection + f"&cursor={cursor}&triage_state=unlabelled",
                                    "me-token")
            self.assertEqual((status, error["code"]), (400, "invalid_cursor"))
            path = "/api/v1/feedback-responses/r0/triage-labels"
            status, error, _ = call(path, "me-token", method="POST", body=command())
            self.assertEqual((status, error["code"]), (403, "csrf_rejected"))
            headers = {"x-csrf-token": "csrf", "idempotency-key": key("h1"), "if-match": '"1"'}
            status, body, response_headers = call(
                path, "me-token", method="POST", body=command(), extra=headers)
            self.assertEqual(status, 201)
            self.assertEqual(body["label_source"], "manual")
            self.assertEqual(response_headers["ETag"], '"2"')
            self.assertIsNone(response_headers["Idempotent-Replayed"])
            status, replay, response_headers = call(
                path, "me-token", method="POST", body=command(), extra=headers)
            self.assertEqual((status, replay), (201, body))
            self.assertEqual(response_headers["Idempotent-Replayed"], "true")
        finally:
            server.shutdown()
            server.server_close()


class TriageRegressionTests(unittest.TestCase):
    def test_authority_failure_is_sanitized(self):
        def unavailable(headers):
            raise RuntimeError("sensitive internal provider error")

        service, _, _ = make_service()
        app = create_feedback_app(service, resolve_principal=unavailable,
                                  check_unsafe=lambda headers: False)
        response = {}

        def start_response(status, headers):
            response.update(status=status, headers=dict(headers))

        payload = json.loads(b"".join(app({
            "REQUEST_METHOD": "GET", "PATH_INFO": "/api/v1/feedback-responses",
            "wsgi.input": BytesIO(),
        }, start_response)))
        self.assertTrue(response["status"].startswith("503 "))
        self.assertEqual(response["headers"]["Content-Type"], "application/problem+json")
        self.assertEqual(payload["code"], "unavailable")
        self.assertNotIn("provider", json.dumps(payload))

    def test_org_admin_nlp_attempt_refused_and_recorded(self):
        service, _, events = make_service()
        admin = {"tenant_id": "t1", "user_id": "oa1",
                 "role": "OrgAdmin"}
        with self.assertRaises(TriageError) as ctx:
            service.label(admin, "unresolvable-target",
                          {"theme_code": "assessment",
                           "taxonomy_version": "tax-v1",
                           "model": "auto"},
                          idempotency_key=key("oa1"), if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)
        self.assertIn("nlp.activation_refused",
                      [e["action"] for e in events])

    def test_cross_tenant_taxonomy_not_resolvable(self):
        service, store, _ = make_service()
        store.add_cohort("t2", "p1", "c1")
        store.add_response(FeedbackResponse(
            id="x1", tenant_id="t2", program_id="p1", cohort_id="c1",
            redacted_text="redacted", redaction_status="redacted",
            response_state="responded"))
        other = {"tenant_id": "t2", "user_id": "me2",
                 "role": "MEOfficer"}
        with self.assertRaises(TriageError) as ctx:
            service.label(other, "x1",
                          command("assessment"),
                          idempotency_key=key("x1"), if_match='"1"')
        self.assertEqual(ctx.exception.status, 422)

    def test_malformed_label_fields_are_422_not_crash(self):
        service, _, _ = make_service()
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r0",
                          {**command(), "theme_code": ["assessment"]},
                          idempotency_key=key("m1"), if_match='"1"')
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
                              idempotency_key=key("p1"), if_match='"1"')
            self.assertEqual(ctx.exception.status, 403)


class P10AndSup09Tests(unittest.TestCase):
    def test_failed_mutation_leaves_no_success_event(self):
        service, store, events = make_service()
        with self.assertRaises(TriageError):
            service.label(ME, "r0", command("unknown"),
                          idempotency_key=key("f1"), if_match='"1"')
        self.assertNotIn("triage.labelled",
                         [e["action"] for e in events])
        self.assertEqual(store.labels_for("r0", "t1"), ())

    def test_aggregates_held_without_history_proof(self):
        service, store, events = make_service()
        for i in range(6):
            service.label(ME, f"r{i}", command("assessment"),
                          idempotency_key=key(f"h{i}"), if_match='"1"')
        unproved = TriageService(store, permit=permit,
                                 record_event=events.append,
                                 clock=lambda: NOW)
        out = unproved.aggregates(TRAINER, cohort_id="c1",
                                  taxonomy_version="tax-v1")
        self.assertEqual(out, {"state": "withheld"})
        self.assertEqual(unproved.aggregates(TRAINER, cohort_id="c1", taxonomy_version="unproved"),
                         {"state": "withheld"})

    def test_assignment_revalidated_before_replay_and_text_release(self):
        service, store, _ = make_service()
        service.label(ME, "r0", command(), idempotency_key=key("revoked"), if_match='"1"')
        scopes = []

        def revoked(principal, resource, action, scope):
            scopes.append(scope)
            return False

        service._permit = revoked
        for request in (
            lambda: service.label(ME, "r0", command(), idempotency_key=key("revoked"), if_match='"1"'),
            lambda: service.get_response(ME, "r0"),
            lambda: service.list_responses(ME, cohort_id="c1"),
        ):
            with self.assertRaises(TriageError) as ctx:
                request()
            self.assertEqual(ctx.exception.status, 404)
        self.assertTrue(all(s["program_id"] == "p1" and s["cohort_id"] == "c1" for s in scopes))
        self.assertEqual(len(store.labels_for("r0", "t1")), 1)

    def test_assigned_empty_cohort(self):
        service, _, _ = make_service()
        self.assertEqual(service.list_responses(ME, cohort_id="empty"), ([], False))

    def test_replay_expiry_and_strong_precondition(self):
        service, store, _ = make_service()
        service.label(ME, "r0", command(), idempotency_key=key("old"), if_match='"1"')
        service._clock = lambda: NOW + timedelta(minutes=5)
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r0", command(), idempotency_key=key("old"), if_match='"1"')
        self.assertEqual(ctx.exception.status, 409)
        with self.assertRaises(TriageError) as ctx:
            service.label(ME, "r0", command(), idempotency_key=key("weak"), if_match='W/"2"')
        self.assertEqual(ctx.exception.status, 412)
        self.assertEqual(len(store.labels_for("r0", "t1")), 1)

    def test_same_response_id_in_another_tenant_keeps_label_history_isolated(self):
        service, store, _ = make_service()
        store.add_cohort("t2", "p1", "c1")
        store.add_response(FeedbackResponse(
            "r0", "t2", "p1", "c1", "other text", "redacted", "responded"))
        service.label(ME, "r0", command(), idempotency_key=key("isolated"), if_match='"1"')
        other = service.get_response({**ME, "tenant_id": "t2"}, "r0")
        self.assertEqual(other["redacted_text"], "other text")
        self.assertNotIn("current_label", other)
