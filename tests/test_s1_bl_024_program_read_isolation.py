"""Red HTTP contracts for W04-03 P-01/P-03/P-06/P-08 (AC-208–210).

This newly authored L2 synthetic fixture reuses F05-03's collision pattern and
identifiers. Extra rows distinguish a missing resource, a foreign resource and
an existing local resource outside the reader's grants. The session callback
stands in for the trusted session/scope resolver at the handler boundary.
"""

from dataclasses import dataclass
from importlib import import_module
from json import dumps
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def fixture_id(suffix):
    return f"f0503000-0000-4000-8000-{suffix:012x}"


TENANT_A, TENANT_B = fixture_id(0xA), fixture_id(0xB)
SHARED_COHORT, SHARED_PROGRAM = fixture_id(0x10), fixture_id(0x11)
FOREIGN_PROGRAM, FOREIGN_COHORT = fixture_id(0x20), fixture_id(0x21)
UNGRANTED_PROGRAM, UNGRANTED_COHORT = fixture_id(0x22), fixture_id(0x23)
MISSING = fixture_id(0x99)
PROGRAMS = "/api/v1/programs"
COHORTS = "/api/v1/cohorts"
MODULE = "qisha.modules.m03.program_read_http"


@dataclass(frozen=True)
class FixtureSession:
    tenant_id: str
    program_ids: frozenset[str]
    cohort_ids: frozenset[str]


def program(resource_id, code):
    return {
        "id": resource_id, "program_code": code,
        "title_ar": f"برنامج اصطناعي {code}", "title_en": f"Synthetic program {code}",
        "program_version": "1", "version": 1,
    }


def cohort(resource_id, program_id, code):
    return {
        "id": resource_id, "program_id": program_id, "cohort_code": code,
        "period_start": "2030-01-01", "period_end": "2030-02-01", "version": 1,
    }


class ProgramReadIsolationTests(unittest.TestCase):
    def setUp(self):
        # Both sessions can see their local copies of the shared identifiers.
        self.sessions = {
            "l2-session-a": FixtureSession(
                TENANT_A, frozenset({SHARED_PROGRAM}), frozenset({SHARED_COHORT}),
            ),
            "l2-session-b": FixtureSession(
                TENANT_B, frozenset({SHARED_PROGRAM, FOREIGN_PROGRAM}),
                frozenset({SHARED_COHORT, FOREIGN_COHORT}),
            ),
        }
        self.programs = {
            (TENANT_A, UNGRANTED_PROGRAM): program(UNGRANTED_PROGRAM, "L2-Program-A-Hidden"),
            (TENANT_B, FOREIGN_PROGRAM): program(FOREIGN_PROGRAM, "L2-Program-B-Only"),
            (TENANT_A, SHARED_PROGRAM): program(SHARED_PROGRAM, "L2-Program-A"),
            (TENANT_B, SHARED_PROGRAM): program(SHARED_PROGRAM, "L2-Program-B"),
        }
        self.cohorts = {
            (TENANT_A, UNGRANTED_COHORT): cohort(UNGRANTED_COHORT, SHARED_PROGRAM, "L2-A-Hidden"),
            (TENANT_B, FOREIGN_COHORT): cohort(FOREIGN_COHORT, FOREIGN_PROGRAM, "L2-B-Only"),
            (TENANT_A, SHARED_COHORT): cohort(SHARED_COHORT, SHARED_PROGRAM, "L2-A"),
            (TENANT_B, SHARED_COHORT): cohort(SHARED_COHORT, SHARED_PROGRAM, "L2-B"),
        }
        try:
            module = import_module(MODULE)
        except ModuleNotFoundError as error:
            if error.name != MODULE:
                raise
            self.fail("Red: the P-01/P-03/P-06/P-08 program read HTTP entry point is missing.")
        self.handler = module.create_program_read_handler(
            resolve_session=self.sessions.get, programs=self.programs, cohorts=self.cohorts,
        )

    def get(self, path, *, session="l2-session-a", language="en", conditional=False):
        headers = {"Accept-Language": language}
        if session is not None:
            headers["Cookie"] = f"__Host-qisha_session={session}"
        if conditional:
            headers["If-None-Match"] = "*"
        status, headers, body = self.handler("GET", path, headers)
        return status, {name.lower(): value for name, value in headers.items()}, body

    def assert_no_count_headers(self, headers):
        for name in headers:
            self.assertNotRegex(name, r"(?:^|[-_])(?:count|total)(?:[-_]|$)|^content-range$")

    def assert_list(self, response, code_field, expected):
        status, headers, body = response
        self.assertEqual(status, 200)
        self.assert_no_count_headers(headers)
        self.assertEqual(set(body), {"data", "page", "meta"})
        self.assertCountEqual([(row["id"], row[code_field]) for row in body["data"]], expected)
        self.assertLessEqual(set(body["page"]), {"has_more", "next_cursor"})
        self.assertIs(body["page"]["has_more"], False)
        self.assertIsNone(body["page"].get("next_cursor"))
        self.assertLessEqual(set(body["meta"]), {"privacy_level", "synthetic", "request_id", "policy_version"})
        self.assertEqual(body["meta"]["privacy_level"], "L2")
        self.assertIs(body["meta"]["synthetic"], True)

    def assert_detail(self, response, expected):
        status, _, body = response
        self.assertEqual(status, 200)
        for field, value in expected.items():
            self.assertEqual(body[field], value, field)

    def assert_generic_404(self, response):
        status, headers, body = response
        self.assertEqual(status, 404)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertIn("no-store", headers["cache-control"].lower())
        self.assertNotIn("etag", headers)
        self.assert_no_count_headers(headers)
        self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
        self.assertEqual(body["type"], "urn:qisha:problem:not_found")
        self.assertEqual(body["status"], 404)
        self.assertEqual(body["code"], "not_found")
        self.assertIsInstance(body["request_id"], str)
        self.assertTrue(body["request_id"])
        self.assertTrue(body["title"])
        encoded = dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        normalized_body = {**body, "request_id": len(body["request_id"])}
        normalized_headers = {**headers}
        if normalized_headers.get("x-request-id") == body["request_id"]:
            normalized_headers["x-request-id"] = len(body["request_id"])
        return normalized_headers, normalized_body, len(encoded)

    def test_program_list_filters_before_pagination(self):
        self.assert_list(
            self.get(f"{PROGRAMS}?limit=1"), "program_code", [(SHARED_PROGRAM, "L2-Program-A")],
        )
        self.assert_list(
            self.get(PROGRAMS, session="l2-session-b"), "program_code",
            [(SHARED_PROGRAM, "L2-Program-B"), (FOREIGN_PROGRAM, "L2-Program-B-Only")],
        )

    def test_cohort_list_filters_before_pagination(self):
        path = f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?limit=1"
        self.assert_list(self.get(path), "cohort_code", [(SHARED_COHORT, "L2-A")])
        self.assert_list(
            self.get(path, session="l2-session-b"), "cohort_code", [(SHARED_COHORT, "L2-B")],
        )

    def test_program_detail_uses_authenticated_institution_for_shared_id(self):
        path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        for token, tenant in (("l2-session-a", TENANT_A), ("l2-session-b", TENANT_B)):
            self.assert_detail(self.get(path, session=token), self.programs[tenant, SHARED_PROGRAM])
        self.assert_detail(
            self.get(f"{PROGRAMS}/{FOREIGN_PROGRAM}", session="l2-session-b"),
            self.programs[TENANT_B, FOREIGN_PROGRAM],
        )

    def test_cohort_detail_uses_authenticated_institution_for_shared_id(self):
        path = f"{COHORTS}/{SHARED_COHORT}"
        for token, tenant in (("l2-session-a", TENANT_A), ("l2-session-b", TENANT_B)):
            self.assert_detail(self.get(path, session=token), self.cohorts[tenant, SHARED_COHORT])
        self.assert_detail(
            self.get(f"{COHORTS}/{FOREIGN_COHORT}", session="l2-session-b"),
            self.cohorts[TENANT_B, FOREIGN_COHORT],
        )

    def test_foreign_ungranted_and_missing_reads_share_generic_404(self):
        cases = (
            (PROGRAMS + "/{}", FOREIGN_PROGRAM, UNGRANTED_PROGRAM),
            (COHORTS + "/{}", FOREIGN_COHORT, UNGRANTED_COHORT),
            (PROGRAMS + "/{}/cohorts", FOREIGN_PROGRAM, UNGRANTED_PROGRAM),
        )
        for pattern, foreign, ungranted in cases:
            for language in ("en", "ar"):
                for conditional in (False, True):
                    with self.subTest(route=pattern, language=language, conditional=conditional):
                        absent = self.assert_generic_404(self.get(
                            pattern.format(MISSING), language=language, conditional=conditional,
                        ))
                        for resource_id in (foreign, ungranted):
                            actual = self.assert_generic_404(self.get(
                                pattern.format(resource_id), language=language, conditional=conditional,
                            ))
                            self.assertEqual(actual, absent)

    def test_query_tenant_selector_is_rejected_without_echo(self):
        status, headers, body = self.get(f"{PROGRAMS}?tenant_id={TENANT_B}")
        self.assertEqual(status, 400)
        self.assertEqual(body["code"], "unknown_parameter")
        self.assertNotIn(TENANT_B, dumps(body))
        self.assertNotIn("etag", headers)
        self.assert_no_count_headers(headers)

    def test_no_session_or_unknown_session_cannot_read(self):
        paths = (PROGRAMS, f"{PROGRAMS}/{SHARED_PROGRAM}",
                 f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts", f"{COHORTS}/{SHARED_COHORT}")
        for path in paths:
            for token in (None, "unknown-l2-session"):
                with self.subTest(path=path, has_cookie=token is not None):
                    status, headers, body = self.get(path, session=token)
                    self.assertEqual(status, 401)
                    self.assertEqual(body["code"], "unauthenticated")
                    self.assertNotIn("etag", headers)
                    self.assert_no_count_headers(headers)
