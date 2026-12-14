"""Red HTTP contracts for W04-03 P-01/P-03/P-06/P-08 (AC-208–210).

This newly authored L2 synthetic fixture reuses F05-03's collision pattern and
identifiers. Extra rows distinguish a missing resource, a foreign resource and
an existing local resource outside the reader's grants. The session callback
stands in for the trusted session/scope resolver at the handler boundary.
"""

from dataclasses import dataclass, replace
from importlib import import_module
from json import dumps
from pathlib import Path
import sys
from types import SimpleNamespace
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

    def get(self, path, *, session="l2-session-a", language="en", conditional=False, etag=None):
        headers = {"Accept-Language": language}
        if session is not None:
            headers["Cookie"] = f"__Host-qisha_session={session}"
        if conditional:
            headers["If-None-Match"] = "*"
        if etag is not None:
            headers["If-None-Match"] = etag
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
                        self.assertEqual(absent[1]["title"], "Not found" if language == "en" else "غير موجود")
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

    def assert_problem(self, response, expected_status, code):
        status, headers, body = response
        headers = {name.lower(): value for name, value in headers.items()}
        self.assertEqual(status, expected_status)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["content-type"], "application/problem+json")
        self.assertNotIn("etag", headers)
        self.assert_no_count_headers(headers)
        self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
        self.assertEqual((body["status"], body["code"]), (expected_status, code))
        self.assertEqual(body["type"], f"urn:qisha:problem:{code}")
        return body

    def set_a_scope(self, **changes):
        self.sessions["l2-session-a"] = replace(self.sessions["l2-session-a"], **changes)

    def add_program(self, suffix, status="active"):
        resource_id = fixture_id(suffix)
        self.programs[TENANT_A, resource_id] = dict(program(resource_id, "L2-Extra"), status=status)
        self.set_a_scope(program_ids=self.sessions["l2-session-a"].program_ids | {resource_id})
        return resource_id

    def add_cohort(self, suffix, parent=SHARED_PROGRAM):
        resource_id = fixture_id(suffix)
        self.cohorts[TENANT_A, resource_id] = cohort(resource_id, parent, "L2-Extra")
        self.set_a_scope(cohort_ids=self.sessions["l2-session-a"].cohort_ids | {resource_id})
        return resource_id

    def assert_pages(self, path, expected):
        cursor = None
        collected = []
        for index in range(len(expected)):
            target = f"{path}&cursor={cursor}" if cursor else path
            status, headers, body = self.get(target)
            self.assertEqual(status, 200)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertNotIn("etag", headers)
            self.assert_no_count_headers(headers)
            collected.extend(row["id"] for row in body["data"])
            page = body["page"]
            self.assertIs(page["has_more"], index < len(expected) - 1)
            cursor = page["next_cursor"]
            if index < len(expected) - 1:
                self.assertTrue(cursor)
            else:
                self.assertIsNone(cursor)
        self.assertEqual(collected, expected)

    def test_resolver_failure_is_sanitized_and_does_not_read_tables(self):
        calls = []

        class UnreadableTable(dict):
            def get(self, key):
                raise AssertionError("No resource lookup without valid scope")

        def unavailable(token):
            calls.append(token)
            raise RuntimeError("private resolver diagnostic")

        module = import_module(MODULE)
        self.handler = module.create_program_read_handler(
            resolve_session=unavailable, programs=UnreadableTable(), cohorts=UnreadableTable(),
        )
        for language, title in (("en", "Service unavailable"), ("ar", "الخدمة غير متاحة")):
            for path in (PROGRAMS, f"{PROGRAMS}/{SHARED_PROGRAM}",
                         f"{COHORTS}/{SHARED_COHORT}", f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts"):
                with self.subTest(path=path, language=language):
                    body = self.assert_problem(self.get(path, language=language, conditional=True),
                                               503, "unavailable")
                    self.assertEqual(body["title"], title)
                    self.assertNotIn("private resolver diagnostic", dumps(body))
        self.assert_problem(self.get(PROGRAMS, session=None), 401, "unauthenticated")
        self.assertEqual(calls, ["l2-session-a"] * 8)

    def test_malformed_session_and_scope_evidence_fail_closed(self):
        valid = self.sessions["l2-session-a"]
        for session in (
            {}, object(), SimpleNamespace(tenant_id=TENANT_A, program_ids={SHARED_PROGRAM}),
            replace(valid, tenant_id=None), replace(valid, tenant_id="invalid-tenant"),
            replace(valid, program_ids=None), replace(valid, cohort_ids=None),
            replace(valid, program_ids=SHARED_PROGRAM), replace(valid, cohort_ids={False}),
            replace(valid, program_ids={SHARED_PROGRAM: True}),
            replace(valid, program_ids=[SHARED_PROGRAM, "invalid-scope"]),
            replace(valid, cohort_ids=[SHARED_COHORT, []]),
        ):
            with self.subTest(session=session):
                self.sessions["l2-session-a"] = session
                self.assert_problem(self.get(PROGRAMS), 503, "unavailable")
                self.assert_problem(self.get(f"{COHORTS}/{SHARED_COHORT}", conditional=True),
                                    503, "unavailable")
        self.sessions["l2-session-a"] = replace(valid, program_ids=[], cohort_ids=[])
        self.assert_list(self.get(PROGRAMS), "program_code", [])
        self.assert_generic_404(self.get(f"{COHORTS}/{SHARED_COHORT}"))

    def test_ordered_program_pages_filter_scope_and_status_before_limiting(self):
        later = self.add_program(0x32)
        earlier = self.add_program(0x02)
        archived = self.add_program(0x31, "archived")
        self.programs[TENANT_A, SHARED_PROGRAM]["status"] = "active"
        self.set_a_scope(program_ids=[later, earlier, earlier, archived, SHARED_PROGRAM])
        self.assert_pages(f"{PROGRAMS}?status=active&limit=1", [earlier, SHARED_PROGRAM, later])
        self.assert_pages(f"{PROGRAMS}?limit=1", [earlier, SHARED_PROGRAM, archived, later])
        self.assert_list(self.get(f"{PROGRAMS}?status=archived"), "program_code", [(archived, "L2-Extra")])

    def test_ordered_cohort_pages_filter_program_and_tenant_before_limiting(self):
        later = self.add_cohort(0x42)
        earlier = self.add_cohort(0x05)
        different_parent = self.add_program(0x41)
        self.add_cohort(0x09, different_parent)
        self.set_a_scope(cohort_ids=self.sessions["l2-session-a"].cohort_ids | {FOREIGN_COHORT})
        self.assert_pages(f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?limit=1",
                          [earlier, SHARED_COHORT, later])

    def test_cursor_rejects_tampering_and_other_sessions_tenants_routes_or_filters(self):
        self.add_program(0x30)
        self.programs[TENANT_A, SHARED_PROGRAM]["status"] = "active"
        self.sessions["l2-peer"] = self.sessions["l2-session-a"]
        path = f"{PROGRAMS}?status=active&limit=1"
        cursor = self.get(path)[2]["page"]["next_cursor"]
        valid = f"{path}&cursor={cursor}"
        changed = cursor[:-1] + ("1" if cursor[-1] == "0" else "0")
        for target, session in (
            (f"{path}&cursor={changed}", "l2-session-a"),
            (f"{path}&cursor=invalid", "l2-session-a"),
            (f"{path}&cursor=", "l2-session-a"),
            (f"{path}&cursor={'a' * 513}", "l2-session-a"),
            (f"{PROGRAMS}?status=archived&cursor={cursor}", "l2-session-a"),
            (f"{PROGRAMS}?cursor={cursor}", "l2-session-a"),
            (f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?cursor={cursor}", "l2-session-a"),
            (valid, "l2-peer"),
        ):
            with self.subTest(target=target, session=session):
                self.assert_problem(self.get(target, session=session), 400, "malformed_request")
        self.sessions["l2-session-a"] = self.sessions["l2-session-b"]
        self.assert_problem(self.get(valid), 400, "malformed_request")

    def test_cohort_cursor_is_bound_to_parent(self):
        self.add_cohort(0x30)
        other = self.add_program(0x31)
        path = f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?limit=1"
        cursor = self.get(path)[2]["page"]["next_cursor"]
        self.assertTrue(cursor)
        self.assert_problem(self.get(f"{PROGRAMS}/{other}/cohorts?cursor={cursor}"),
                            400, "malformed_request")

    def test_query_validation_and_page_limits(self):
        for query in ("limit=0", "limit=201", "limit=-1", "limit=%2B1", "limit=1.0",
                      "limit=", "limit=١", "limit=1&l%69mit=2", "status=active&status=active",
                      "status=draft", "status=ACTIVE", "status=", "status=%GG", "status=%FF",
                      "status=active&", "status", "&".join(["limit=1"] * 33)):
            with self.subTest(query=query):
                self.assert_problem(self.get(f"{PROGRAMS}?{query}"), 400, "malformed_request")
        for path in (f"{PROGRAMS}?offset=0", f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?status=active",
                     f"{PROGRAMS}/{SHARED_PROGRAM}?limit=1", f"{COHORTS}/{SHARED_COHORT}?cursor=x"):
            with self.subTest(path=path):
                self.assert_problem(self.get(path), 400, "unknown_parameter")
        for suffix in range(0x100, 0x100 + 200):
            self.add_program(suffix)
        for query, size in (("", 50), ("?limit=200", 200), ("?limit=%31", 1)):
            status, _, body = self.get(PROGRAMS + query)
            self.assertEqual(status, 200)
            self.assertEqual(len(body["data"]), size)
            self.assertIs(body["page"]["has_more"], True)
            self.assertTrue(body["page"]["next_cursor"])

    def test_http_methods_headers_cookies_and_uuid_syntax(self):
        cookie = "__Host-qisha_session=l2-session-a"
        status, headers, _ = self.handler("POST", PROGRAMS, {"Cookie": cookie})
        self.assertEqual((status, headers["Allow"]), (405, "GET"))
        for headers, body in (
            ({"Cookie": cookie, "cookie": cookie}, None),
            ({"Cookie": cookie, "bad name": "x"}, None),
            ({"Cookie": cookie + "\r\n"}, None),
            ({"Cookie": cookie}, {"tenant_id": TENANT_B}),
        ):
            self.assert_problem(self.handler("GET", PROGRAMS, headers, body), 400, "malformed_request")
        for value in (f"{cookie}; {cookie}", f'{cookie.split("=")[0]}="l2-session-a"',
                      "__Host-qisha_session =l2-session-a", "__Host-qisha_session=l2!bad"):
            self.assert_problem(self.handler("GET", PROGRAMS, {"Cookie": value}), 401, "unauthenticated")
        self.assert_problem(self.get(f"{PROGRAMS}?limit=bad", session=None), 401, "unauthenticated")
        status, _, body = self.handler("GET", f"{PROGRAMS}/{SHARED_PROGRAM.upper()}",
                                       {"cOoKiE": f"other=value; {cookie}", "X-Tenant-Id": TENANT_B})
        self.assertEqual((status, body["program_code"]), (200, "L2-Program-A"))
        for value in (SHARED_PROGRAM.replace("-", ""), "{" + SHARED_PROGRAM + "}", "invalid"):
            self.assert_generic_404(self.get(f"{PROGRAMS}/{value}"))

    def test_same_cookie_rechecks_detail_scope_even_with_matching_etag(self):
        program_path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        cohort_path = f"{COHORTS}/{SHARED_COHORT}"
        _, cohort_headers, _ = self.get(cohort_path)
        self.set_a_scope(cohort_ids=[])
        self.assert_generic_404(self.get(cohort_path))
        self.assert_generic_404(self.get(cohort_path, etag=cohort_headers["etag"]))
        self.set_a_scope(cohort_ids=[SHARED_COHORT])
        _, program_headers, _ = self.get(program_path)
        self.set_a_scope(program_ids=[])
        self.assert_generic_404(self.get(program_path))
        self.assert_generic_404(self.get(program_path, etag=program_headers["etag"]))
        self.assert_generic_404(self.get(cohort_path, etag=cohort_headers["etag"]))

    def test_continuations_use_current_scope_and_recheck_parent(self):
        for base, add, field, first_id in (
            (PROGRAMS, self.add_program, "program_ids", SHARED_PROGRAM),
            (f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts", self.add_cohort, "cohort_ids", SHARED_COHORT),
        ):
            with self.subTest(path=base):
                revoked = add(0x70)
                allowed = add(0x71)
                initial = self.get(f"{base}?limit=1")[2]
                self.assertEqual([row["id"] for row in initial["data"]], [first_id])
                path = f"{base}?limit=1&cursor={initial['page']['next_cursor']}"
                self.set_a_scope(**{field: [allowed] if field == "cohort_ids" else [SHARED_PROGRAM, allowed]})
                for conditional in (False, True):
                    status, _, body = self.get(path, conditional=conditional)
                    self.assertEqual(status, 200)
                    self.assertEqual([row["id"] for row in body["data"]], [allowed])
                    self.assertEqual(body["page"], {"has_more": False, "next_cursor": None})
                    self.assertNotIn(revoked, dumps(body))
                if field == "cohort_ids":
                    self.set_a_scope(program_ids=[])
                    self.assert_generic_404(self.get(path, conditional=True))

    def test_projection_on_all_routes_uses_closed_public_fields(self):
        prohibited = {"tenant_id": TENANT_A, "private_notes": {"data": "prohibited marker"},
                      "contact_email": "prohibited marker", "meta": {"internal": "prohibited marker"}}
        program_row = self.programs[TENANT_A, SHARED_PROGRAM]
        program_row.update(prohibited, purpose="L2 purpose", type="L2 type", status="active")
        cohort_row = self.cohorts[TENANT_A, SHARED_COHORT]
        cohort_row.update(prohibited, declared_versions=(fixture_id(0x60), fixture_id(0x61)))
        for list_path, detail_path, row in (
            (PROGRAMS, f"{PROGRAMS}/{SHARED_PROGRAM}", program_row),
            (f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts", f"{COHORTS}/{SHARED_COHORT}", cohort_row),
        ):
            with self.subTest(detail=detail_path):
                expected = {key: value for key, value in row.items() if key not in prohibited}
                if "declared_versions" in expected:
                    expected["declared_versions"] = list(expected["declared_versions"])
                listed = self.get(list_path)[2]
                detail = self.get(detail_path)[2]
                self.assertEqual(listed["data"], [expected])
                self.assertEqual({key: value for key, value in detail.items() if key != "meta"}, expected)
                self.assertEqual(set(detail["meta"]), {"privacy_level", "synthetic", "request_id"})
                self.assertNotIn("prohibited marker", dumps([detail, listed]))

    def test_malformed_public_evidence_is_excluded_before_pagination(self):
        for field, value in (
            ("declared_versions", [{"private": "prohibited marker"}]),
            ("declared_versions", {fixture_id(0x60): "prohibited marker"}),
            ("declared_versions", fixture_id(0x60)), ("declared_versions", None),
            ("period_start", "2030-02-30"), ("period_end", "20300202"),
            ("version", True), ("cohort_code", {"private": "prohibited marker"}),
        ):
            with self.subTest(field=field, value=value):
                self.cohorts[TENANT_A, SHARED_COHORT] = dict(
                    cohort(SHARED_COHORT, SHARED_PROGRAM, "L2-A"), **{field: value},
                )
                self.assert_generic_404(self.get(f"{COHORTS}/{SHARED_COHORT}"))
                self.assert_list(self.get(f"{PROGRAMS}/{SHARED_PROGRAM}/cohorts?limit=1"), "cohort_code", [])
        for edits in ({"version": True}, {"status": "draft"}, {"title_ar": []}, {"purpose": {}},
                      {"title_en": None}):
            with self.subTest(edits=edits):
                self.programs[TENANT_A, SHARED_PROGRAM] = dict(program(SHARED_PROGRAM, "L2-A"), **edits)
                self.assert_generic_404(self.get(f"{PROGRAMS}/{SHARED_PROGRAM}"))
                self.assert_list(self.get(f"{PROGRAMS}?limit=1"), "program_code", [])

    def test_miskeyed_and_incomplete_resource_evidence_fails_closed(self):
        program_path = f"{PROGRAMS}/{SHARED_PROGRAM}"
        cohort_list = program_path + "/cohorts"
        cohort_path = f"{COHORTS}/{SHARED_COHORT}"
        for broken in (program(FOREIGN_PROGRAM, "L2-B"), {"id": SHARED_PROGRAM},
                       dict(program(SHARED_PROGRAM, "L2-B"), tenant_id=TENANT_B), None):
            with self.subTest(broken=broken):
                self.programs[TENANT_A, SHARED_PROGRAM] = broken
                self.assert_generic_404(self.get(program_path))
                self.assert_generic_404(self.get(cohort_list))
                self.assert_generic_404(self.get(cohort_path))
                self.assert_list(self.get(PROGRAMS), "program_code", [])
        self.programs[TENANT_A, SHARED_PROGRAM] = program(SHARED_PROGRAM, "L2-A")
        self.set_a_scope(program_ids=[SHARED_PROGRAM, FOREIGN_PROGRAM, MISSING])
        for broken in (
            cohort(FOREIGN_COHORT, SHARED_PROGRAM, "L2-B"), {"id": SHARED_COHORT},
            dict(cohort(SHARED_COHORT, SHARED_PROGRAM, "L2-B"), tenant_id=TENANT_B),
            cohort(SHARED_COHORT, FOREIGN_PROGRAM, "L2-A"),
            cohort(SHARED_COHORT, MISSING, "L2-A"), cohort(SHARED_COHORT, "bad-id", "L2-A"),
        ):
            with self.subTest(broken=broken):
                self.cohorts[TENANT_A, SHARED_COHORT] = broken
                self.assert_generic_404(self.get(cohort_path))
                self.assert_list(self.get(cohort_list), "cohort_code", [])

    def test_detail_etags_bind_tenant_and_public_version_without_request_id(self):
        for path, table, resource_id, content_field in (
            (f"{PROGRAMS}/{SHARED_PROGRAM}", self.programs, SHARED_PROGRAM, "title_en"),
            (f"{COHORTS}/{SHARED_COHORT}", self.cohorts, SHARED_COHORT, "cohort_code"),
        ):
            with self.subTest(path=path):
                table[TENANT_B, resource_id] = table[TENANT_A, resource_id].copy()
                _, original, first = self.get(path)
                self.assertRegex(original["etag"], r'^"[0-9a-f]{64}"$')
                self.assertEqual(original["cache-control"], "no-store")
                self.assertNotEqual(self.get(path, session="l2-session-b")[1]["etag"], original["etag"])
                for conditional in (original["etag"], "*", '"unrelated"'):
                    status, headers, body = self.get(path, etag=conditional)
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["etag"], original["etag"])
                    self.assertNotEqual(body["meta"]["request_id"], first["meta"]["request_id"])
                row = table[TENANT_A, resource_id]
                row["private_notes"] = "L2 restricted"
                self.assertEqual(self.get(path)[1]["etag"], original["etag"])
                row[content_field] = "Updated L2 content"
                updated = self.get(path)[1]["etag"]
                self.assertNotEqual(updated, original["etag"])
                row["version"] += 1
                self.assertNotEqual(self.get(path)[1]["etag"], updated)
