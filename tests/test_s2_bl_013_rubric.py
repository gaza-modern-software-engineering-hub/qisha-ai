"""PR50 slices 1-2: rubric and occurrence content, links, roles and mounting (no database)."""

import io
import json
import unittest
from uuid import uuid4

import support_competency as fixtures

from qisha.modules.m01 import session
from qisha.modules.m04.measurement import check_links, validate
from qisha.modules.m04.skill_definition import Rejected, Skill, content_text, fingerprint


def occurrence(**changes):
    return {
        "instrument_version_id": str(uuid4()), "rubric_version_id": str(uuid4()), "occasion": "practical-1",
        "opens_at": "2026-12-01T08:00:00Z", "closes_at": "2026-12-01T16:00:00Z", **changes,
    }


class RubricContentTests(unittest.TestCase):
    def test_both_fixtures_and_every_supported_shape_are_accepted(self):
        for name, document in fixtures.valid_documents().items():
            with self.subTest(name):
                self.assertEqual(json.loads(validate("rubrics", document)), document)

    def test_invalid_vacuous_and_mixed_type_documents_are_refused(self):
        for name, document in fixtures.invalid_documents().items():
            with self.subTest(name), self.assertRaises(Rejected):
                validate("rubrics", document)

    def test_occurrence_content(self):
        for document in (occurrence(), occurrence(additional_assessor_id=str(uuid4()))):
            self.assertEqual(json.loads(validate("assessment-occurrences", document)), document)
        for name, document in {
            "window reversed": occurrence(closes_at="2026-12-01T07:00:00Z"),
            "not UTC": occurrence(opens_at="2026-12-01T08:00:00+03:00"),
            "impossible date": occurrence(opens_at="2026-13-01T08:00:00Z"),
            "assessor not an identifier": occurrence(additional_assessor_id="someone"),
            "unknown key": occurrence(note="x"),
        }.items():
            with self.subTest(name), self.assertRaises(Rejected):
                validate("assessment-occurrences", document)


class RubricLinkTests(unittest.TestCase):
    def setUp(self):
        self.tenant = str(uuid4())
        self.scope = (str(uuid4()), str(uuid4()), None)
        self.rows = {}
        self.skill = self.row("skills", content_text(
            {"title_ar": "مهارة", "title_en": "Skill", "outcome_ar": "ناتج", "outcome_en": "Outcome"}))
        self.instrument = self.instrument_row("observed_performance")

    def row(self, kind, content, *, code="SYN-1", status="approved"):
        row = Skill(id=str(uuid4()), tenant_id=self.tenant, scope=self.scope, kind=kind, code=code,
                    namespace="default", def_version="v1", content=content, drafted_by=str(uuid4()),
                    version=3, status=status, content_sha256=fingerprint(content))
        self.rows[row.id] = row
        return row

    def instrument_row(self, measurement_type):
        return self.row("instruments", validate("instruments", {
            "measurement_type": measurement_type, "scale_l": 0, "scale_u": 4,
            "items": [{"item_version_id": str(uuid4()), "def_version": "v1"}]}))

    def check(self, row):
        check_links(row, lambda _tenant, key: self.rows.get(key))

    def rubric(self, *, instrument=None, code="SYN-R", provenance="synthetic"):
        document = fixtures.fixture_a(self.skill.id, (instrument or self.instrument).id)
        document["provenance"] = provenance
        return self.row("rubrics", validate("rubrics", document), code=code, status="draft")

    def test_rubric_needs_an_observed_performance_instrument(self):
        self.check(self.rubric())
        with self.assertRaises(Rejected):
            self.check(self.rubric(instrument=self.instrument_row("knowledge")))

    def test_synthetic_prefix_matches_the_provenance(self):
        for code, provenance in (("R-1", "synthetic"), ("SYN-R", "institutional")):
            with self.subTest(code), self.assertRaises(Rejected):
                self.check(self.rubric(code=code, provenance=provenance))
        self.check(self.rubric(code="R-1", provenance="institutional"))

    def test_occurrence_links_the_rubric_instrument(self):
        rubric = self.rubric()
        self.rows[rubric.id] = Skill(**{**rubric.__dict__, "status": "approved"})
        document = occurrence(instrument_version_id=self.instrument.id, rubric_version_id=rubric.id)
        self.check(self.row("assessment-occurrences", validate("assessment-occurrences", document)))
        other = occurrence(instrument_version_id=self.instrument_row("observed_performance").id,
                           rubric_version_id=rubric.id)
        with self.assertRaises(Rejected):
            self.check(self.row("assessment-occurrences", validate("assessment-occurrences", other)))


class DefinitionMountingTests(unittest.TestCase):
    ORIGIN = "https://l2.example.test"

    def setUp(self):
        from qisha.composition import create_app, create_definitions_app

        self.calls = []

        def handler(method, path, headers, body=None):
            self.calls.append((method, path, headers, body))
            return 201, {"Content-Type": "application/json", "ETag": '"1"'}, {"ok": True}

        class Sessions:
            policy = type("P", (), {"allowed_origins": frozenset({self.ORIGIN})})

        self.app = create_app(sessions=Sessions(), definitions_app=create_definitions_app(handler),
                              allowed_origins=(self.ORIGIN,))

    def call(self, method, path, body=b"", **extra):
        seen = {}
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "",
                   "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body), **extra}
        payload = b"".join(self.app(environ, lambda status, headers: seen.update(
            status=status, headers=dict(headers))))
        return seen["status"], seen["headers"], json.loads(payload) if payload else None

    def test_definition_routes_are_reachable_through_create_app(self):
        status, headers, payload = self.call(
            "POST", "/api/v1/definitions/rubrics", b'{"a":1}', HTTP_IDEMPOTENCY_KEY="k",
            HTTP_IF_NONE_MATCH="x", HTTP_ORIGIN=self.ORIGIN, CONTENT_TYPE="application/json")
        self.assertEqual((status.split()[0], payload), ("201", {"ok": True}))
        self.assertEqual(headers["ETag"], '"1"')
        self.assertIn("ETag", headers["Access-Control-Expose-Headers"])
        method, path, sent, body = self.calls[0]
        self.assertEqual((method, path, body), ("POST", "/api/v1/definitions/rubrics", {"a": 1}))
        self.assertEqual((sent["Idempotency-Key"], sent["Content-Type"]), ("k", "application/json"))

    def test_bad_or_oversize_bodies_never_reach_the_handler(self):
        for body, expected in ((b"{", "400"), (b'"x"' , "400"), (b" " * (192 * 1024 + 1), "413")):
            status, _, payload = self.call("POST", "/api/v1/definitions/rubrics", body)
            self.assertEqual(status.split()[0], expected)
        self.assertEqual(self.calls, [])

    def test_non_finite_numbers_never_reach_the_handler(self):
        for body in (b'{"a": NaN}', b'{"a": Infinity}', b'{"a": -Infinity}'):
            self.assertEqual(self.call("POST", "/api/v1/definitions/rubrics", body)[0].split()[0], "400")
        self.assertEqual(self.calls, [])

    def test_preflight_allows_the_contracted_write_headers(self):
        _, headers, _ = self.call("OPTIONS", "/api/v1/definitions/rubrics", HTTP_ORIGIN=self.ORIGIN)
        for name in ("Idempotency-Key", "If-Match"):
            self.assertIn(name, headers["Access-Control-Allow-Headers"])

    def test_unmounted_definitions_stay_not_found(self):
        class Sessions:
            policy = type("P", (), {"allowed_origins": frozenset()})

        from qisha.composition import create_app

        self.app = create_app(sessions=Sessions())
        self.assertEqual(self.call("GET", "/api/v1/definitions/rubrics")[0].split()[0], "404")


if __name__ == "__main__":
    unittest.main()
