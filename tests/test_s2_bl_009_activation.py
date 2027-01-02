"""The corrective-action storage foundation has no production transport."""

import json
from types import SimpleNamespace
import unittest

from qisha.composition import create_app


class CorrectiveActionActivationTests(unittest.TestCase):
    def test_corrective_action_routes_remain_unmounted(self):
        sessions = SimpleNamespace(policy=SimpleNamespace(allowed_origins=frozenset()))
        app = create_app(sessions=sessions)
        routes = (
            ("POST", "/api/v1/reviews/review-id/corrective-actions"),
            ("GET", "/api/v1/corrective-actions"),
            ("GET", "/api/v1/corrective-actions/action-id"),
            ("PATCH", "/api/v1/corrective-actions/action-id"),
            ("POST", "/api/v1/corrective-actions/action-id/archive"),
        )
        for method, path in routes:
            with self.subTest(method=method, path=path):
                response = []
                body = b"".join(app(
                    {"REQUEST_METHOD": method, "PATH_INFO": path},
                    lambda status, headers: response.append((status, dict(headers))),
                ))
                status, headers = response[0]
                self.assertEqual(status, "404 Not Found")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(json.loads(body)["code"], "not_found")
