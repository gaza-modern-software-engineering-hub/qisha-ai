"""S2-BL-016: contracted AR/EN catalogue (API-L-01) and its HTTP boundary."""
import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace

from qisha.modules.m00.contracts import ExactNumber
from qisha.modules.m15 import catalogue, numbers
from qisha.modules.m15.ports import create_locale_app

CATALOGUE = "/api/v1/i18n/catalog"


class CatalogueContentTests(unittest.TestCase):
    def test_projection_matches_the_closed_contract_shape(self):
        for locale in ("ar", "en"):
            payload = catalogue.message_catalogue(locale)
            self.assertEqual(set(payload), {"locale", "messages", "status_dictionary"})
            self.assertEqual(payload["locale"], locale)
            for section in ("messages", "status_dictionary"):
                self.assertTrue(all(isinstance(text, str) and text.strip()
                                    for text in payload[section].values()))
        with self.assertRaises(ValueError):
            catalogue.message_catalogue("fr")

    def test_both_languages_define_the_same_keys(self):
        arabic, english = (catalogue.message_catalogue(locale) for locale in ("ar", "en"))
        for section in ("messages", "status_dictionary"):
            self.assertEqual(set(arabic[section]), set(english[section]))

    def test_dictionary_covers_required_states_reasons_and_units(self):
        terms = set(catalogue.message_catalogue("en")["status_dictionary"])
        self.assertLessEqual({"unavailable", "abstained", "withheld", "unclear"}, terms)
        self.assertLessEqual({"pct", "pp", "raw"}, terms)
        self.assertLessEqual(set(numbers._REASON_STATES), terms)

    def test_design_wording_is_exact(self):
        arabic, english = (catalogue.message_catalogue(locale)["status_dictionary"] for locale in ("ar", "en"))
        self.assertEqual((arabic["withheld"], english["withheld"]),
                         ("محجوب لحماية الخصوصية", "Suppressed for privacy"))
        self.assertEqual((arabic["unavailable"], english["unavailable"]), ("غير متاح", "Unavailable"))

    def test_the_approved_loop_reasons_keep_their_exact_labels(self):
        approved = {
            "REV-EVIDENCE-SUPPORTS": ("The evidence supports the draft", "الدليل يدعم المسودة"),
            "REV-SCOPE-NARROWED": ("Scope narrowed", "تضييق النطاق"),
            "REV-WORDING-CLARIFIED": ("Wording clarified", "توضيح الصياغة"),
            "REV-EVIDENCE-INSUFFICIENT": ("The evidence is not sufficient", "الدليل غير كافٍ"),
            "REV-FEEDBACK-CONTRADICTS": ("Feedback evidence does not support the draft",
                                         "دليل التغذية الراجعة لا يدعم المسودة"),
            "REV-NOT-APPLICABLE": ("Not applicable to this group", "لا تنطبق على هذه المجموعة"),
            "REV-ALREADY-ADDRESSED": ("Already addressed", "تمت معالجتها مسبقًا"),
            "LOOP-FOLLOWUP-RECORDED": ("Follow-up recorded", "تم تسجيل المتابعة"),
            "LOOP-DRAFT-REJECTED": ("Draft rejected, no action follows", "رُفضت المسودة ولا يتبعها إجراء"),
            "LOOP-NO-ACTION-NEEDED": ("No corrective action needed", "لا حاجة إلى إجراء تصحيحي"),
            "LOOP-DECISION-RECONSIDERED": ("Decision needs reconsideration", "القرار يحتاج إلى إعادة نظر"),
            "LOOP-ESCALATED-REVIEW": ("Reopened after escalation", "أُعيد الفتح بعد التصعيد"),
        }
        arabic, english = (catalogue.message_catalogue(locale)["status_dictionary"] for locale in ("ar", "en"))
        self.assertEqual({code: (english.get(code), arabic.get(code)) for code in approved}, approved)
        self.assertEqual({code for code in english if code.startswith(("REV-", "LOOP-"))}, set(approved))

    def test_ac_044_same_exact_value_with_the_catalogue_unit_visible(self):
        value = ExactNumber(25, 2)
        shown = {locale: numbers.format_exact(value, "pp", locale) for locale in ("ar", "en")}
        self.assertEqual({item["exact"] for item in shown.values()}, {"25/2"})
        self.assertEqual({item["display"] for item in shown.values()}, {"12.50"})
        for locale, item in shown.items():
            unit = catalogue.message_catalogue(locale)["status_dictionary"]["pp"]
            self.assertTrue(item["display_text"].endswith(unit), item)

    def test_problem_titles_agree_with_the_session_transport(self):
        from qisha import composition

        shared = set(catalogue.PROBLEM_TITLES) & set(composition._MESSAGES)
        self.assertLessEqual({"unauthenticated", "not_found", "unavailable"}, shared)
        for code in shared:
            self.assertEqual(catalogue.PROBLEM_TITLES[code], composition._MESSAGES[code], code)


class CatalogueHttpTests(unittest.TestCase):
    def setUp(self):
        self.actor = SimpleNamespace(user_id="synthetic")
        self.app = create_locale_app(
            open_application=lambda proof: nullcontext(object()),
            request_context=lambda headers: (headers, headers.get("cookie", ""), None),
            current_session=lambda sql, proof: self.actor if proof == "current" else None)

    def call(self, *, query="", cookie="current", method="GET", path=CATALOGUE, **headers):
        captured = {}
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "HTTP_COOKIE": cookie, **headers}
        body = b"".join(self.app(environ, lambda status, items: captured.update(
            status=int(status[:3]), headers={k.lower(): v for k, v in items})))
        return captured["status"], captured["headers"], json.loads(body) if body else None

    def test_locale_parameter_selects_the_language_over_the_header(self):
        status, headers, body = self.call(query="locale=ar", HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual((status, body), (200, catalogue.message_catalogue("ar")))
        self.assertEqual(headers["content-language"], "ar")
        self.assertEqual(self.call(HTTP_ACCEPT_LANGUAGE="ar")[2]["locale"], "ar")
        self.assertEqual(self.call()[2]["locale"], "en")

    def test_etag_revalidates_only_for_a_current_session(self):
        _, headers, _ = self.call(query="locale=ar")
        self.assertEqual(headers["cache-control"], "private, no-cache")
        etag = headers["etag"]
        for sent in (etag, "W/" + etag, '"other", ' + etag, "*"):
            status, again, body = self.call(query="locale=ar", HTTP_IF_NONE_MATCH=sent)
            self.assertEqual((status, again["etag"], body), (304, etag, None))
        self.assertEqual(self.call(query="locale=en", HTTP_IF_NONE_MATCH=etag)[0], 200)
        status, headers, body = self.call(query="locale=ar", cookie="", HTTP_IF_NONE_MATCH=etag)
        self.assertEqual((status, body["code"]), (401, "unauthenticated"))
        self.assertNotIn("etag", headers)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(self.call(cookie="expired")[0], 401)

    def test_unknown_and_invalid_parameters_are_refused_without_echo(self):
        status, _, body = self.call(query="tenant=secret-value")
        self.assertEqual((status, body["code"]), (400, "unknown_parameter"))
        for query in ("locale=secret-value", "locale=", "locale=ar&locale=en"):
            status, _, body = self.call(query=query, HTTP_ACCEPT_LANGUAGE="ar")
            self.assertEqual((status, body["code"]), (422, "validation_failed"))
            self.assertEqual(body["errors"], [{"pointer": "locale", "code": "not_permitted"}])
            self.assertEqual(body["title"], catalogue.PROBLEM_TITLES["validation_failed"][1])
            self.assertNotIn("secret-value", json.dumps(body))
        self.assertEqual(body["type"], "urn:qisha:problem:validation_failed")

    def test_other_methods_and_paths_are_refused(self):
        self.assertEqual(self.call(method="POST")[0], 405)
        self.assertEqual(self.call(method="GET", path="/api/v1/me/preferences")[0], 405)
        self.assertEqual(self.call(path=CATALOGUE + "/x")[0], 404)

    def test_a_dependency_failure_is_a_generic_unavailable(self):
        def broken(proof):
            raise OSError("private detail")

        self.app = create_locale_app(open_application=broken,
                                     request_context=lambda headers: (headers, "current", None),
                                     current_session=lambda sql, proof: self.actor)
        with self.assertLogs("qisha.modules.m15.locale_http", "ERROR") as logs:
            status, _, body = self.call()
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("private detail", json.dumps(body) + "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
