"""Local integration patch: the ML service client against a real local HTTP server (standard library), covering transport, tenant scoping, error mapping and the disabled default."""
import json
import re
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from qisha.integrations.ml_service.client import MlServiceClient, MlServiceConfig, MlServiceDisabled, MlServiceError  # noqa: E402

SEEN = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, payload):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        SEEN.append((self.command, self.path, self.headers.get("Authorization"), body))
        if "denied" in self.path:
            return self._send(403, {"error": {"code": "tenant_mismatch", "category": "authorization", "message": "x", "retryable": False, "correlation_id": "c-1"}})
        if "flaky" in self.path:
            return self._send(503, {"error": {"code": "database_error", "category": "unavailable", "message": "x", "retryable": True, "correlation_id": "c-2"}})
        if "garbage" in self.path:
            return self._send(500, "not an error object")
        return self._send(200, {"state": "MODEL_UNAVAILABLE", "echo": body})

    do_GET = do_POST = _handle


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def client(self, **kw):
        cfg = dict(base_url=self.url, enabled=True, allow_insecure_loopback=True, timeout_seconds=3.0)
        cfg.update(kw)
        return MlServiceClient(MlServiceConfig(**cfg), lambda tenant: "token-for-" + tenant)

    def setUp(self):
        SEEN.clear()

    def test_disabled_by_default_and_makes_no_call(self):
        client = MlServiceClient(MlServiceConfig(base_url=self.url), lambda t: "x")
        with self.assertRaises(MlServiceDisabled):
            client.model_availability("T-A", "WITHDRAWAL_RISK")
        self.assertEqual(SEEN, [])

    def test_plain_http_is_refused_unless_loopback_development_is_set(self):
        with self.assertRaises(ValueError):
            MlServiceClient(MlServiceConfig(base_url=self.url, enabled=True), lambda t: "x")
        with self.assertRaises(ValueError):
            MlServiceClient(MlServiceConfig(base_url="http://example.com", enabled=True, allow_insecure_loopback=True), lambda t: "x")
        MlServiceClient(MlServiceConfig(base_url="https://ml.internal.example", enabled=True), lambda t: "x")

    def test_request_shape_token_and_tenant_path(self):
        got = self.client().predict("T-A", "WITHDRAWAL_RISK", "L1", "C1", 320.0)
        self.assertEqual(got["state"], "MODEL_UNAVAILABLE")
        method, path, auth, body = SEEN[0]
        self.assertEqual((method, path), ("POST", "/v121/tenants/T-A/objectives/WITHDRAWAL_RISK/predictions"))
        self.assertEqual(auth, "Bearer token-for-T-A")
        self.assertEqual(body, {"learner_id": "L1", "course_id": "C1", "as_of": 320.0})

    def test_every_read_operation_uses_its_documented_path(self):
        c = self.client()
        c.model_availability("T-A", "WITHDRAWAL_RISK")
        c.objective_readiness("T-A", "WITHDRAWAL_RISK")
        c.monitoring("T-A", "WITHDRAWAL_RISK")
        c.training_status("T-A", "J-123")
        c.lifecycle_events("T-A")
        self.assertEqual([p for _, p, _, _ in SEEN], ["/v121/tenants/T-A/objectives/WITHDRAWAL_RISK/model-availability", "/v121/tenants/T-A/objectives/WITHDRAWAL_RISK/readiness",
                                                       "/v121/tenants/T-A/objectives/WITHDRAWAL_RISK/monitoring", "/v121/tenants/T-A/training-requests/J-123", "/v121/tenants/T-A/lifecycle-events"])

    def test_unsafe_tenant_and_path_segments_are_refused_before_any_call(self):
        c = self.client()
        for bad in ("../T-B", "T-A/x", "", "T A", None, "x" * 200):
            with self.assertRaises(ValueError):
                c.model_availability(bad, "WITHDRAWAL_RISK")
        for bad in ("../x", "a/b", "", "a?b=1"):
            with self.assertRaises(ValueError):
                c.model_availability("T-A", bad)
        self.assertEqual(SEEN, [])

    def test_service_errors_keep_the_services_own_fields_and_never_the_token(self):
        with self.assertRaises(MlServiceError) as cm:
            self.client().model_availability("T-A", "denied")
        e = cm.exception
        self.assertEqual((e.status, e.code, e.category, e.retryable, e.correlation_id), (403, "tenant_mismatch", "authorization", False, "c-1"))
        self.assertNotIn("token", str(e) + repr(e))
        with self.assertRaises(MlServiceError) as cm:
            self.client().model_availability("T-A", "flaky")
        self.assertTrue(cm.exception.retryable)
        with self.assertRaises(MlServiceError) as cm:
            self.client().model_availability("T-A", "garbage")
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.retryable), (500, "unparseable_error", True))

    def test_an_unreachable_service_is_a_retryable_503(self):
        dead = self.client(base_url="http://127.0.0.1:1", timeout_seconds=2.0)
        with self.assertRaises(MlServiceError) as cm:
            dead.model_availability("T-A", "WITHDRAWAL_RISK")
        self.assertEqual((cm.exception.status, cm.exception.retryable), (503, True))

    def test_repr_does_not_expose_configuration_or_tokens(self):
        self.assertNotIn("token", repr(self.client()))
        self.assertNotIn(self.url, repr(self.client()))


if __name__ == "__main__":
    unittest.main()


class ContractTests(unittest.TestCase):
    """Every client operation must exist in the released ML v1.22 contract (method + path template). The client must not call anything the service does not offer."""

    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).resolve().parent / "fixtures" / "ml_v122_operations.json"
        cls.operations = set(json.loads(fixture.read_text(encoding="utf-8"))["operations"])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_every_client_operation_is_in_the_released_contract(self):
        client = MlServiceClient(MlServiceConfig(base_url=self.url, enabled=True, allow_insecure_loopback=True), lambda t: "x")
        calls = [
            (lambda: client.model_availability("T-A", "OBJ"), "GET", "/v121/tenants/{tenant_id}/objectives/{objective}/model-availability"),
            (lambda: client.objective_readiness("T-A", "OBJ"), "GET", "/v121/tenants/{tenant_id}/objectives/{objective}/readiness"),
            (lambda: client.predict("T-A", "OBJ", "L1", "C1", 1.0), "POST", "/v121/tenants/{tenant_id}/objectives/{objective}/predictions"),
            (lambda: client.request_training("T-A", "OBJ", ["D1"], {}), "POST", "/v121/tenants/{tenant_id}/objectives/{objective}/training-requests"),
            (lambda: client.training_status("T-A", "J-1"), "GET", "/v121/tenants/{tenant_id}/training-requests/{request_id}"),
            (lambda: client.monitoring("T-A", "OBJ"), "GET", "/v121/tenants/{tenant_id}/objectives/{objective}/monitoring"),
            (lambda: client.lifecycle_events("T-A"), "GET", "/v121/tenants/{tenant_id}/lifecycle-events"),
            (lambda: client.ingest_records("T-A", [("learner", {})]), "POST", "/v121/tenants/{tenant_id}/record-batches"),
        ]
        for call, method, template in calls:
            SEEN.clear()
            call()
            self.assertIn("%s %s" % (method, template), self.operations)
            got_method, got_path = SEEN[0][0], SEEN[0][1]
            regex = "^" + re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(template)) + "$"
            self.assertEqual(got_method, method)
            self.assertRegex(got_path, regex)

    def test_the_unreleased_deletion_operation_is_gone(self):
        self.assertFalse(hasattr(MlServiceClient, "delete_learner_data"))
        self.assertFalse(any("retention" in op for op in self.operations))
