"""HTTP contract coverage for the scoped M12 audit endpoints."""
import json
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

from qisha.modules.m12.audit_http import create_audit_app
from qisha.modules.m12.audit_read import ReviewError


AUDIT_PATH = "/api/v1/audit-events"
CHAIN_PATH = "/api/v1/audit/chain-status"


class AuditReadHttpTests(unittest.TestCase):
    def setUp(self):
        self.event_id = str(uuid4())
        self.proof = str(uuid4())
        self.event = {
            "event_id": self.event_id,
            "occurred_at": "2026-12-22T09:00:00Z",
            "action": "import.batch_created",
            "outcome": "allowed",
        }
        self.service = Mock()
        self.service.list_events.return_value = {
            "data": [self.event],
            "page": {"next_cursor": None, "has_more": False},
            "meta": {"privacy_level": "L2", "synthetic": True, "request_id": str(uuid4())},
        }
        self.service.get_event.return_value = self.event
        self.service.chain_status.return_value = {"verification": "not_run"}
        self.resolve = Mock(return_value=self.proof)
        self.app = create_audit_app(self.service, resolve_principal=self.resolve)

    def response(self, path=AUDIT_PATH, *, method="GET", query="", language="en"):
        captured = {}
        environ = {
            "PATH_INFO": path, "REQUEST_METHOD": method,
            "QUERY_STRING": query, "HTTP_ACCEPT_LANGUAGE": language,
        }
        body = self.app(environ, lambda status, headers:
                        captured.update(status=int(status.split()[0]), headers=dict(headers)))
        return captured["status"], {key.lower(): value for key, value in captured["headers"].items()}, json.loads(b"".join(body))

    def test_list_uses_contract_envelope_and_default_limit(self):
        status, headers, body = self.response()
        self.assertEqual(status, 200)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(body, self.service.list_events.return_value)
        args, kwargs = self.service.list_events.call_args
        self.assertEqual(args, (self.proof,))
        self.assertEqual(kwargs["limit"], 50)

    def test_all_list_filters_are_parsed_and_bound(self):
        query = ("resource_type=R10&resource_ref=" + self.event_id +
                 "&action=import.batch_created&from=2026-12-22T08%3A00%3A00%2B01%3A00"
                 "&to=2026-12-22T09%3A00%3A00Z&limit=1&cursor=opaque")
        self.assertEqual(self.response(query=query)[0], 200)
        kwargs = self.service.list_events.call_args.kwargs
        self.assertEqual(kwargs["resource_type"], "R10")
        self.assertEqual(kwargs["resource_ref"], self.event_id)
        self.assertEqual(kwargs["action"], "import.batch_created")
        self.assertEqual(kwargs["limit"], 1)
        self.assertEqual(kwargs["cursor"], "opaque")
        self.assertEqual(kwargs["from_time"], datetime(2026, 12, 22, 7, tzinfo=UTC))
        self.assertEqual(kwargs["to_time"], datetime(2026, 12, 22, 9, tzinfo=UTC))

    def test_invalid_or_ambiguous_filter_never_queries_storage(self):
        for query in (
            "limit=0", "limit=201", "limit=1&limit=2", "limit=%ZZ", "offset=1",
            "from=2026-12-22", "from=2026-12-22T08%3A00%3A00",
            "from=2026-12-22T08%3A00%3A00%2B01%3A90",
            "from=2026-12-23T08%3A00%3A00Z&to=2026-12-22T08%3A00%3A00Z",
        ):
            with self.subTest(query=query):
                status, headers, body = self.response(query=query)
                self.assertIn(status, (400, 422))
                self.assertIn(body["code"], ("unknown_parameter", "malformed_request", "validation_failed"))
                self.assertEqual(headers["cache-control"], "no-store")
        self.service.list_events.assert_not_called()

    def test_detail_has_exact_direct_projection_and_no_filters(self):
        route = f"{AUDIT_PATH}/{self.event_id}"
        self.assertEqual(self.response(route)[::2], (200, self.event))
        self.service.get_event.assert_called_once_with(self.proof, self.event_id)
        self.assertEqual(self.response(route, query="limit=1")[0], 400)
        self.assertEqual(self.response(CHAIN_PATH, query="limit=1")[0], 400)
        self.service.chain_status.assert_not_called()

    def test_chain_status_has_no_content_envelope(self):
        self.assertEqual(self.response(CHAIN_PATH)[::2], (200, {"verification": "not_run"}))
        self.service.chain_status.assert_called_once_with(self.proof)

    def test_missing_session_cannot_reach_service(self):
        self.resolve.return_value = None
        status, headers, body = self.response()
        self.assertEqual((status, body["code"]), (401, "unauthenticated"))
        self.assertEqual(headers["cache-control"], "no-store")
        self.service.list_events.assert_not_called()

    def test_writes_are_refused_and_do_not_read_chronology(self):
        for method in ("PUT", "POST", "PATCH", "DELETE"):
            with self.subTest(method=method):
                status, headers, body = self.response(method=method)
                self.assertEqual((status, body["code"]), (405, "method_not_allowed"))
                self.assertEqual(headers["cache-control"], "no-store")
        self.service.list_events.assert_not_called()

    def test_errors_are_localized_sanitized_and_not_cached(self):
        self.service.get_event.side_effect = ReviewError(404, "not_found")
        route = f"{AUDIT_PATH}/{self.event_id}"
        replies = [self.response(route, language=language) for language in ("en", "ar")]
        for status, headers, body in replies:
            self.assertEqual(status, 404)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertIn("application/problem+json", headers["content-type"])
            self.assertNotIn("etag", headers)
            self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
            self.assertNotIn(self.event_id, json.dumps(body))
        self.assertNotEqual(replies[0][2]["title"], replies[1][2]["title"])

    def test_detail_rate_limit_uses_route_template_and_audits_denial(self):
        limiter = Mock(return_value=15)
        self.app = create_audit_app(self.service, resolve_principal=self.resolve, retry_after=limiter)
        status, headers, body = self.response(f"{AUDIT_PATH}/{self.event_id}")
        self.assertEqual((status, body["code"]), (429, "rate_limited"))
        self.assertEqual(headers["retry-after"], "15")
        self.assertEqual(headers["cache-control"], "no-store")
        request, route, session = limiter.call_args.args
        self.assertEqual(request["PATH_INFO"], f"{AUDIT_PATH}/{self.event_id}")
        self.assertEqual(route, ("GET", f"{AUDIT_PATH}/{{id}}"))
        self.assertIsNone(session)
        self.service.get_event.assert_not_called()
        self.service.deny.assert_called_once_with(self.proof, "rate_limited")
        limiter.reset_mock()
        self.assertEqual(self.response(CHAIN_PATH)[0], 200)
        limiter.assert_not_called()
