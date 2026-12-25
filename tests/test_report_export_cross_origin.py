"""The export routes, their preflight and their exposed header (no database)."""
import unittest
from types import SimpleNamespace

ORIGIN = "https://spa.example.test"


class ExportCrossOriginTests(unittest.TestCase):
    EXPORT = "/api/v1/reports/00000000-0000-4000-8000-000000000001/exports"

    def call(self, method, path, *, mounted=True):
        from qisha.composition import create_app

        def inner(name):
            def app(environ, start_response):
                start_response("200 OK", [("X-App", name)])
                return [b""]
            return app

        app = create_app(sessions=SimpleNamespace(policy=SimpleNamespace(allowed_origins={ORIGIN})),
                         reports_app=inner("reports"), allowed_origins=[ORIGIN],
                         **({"exports_app": inner("exports")} if mounted else {}))
        captured = {}
        app({"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_ORIGIN": ORIGIN},
            lambda status, headers: captured.update(status=int(status[:3]), headers=dict(headers)))
        return captured["status"], captured["headers"]

    def test_only_the_export_routes_reach_the_export_app(self):
        for method, path, name in (("POST", self.EXPORT, "exports"), ("GET", "/api/v1/export-requests", "exports"),
                                   ("GET", "/api/v1/reports", "reports"), ("GET", "/api/v1/reports/x", "reports"),
                                   ("GET", "/api/v1/reports/x/y/exports", "reports")):
            with self.subTest(path):
                self.assertEqual(self.call(method, path)[1].get("X-App"), name)
        self.assertEqual(self.call("GET", "/api/v1/export-requestsx")[0], 404)

    def test_unmounted_export_routes_stay_absent(self):
        self.assertEqual(self.call("POST", self.EXPORT, mounted=False)[1].get("X-App"), "reports")
        self.assertEqual(self.call("GET", "/api/v1/export-requests", mounted=False)[0], 404)

    def test_preflight_allows_the_headers_of_the_contract(self):
        for path in (self.EXPORT, "/api/v1/export-requests"):
            status, headers = self.call("OPTIONS", path)
            # API-RP-04 has no Idempotency-Key: every call is a new export.
            self.assertEqual((status, headers["Access-Control-Allow-Headers"]),
                             (204, "Content-Type, X-CSRF-Token"))

    def test_the_file_name_is_readable_across_origins(self):
        headers = self.call("POST", self.EXPORT)[1]
        self.assertEqual((headers["Access-Control-Allow-Origin"], headers["Access-Control-Expose-Headers"]),
                         (ORIGIN, "Content-Disposition"))
        self.assertEqual(self.call("GET", "/api/v1/reports")[1]["Access-Control-Expose-Headers"],
                         "Idempotent-Replayed")


if __name__ == "__main__":
    unittest.main()
