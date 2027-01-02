"""M04 canonical HTTP behavior when the database dependency is unavailable."""

from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError
from datetime import timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID, uuid4

from psycopg import OperationalError
from psycopg.pq import TransactionStatus

from test_f05_04_session import NOW, ORIGIN, POLICY
from test_s1_bl_004_skill_definitions_red import COHORT, DRAFT, GROUP, PROGRAM, SKILLS, TENANT

from qisha.composition import create_postgres_definitions_profile
from qisha.modules.m01.contracts import Role
from qisha.modules.m01.session import SessionPolicy


class SkillDefinitionOutageTests(TestCase):
    def make_handler(self, open_application):
        return create_postgres_definitions_profile(
            application_dsn="host=127.0.0.1 port=15432 dbname=qisha_f05_03_test user=qisha_app",
            open_application=open_application,
            session_policy=SessionPolicy(**POLICY),
            scopes={(TENANT, PROGRAM, COHORT, GROUP)},
            clock=lambda: NOW,
            replay_ttl=timedelta(minutes=5),
        )

    @staticmethod
    def request(handler, method, language):
        path = f"{SKILLS}/{uuid4()}" if method == "GET" else SKILLS
        return handler(method, path, {
            "Accept-Language": language,
            "Cookie": "__Host-qisha_session=synthetic-session-proof",
            "Content-Type": "application/json",
            "Idempotency-Key": str(uuid4()),
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            "X-CSRF-Token": "synthetic-csrf-proof",
        }, None if method == "GET" else DRAFT)

    def test_connection_and_query_outages_return_localized_503_before_side_effects(self):
        diagnostic = "Synthetic internal storage diagnostic"
        for method, language, title in (
            ("GET", "en", "Service unavailable"),
            ("POST", "ar", "الخدمة غير متاحة"),
        ):
            for phase, error in (("connection", OSError), ("query", OperationalError)):
                with self.subTest(method=method, phase=phase):
                    transaction = MagicMock()
                    sql = transaction.__enter__.return_value
                    sql.info.transaction_status = TransactionStatus.INTRANS
                    if phase == "connection":
                        open_application = Mock(side_effect=error(diagnostic))
                    else:
                        open_application = Mock(return_value=transaction)
                        sql.execute.side_effect = error(diagnostic)
                    handler = self.make_handler(open_application)
                    status, headers, problem = self.request(handler, method, language)
                    self.assertEqual(status, 503)
                    self.assertEqual(headers["Content-Type"], "application/problem+json")
                    self.assertEqual(headers["Cache-Control"], "no-store")
                    request_id = problem["request_id"]
                    self.assertEqual(str(UUID(request_id)), request_id)
                    self.assertEqual(problem, {
                        "type": "urn:qisha:problem:unavailable",
                        "title": title,
                        "status": 503,
                        "code": "unavailable",
                        "request_id": request_id,
                    })
                    self.assertNotIn(diagnostic, repr((headers, problem)))
                    open_application.assert_called_once()
                    if phase == "query":
                        sql.execute.assert_called_once()
                        self.assertIn("current_database()", sql.execute.call_args.args[0])
                        sql.cursor.assert_not_called()
                        sql.commit.assert_not_called()
                        self.assertEqual(transaction.__exit__.call_args.args[0], error)

    def test_proof_resolution_failure_is_sanitized_before_opening_the_database(self):
        open_application = Mock()
        with patch("qisha.modules.m02.postgres_authority.request_context",
                   side_effect=OSError("Synthetic proof resolution diagnostic")):
            status, _, problem = self.request(self.make_handler(open_application), "POST", "en")
        self.assertEqual(status, 503)
        self.assertEqual(problem["code"], "unavailable")
        self.assertNotIn("Synthetic proof resolution diagnostic", repr(problem))
        open_application.assert_not_called()

    def test_cancellation_and_unrelated_errors_propagate(self):
        for error in (CancelledError, AsyncCancelledError, RuntimeError):
            with self.subTest(error=error):
                open_application = Mock(side_effect=error("synthetic dependency failure"))
                with self.assertRaises(error):
                    self.request(self.make_handler(open_application), "POST", "en")
                open_application.assert_called_once()

    def test_authenticated_denial_is_not_returned_when_its_audit_transaction_fails(self):
        transaction = MagicMock()
        sql = transaction.__enter__.return_value
        sql.info.transaction_status = TransactionStatus.INTRANS
        sql.execute.return_value.fetchone.return_value = {"trusted": True}
        cursor = sql.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.return_value = (False,)
        actor = SimpleNamespace(tenant_id=TENANT, user_id=str(uuid4()), role=Role.TRAINER, auth_epoch=1)
        open_application = Mock()

        def open_transaction(_):
            if open_application.call_count == 1:
                return transaction
            transaction.__exit__.assert_called_once_with(None, None, None)
            raise OSError("Synthetic denial audit connection failure")

        open_application.side_effect = open_transaction
        with patch("qisha.modules.m02.postgres_authority.current_session", return_value=actor):
            status, headers, problem = self.request(self.make_handler(open_application), "POST", "en")
        self.assertEqual(status, 503)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(problem["code"], "unavailable")
        self.assertEqual(problem["title"], "Service unavailable")
        self.assertNotIn("Synthetic denial audit connection failure", repr((headers, problem)))
        self.assertEqual(open_application.call_count, 2)
        sql.execute.assert_called_once()
