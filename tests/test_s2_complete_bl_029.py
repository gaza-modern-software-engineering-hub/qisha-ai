"""Regression coverage for the inactive audit boundary."""
import json
import unittest

from qisha.modules.m12.audit_http import create_audit_app
from qisha.modules.m12.audit_read import AuditReadService, ReviewError


def unexpected(*args, **kwargs):
    raise AssertionError("Inactive audit boundary invoked a dependency")


class AuditReadTests(unittest.TestCase):
    def setUp(self):
        self.service = AuditReadService(None, permit=unexpected)

    def test_list_denied_for_every_role(self):
        for role in ("OrgAdmin", "MEOfficer", "TrainingManager",
                     "ExpertApprover", None):
            with self.subTest(role=role), self.assertRaises(ReviewError) as error:
                self.service.list_events({"role": role})
            self.assertEqual((error.exception.status, error.exception.code),
                             (403, "forbidden"))

    def test_get_conceals_event_existence(self):
        for event_id in ("existing", "missing", None):
            with self.assertRaises(ReviewError) as error:
                self.service.get_event(None, event_id)
            self.assertEqual(error.exception.status, 403)

    def test_chain_never_attests_unbound_stream(self):
        with self.assertRaises(ReviewError):
            self.service.chain_status({"role": "OrgAdmin"})

    def response(self, **environ):
        captured = {}
        app = create_audit_app(self.service, resolve_principal=unexpected)
        body = app(environ, lambda status, headers:
                   captured.update(status=status, headers=dict(headers)))
        return captured, json.loads(b"".join(body))

    def test_http_paths_and_methods_remain_inactive(self):
        for path in ("/api/v1/audit-events", "/api/v1/audit-events/existing",
                     "/api/v1/audit-events/missing", "/api/v1/audit/chain-status"):
            for method in ("GET", "POST", "DELETE"):
                with self.subTest(path=path, method=method):
                    response, body = self.response(PATH_INFO=path, REQUEST_METHOD=method)
                    self.assertEqual(response["status"], "403 Forbidden")
                    self.assertEqual(body["error"]["code"], "forbidden")

    def test_http_malformed_filters_cannot_reach_dependencies(self):
        for query in ("from=bad", "from=x&from=y", "unknown=x", "to=%ZZ"):
            response, _ = self.response(QUERY_STRING=query)
            self.assertEqual(response["status"], "403 Forbidden")

    def test_http_errors_are_sanitized_bilingual_and_no_store(self):
        response, body = self.response()
        self.assertEqual(response["headers"]["Cache-Control"], "no-store")
        self.assertEqual(set(body), {"error"})
        self.assertEqual(set(body["error"]["message"]), {"ar", "en"})
