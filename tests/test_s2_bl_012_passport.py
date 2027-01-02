"""API-PP-01 request contract, without a database. SYNTHETIC TEST VALUES only."""
import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01.session import SessionPolicy
from test_f05_04_session import POLICY

PATH = "/api/v1/me/passport"
DIMENSIONS = ("attendance", "completion", "learning_improvement", "threshold_attainment",
              "evidence_sufficiency", "reviewed_practical_competency", "institutional_certification")
RECORD = {
    "trainee_pseudo_id": "L2-PSEUDO-one",
    "program": {"id": str(uuid4()), "title_ar": "برنامج", "title_en": "Program"},
    "skills": [{"skill_version_id": str(uuid4()), "skill_label": {"ar": "مهارة", "en": "Skill"},
                "dimensions": [{"dimension": name, "status": "unassessed", "needs_re_review": False}
                               for name in DIMENSIONS]}],
}


class FakeSql:
    """Records the single statement a request sends and returns a canned answer."""

    def __init__(self, answer, synthetic=True):
        self.answer, self.synthetic, self.calls = answer, synthetic, []

    @contextmanager
    def cursor(self, **_):
        yield self

    def execute(self, statement, values):
        self.calls.append((statement, values))
        return self

    def fetchone(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return (self.answer, self.synthetic)


class PassportRouteTests(unittest.TestCase):
    def call(self, answer=RECORD, *, method="GET", query="", path=PATH, language="en",
             cookie="synthetic-session", synthetic=True):
        from qisha.modules.m10.ports import create_passport_app
        self.sql, self.committed, captured = FakeSql(answer, synthetic), [], {}

        @contextmanager
        def opened(proof):
            self.assertEqual(proof, "synthetic-session")
            yield self.sql
            self.committed.append(True)

        app = create_passport_app(open_application=opened, session_policy=SessionPolicy(**POLICY))
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "HTTP_ACCEPT_LANGUAGE": language}
        if cookie:
            environ["HTTP_COOKIE"] = "__Host-qisha_session=" + cookie
        data = b"".join(app(environ, lambda status, headers: captured.update(
            status=int(status[:3]), headers={k.lower(): v for k, v in headers})))
        return captured["status"], captured["headers"], json.loads(data)

    def test_own_record_is_private_and_states_that_it_is_not_a_certificate(self):
        status, headers, body = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"trainee_pseudo_id", "program", "not_a_certificate_notice",
                                     "skills", "projection", "download_available", "meta"})
        self.assertEqual({key: body[key] for key in RECORD}, RECORD)
        self.assertEqual((body["projection"], body["download_available"]), ("P-OWN", False))
        self.assertEqual(body["not_a_certificate_notice"], {
            "ar": "هذا السجل ليس شهادة؛ الشهادات تصدرها المؤسسة.",
            "en": "This record is not a certificate; certificates are issued by your institution."})
        self.assertEqual((body["meta"]["privacy_level"], body["meta"]["synthetic"]), ("L2", True))
        self.assertEqual(body["meta"]["request_id"], headers["x-request-id"])
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertNotIn("content-disposition", headers)
        self.assertEqual(self.call(language="ar-SA")[1]["content-language"], "ar")
        # The label is the database's: false is shown only when it says so.
        self.assertIs(self.call(synthetic=False)[2]["meta"]["synthetic"], False)

    def test_the_principal_is_the_only_input(self):
        self.call()
        (statement, values), = self.sql.calls
        self.assertEqual((statement, values),
                         ("SELECT app.m10_own_passport(%s), app.m10_synthetic_label()",
                          ("synthetic-session",)))
        for query in ("program_id=x", "trainee_in_program_id=x", "format=pdf"):
            with self.subTest(query=query):
                status, _, body = self.call(query=query)
                self.assertEqual((status, body["code"]), (400, "unknown_parameter"))
                self.assertEqual(self.sql.calls, [])

    def test_refusals_commit_first_and_are_bilingual(self):
        for code, expected in (("unauthenticated", 401), ("forbidden", 403)):
            with self.subTest(code=code):
                status, headers, english = self.call({"code": code})
                self.assertEqual(self.committed, [True])
                arabic = self.call({"code": code}, language="ar")[2]
                self.assertEqual((status, english["code"]), (expected, code))
                self.assertNotEqual(english["title"], arabic["title"])
                self.assertEqual(set(english), {"type", "title", "status", "code", "request_id"})
                self.assertTrue(headers["content-type"].startswith("application/problem+json"))
        self.assertEqual(self.call(cookie="")[0], 401)
        self.assertEqual(self.sql.calls, [])

    def test_no_download_share_or_staff_route_exists(self):
        for path in (PATH + "/", PATH + ".pdf", PATH + "/download", PATH + "/share",
                     "/api/v1/passports/" + str(uuid4())):
            self.assertEqual(self.call(path=path)[0], 404)
            self.assertEqual(self.sql.calls, [])
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            status, headers, _ = self.call(method=method)
            self.assertEqual((status, headers["allow"]), (405, "GET"))

    def test_an_incomplete_record_or_storage_failure_is_never_shown(self):
        incomplete = {**RECORD, "skills": [{**RECORD["skills"][0],
                                            "dimensions": RECORD["skills"][0]["dimensions"][:6]}]}
        for answer in (incomplete, RuntimeError("synthetic internal detail")):
            with self.subTest(answer=type(answer).__name__):
                with self.assertLogs("qisha.modules.m10.passport_http", "ERROR") as logs:
                    status, _, body = self.call(answer)
                self.assertEqual((status, body["code"]), (503, "unavailable"))
                self.assertNotIn("synthetic internal detail", json.dumps(body) + "".join(logs.output))

    def test_create_app_mounts_only_the_exact_optional_route(self):
        from types import SimpleNamespace
        from qisha.composition import create_app
        policy = SessionPolicy(**POLICY)

        def call(path, **apps):
            captured = {}
            create_app(sessions=SimpleNamespace(policy=policy), **apps)(
                {"REQUEST_METHOD": "GET", "PATH_INFO": path},
                lambda status, headers: captured.update(status=int(status[:3])))
            return captured["status"]

        def mounted(environ, start_response):
            start_response("200 OK", [])
            return [b""]
        self.assertEqual(call(PATH, passport_app=mounted), 200)
        self.assertEqual(call(PATH), 404)
        for path in (PATH + "/download", "/api/v1/passports/" + str(uuid4()), "/api/v1/users"):
            self.assertEqual(call(path, passport_app=mounted), 404)


if __name__ == "__main__":
    unittest.main()
