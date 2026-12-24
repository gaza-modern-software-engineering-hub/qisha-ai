"""Cross-origin headers of the report routes, and only of those."""
import unittest
from types import SimpleNamespace

ORIGIN = "https://spa.example.test"


class ReportCrossOriginTests(unittest.TestCase):
    def call(self, method, path, origin=ORIGIN):
        from qisha.composition import create_app

        def inner(environ, start_response):
            start_response("200 OK", [])
            return [b""]

        app = create_app(sessions=SimpleNamespace(policy=SimpleNamespace(allowed_origins={ORIGIN})),
                         results_app=inner, reports_app=inner, allowed_origins=[ORIGIN])
        captured = {}
        app({"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_ORIGIN": origin},
            lambda status, headers: captured.update(status=int(status[:3]), headers=dict(headers)))
        return captured["status"], captured["headers"]

    def test_report_preflight_allows_the_idempotency_key(self):
        status, headers = self.call("OPTIONS", "/api/v1/reports")
        self.assertEqual((status, headers["Access-Control-Allow-Headers"]),
                         (204, "Content-Type, X-CSRF-Token, Idempotency-Key"))
        self.assertEqual(self.call("OPTIONS", "/api/v1/reports", "https://other.example.test")[0], 403)

    def test_report_response_exposes_the_replay_marker(self):
        self.assertEqual(self.call("POST", "/api/v1/reports")[1]["Access-Control-Expose-Headers"],
                         "Idempotent-Replayed")
        self.assertNotIn("Access-Control-Expose-Headers",
                         self.call("POST", "/api/v1/reports", "https://other.example.test")[1])

    def test_other_routes_are_unchanged(self):
        for path in ("/api/v1/session", "/api/v1/calculation-runs", "/api/v1/reportsx"):
            with self.subTest(path=path):
                self.assertEqual(self.call("OPTIONS", path)[1]["Access-Control-Allow-Headers"],
                                 "Content-Type, X-CSRF-Token")
        self.assertNotIn("Access-Control-Expose-Headers", self.call("GET", "/api/v1/calculation-runs")[1])


if __name__ == "__main__":
    unittest.main()
