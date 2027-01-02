"""API-RT-01/02 request contract, without a database. SYNTHETIC TEST VALUES only."""
import io
import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01.session import SessionPolicy
from test_f05_04_session import ORIGIN, POLICY

PATH = "/api/v1/retention-schedules"
ROW = {"id": str(uuid4()), "data_category": "results", "period": None,
       "status": "proposed", "version": 1}
VALID = {"data_category": "results", "period": None, "justification": {"code": "synthetic_reason"}}


class FakeSql:
    """Records the single statement a request sends and returns a canned answer."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    @contextmanager
    def cursor(self, **_):
        yield self

    def execute(self, statement, values):
        self.calls.append((statement, values))
        return self

    def fetchone(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return (self.answer,)


class RetentionRouteTests(unittest.TestCase):
    def call(self, answer, *, method="GET", body=None, raw=None, query="", path=PATH,
             language="en", cookie="synthetic-session", headers=None):
        from qisha.modules.m14.ports import create_retention_app
        sql, captured = FakeSql(answer), {}

        @contextmanager
        def opened(proof):
            self.assertEqual(proof, "synthetic-session")
            yield sql

        app = create_retention_app(open_application=opened, session_policy=SessionPolicy(**POLICY))
        raw = json.dumps(body).encode() if raw is None else raw
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "HTTP_ACCEPT_LANGUAGE": language}
        if cookie:
            environ["HTTP_COOKIE"] = "__Host-qisha_session=" + cookie
        if method == "POST":
            environ |= {"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(raw)),
                        "wsgi.input": io.BytesIO(raw), "HTTP_X_CSRF_TOKEN": "synthetic-csrf",
                        "HTTP_ORIGIN": ORIGIN, "HTTP_SEC_FETCH_SITE": "same-origin",
                        "HTTP_IDEMPOTENCY_KEY": "0b8f7a0e-9b1c-4c60-9d53-0a8de35b9a01"}
        environ |= headers or {}
        data = b"".join(app(environ, lambda status, head: captured.update(
            status=int(status[:3]), headers={k.lower(): v for k, v in head})))
        self.sql = sql
        return captured["status"], captured["headers"], json.loads(data)

    def propose(self, body=None, answer=None, **options):
        return self.call(answer or {"schedule": ROW, "replayed": False}, method="POST",
                         body=VALID if body is None else body, **options)

    def test_list_has_the_closed_contract_shape(self):
        status, headers, body = self.call({"data": [ROW]})
        self.assertEqual(status, 200, body)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(set(body), {"data", "page", "meta"})
        self.assertEqual(body["data"], [ROW])
        self.assertEqual(body["page"], {"has_more": False, "next_cursor": None})
        self.assertEqual({key: body["meta"][key] for key in ("privacy_level", "synthetic")},
                         {"privacy_level": "L2", "synthetic": True})
        self.assertEqual(body["meta"]["request_id"], headers["x-request-id"])

    def test_proposal_returns_the_closed_record(self):
        status, headers, body = self.propose()
        self.assertEqual((status, body), (201, ROW))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertEqual(headers["cache-control"], "no-store")
        status, headers, body = self.propose(answer={"schedule": ROW, "replayed": True})
        self.assertEqual((status, body, headers["idempotent-replayed"]), (201, ROW, "true"))
        self.assertEqual(self.propose({key: VALID[key] for key in ("data_category", "justification")})[0], 201)

    def test_any_period_value_is_refused_after_authorization(self):
        for period in ("P1Y", "P0D", "", "P30D", 30, 0, False, [], {}):
            with self.subTest(period=period):
                status, _, body = self.propose({**VALID, "period": period},
                                               answer={"code": "validation_failed"})
                self.assertEqual((status, body["code"]), (422, "validation_failed"))
                self.assertEqual(body["errors"], [{"pointer": "/period", "code": "not_permitted"}])
                # The database still authorizes, and it is told that nothing valid was sent.
                self.assertEqual(self.sql.calls[0][1][3:], (None, None, None))
        self.assertEqual(self.propose({**VALID, "period": "P1Y"}, answer={"code": "forbidden"})[2]["code"],
                         "forbidden")

    def test_invalid_bodies_name_only_the_contract_field(self):
        reason = VALID["justification"]
        cases = (
            ({**VALID, "data_category": "other"}, "/data_category"),
            ({**VALID, "data_category": ["results"]}, "/data_category"),
            ({"justification": reason}, "/data_category"),
            ({"data_category": "results"}, "/justification"),
            ({**VALID, "justification": "text"}, "/justification"),
            ({**VALID, "justification": {}}, "/justification/code"),
            ({**VALID, "justification": {"code": "has space"}}, "/justification/code"),
            ({**VALID, "justification": {"code": "x\n"}}, "/justification/code"),
            ({**VALID, "justification": {"code": "x" * 81}}, "/justification/code"),
            ({**VALID, "justification": {**reason, "note": "x" * 1001}}, "/justification/note"),
            ({**VALID, "justification": {**reason, "note": "a\u0000b"}}, "/justification/note"),
            ({**VALID, "justification": {**reason, "note": None}}, "/justification/note"),
        )
        for body, pointer in cases:
            with self.subTest(body=str(body)[:80]):
                status, _, problem = self.propose(body, answer={"code": "validation_failed"})
                self.assertEqual((status, problem["code"]), (422, "validation_failed"))
                self.assertEqual([error["pointer"] for error in problem["errors"]], [pointer])
        for extra in ("tenant_id", "status", "approved_by", "automatic_deletion"):
            status, _, problem = self.propose({**VALID, extra: "submitted-value"}, answer={"code": "validation_failed"})
            self.assertEqual((status, problem["code"]), (422, "field_not_permitted"))
            self.assertNotIn("submitted-value", json.dumps(problem))
            self.assertEqual(set(problem), {"type", "title", "status", "code", "request_id"})
        status, _, problem = self.propose({**VALID, "justification": {**reason, "extra": 1}},
                                          answer={"code": "validation_failed"})
        self.assertEqual((status, problem["code"]), (422, "field_not_permitted"))
        for key in ("", "not-a-uuid"):
            status, _, problem = self.propose(headers={"HTTP_IDEMPOTENCY_KEY": key},
                                              answer={"code": "validation_failed"})
            self.assertEqual((status, problem["errors"][0]["pointer"]), (422, "Idempotency-Key"))

    def test_refusals_map_to_the_contract_and_are_bilingual(self):
        for code, expected in (("unauthenticated", 401), ("csrf_rejected", 403), ("forbidden", 403),
                               ("reauth_required", 403), ("idempotency_key_reused", 409)):
            with self.subTest(code=code):
                english = self.propose(answer={"code": code})
                arabic = self.propose(answer={"code": code}, language="ar-SA")
                self.assertEqual((english[0], arabic[0]), (expected, expected))
                self.assertEqual(english[2]["code"], code)
                self.assertEqual(english[2]["type"], "urn:qisha:problem:" + code)
                self.assertNotEqual(english[2]["title"], arabic[2]["title"])
                self.assertEqual(set(english[2]), {"type", "title", "status", "code", "request_id"})
                self.assertTrue(english[1]["content-type"].startswith("application/problem+json"))

    def test_malformed_transport_never_reaches_the_database(self):
        for raw in (b"", b"{", b"[]", b"null", b'{"period":null,"period":"P1Y"}', b'{"a":NaN}', b"\xff"):
            with self.subTest(raw=raw):
                self.assertEqual(self.propose(raw=raw)[0], 400)
                self.assertEqual(self.sql.calls, [])
        self.assertEqual(self.propose(raw=b" " * 70000)[0], 413)
        self.assertEqual(self.propose(headers={"CONTENT_TYPE": "text/plain"})[0], 415)
        self.assertEqual(self.propose(query="a=1")[0], 400)
        for query in ("limit=1", "cursor=x", "tenant_id=x"):
            self.assertEqual(self.call({"data": []}, query=query)[2]["code"], "unknown_parameter")
        self.assertEqual(self.call({"data": []}, cookie="")[0], 401)
        self.assertEqual(self.sql.calls, [])

    def test_only_the_two_contracted_operations_exist(self):
        for method in ("PUT", "PATCH", "DELETE"):
            self.assertEqual(self.call({}, method=method)[0], 405)
        for path in (PATH + "/", PATH + "/" + ROW["id"], PATH + "/" + ROW["id"] + "/approve",
                     "/api/v1/deletion-jobs"):
            for method in ("GET", "POST"):
                self.assertEqual(self.call({}, method=method, path=path, body={})[0], 404)

    def test_storage_failure_is_generic(self):
        with self.assertLogs("qisha.modules.m14.schedule_http", "ERROR") as logs:
            status, _, body = self.propose(answer=RuntimeError("synthetic internal detail"))
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("synthetic internal detail", json.dumps(body) + "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
