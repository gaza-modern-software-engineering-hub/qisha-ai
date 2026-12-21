"""S2-BL-016 AR/EN catalog and preferences, actual HTTP."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from fractions import Fraction
from wsgiref.simple_server import make_server

from qisha.composition import create_i18n_profile
from qisha.modules.m15.i18n_http import PreferenceService
from qisha.modules.m15.catalog import catalog, format_value

USER = {"user_id": "u-1", "tenant_id": "tenant-a", "role": "MEOfficer"}


class CatalogTests(unittest.TestCase):
    def test_value_parity_and_units(self):
        ar = format_value(Fraction(25, 2), "pp", "ar")
        en = format_value(Fraction(25, 2), "pp", "en")
        self.assertEqual(ar["value"], en["value"])
        self.assertTrue(ar["display"].endswith("pp"))
        self.assertTrue(en["display"].endswith("pp"))
        self.assertEqual(ar["direction"], "rtl")
        self.assertEqual(en["direction"], "ltr")
        indic = format_value(Fraction(80), "percent", "ar",
                             "arabic_indic")
        self.assertEqual(indic["value"], "80")
        self.assertIn("٨٠", indic["display"])

    def test_catalog_complete_both_locales(self):
        ar, en = catalog("ar"), catalog("en")
        self.assertEqual(set(ar["statuses"]), set(en["statuses"]))
        self.assertEqual(set(ar["units"]), {"pp", "percent", "raw"})
        self.assertEqual(len(ar["journeys"]), 8)
        self.assertNotIn("anonymous", en["statuses"]["withheld"].lower())

    def test_actual_http_catalog_and_preferences(self):
        app = create_i18n_profile(
            resolve_principal=lambda e: USER
            if e.get("HTTP_X_USER") == "u" else None,
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok",
            preferences=PreferenceService())
        server = make_server("127.0.0.1", 0, app)
        threading.Thread(target=server.serve_forever,
                         daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def call(method, path, user="u", body=None, headers=None):
            req = urllib.request.Request(
                base + path, method=method,
                data=json.dumps(body).encode() if body else None,
                headers={"X-User": user,
                         "Content-Type": "application/json",
                         **(headers or {})})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, dict(r.headers), \
                        json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, dict(e.headers), \
                        json.loads(e.read() or b"{}")
        try:
            status, headers, payload = call(
                "GET", "/api/v1/i18n/catalog?locale=ar")
            self.assertEqual(status, 200)
            self.assertEqual(payload["direction"], "rtl")
            etag = headers["ETag"]
            status, _, _ = call(
                "GET", "/api/v1/i18n/catalog?locale=ar",
                headers={"If-None-Match": etag})
            self.assertEqual(status, 304)
            status, _, _ = call("GET", "/api/v1/i18n/catalog",
                                user="x")
            self.assertEqual(status, 401)
            status, _, payload = call(
                "PATCH", "/api/v1/me/preferences",
                body={"locale": "en", "digits": "arabic_indic"},
                headers={"X-CSRF": "ok"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["direction"], "ltr")
            status, _, _ = call(
                "PATCH", "/api/v1/me/preferences",
                body={"locale": "fr"}, headers={"X-CSRF": "ok"})
            self.assertEqual(status, 422)
            status, _, _ = call(
                "PATCH", "/api/v1/me/preferences",
                body={"locale": "ar"})
            self.assertEqual(status, 403)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
