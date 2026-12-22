"""Request authority isolation for the canonical PostgreSQL export profile."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from qisha.modules.m11.export_postgres import create_postgres_export_profile
from qisha.modules.m11.report import ReportError


class RequestExportBindingTests(unittest.TestCase):
    def test_concurrent_requests_keep_distinct_cookie_proofs_and_reset(self):
        barrier = Barrier(2)
        captured = {}
        def compose(**bindings):
            captured.update(bindings)
            def app(environ, start):
                barrier.wait(timeout=5)
                return [bindings['commit_export']({}, {})]
            return app
        class Commit:
            def __init__(self, **kwargs): self.proof = kwargs['session_proof']
            def __call__(self, record, event): return self.proof.encode()
        with patch('qisha.composition.create_report_profile', compose), patch('qisha.modules.m11.export_postgres.PostgresExportCommit', Commit):
            app = create_postgres_export_profile(open_application=lambda proof: None)
            def invoke(proof):
                return app({'HTTP_COOKIE': '__Host-qisha_session='+proof}, lambda *args: None)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(invoke, ('session-a', 'session-b')))
            self.assertEqual(results, [[b'session-a'], [b'session-b']])
            with self.assertRaises(ReportError): captured['commit_export']({}, {})

    def test_duplicate_cookie_never_constructs_commit_adapter(self):
        def compose(**bindings):
            def app(environ, start): return [bindings['commit_export']({}, {})]
            return app
        with patch('qisha.composition.create_report_profile', compose), patch('qisha.modules.m11.export_postgres.PostgresExportCommit') as adapter:
            app = create_postgres_export_profile(open_application=lambda proof: None)
            with self.assertRaises(ReportError):
                app({'HTTP_COOKIE':'__Host-qisha_session=a; __Host-qisha_session=b'}, lambda *args:None)
            adapter.assert_not_called()
