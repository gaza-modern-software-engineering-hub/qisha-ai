"""Initial F05-07 Red tests for TP-150 and TP-172 using synthetic L2 data."""

import sqlite3
import sys
import unittest
from contextlib import closing
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


_LOGICAL_KEY = "synthetic-l2-logical-operation"
_SOURCE_MARKER = "SYNTHETIC_L2_PRIVATE_VALUE"


class AtomicAuditTests(unittest.TestCase):
    def setUp(self):
        module_name = "qisha.modules.m12.atomic"
        try:
            self.audit = import_module(module_name)
        except ModuleNotFoundError as error:
            if error.name != module_name:
                raise
            self.fail("Red: M12 atomic audit entry point is missing")

        directory = Path(self.enterContext(TemporaryDirectory(prefix="qisha-f05-07-l2-")))
        self.primary_path = directory / "primary.sqlite"
        self.denials_path = directory / "denials.sqlite"
        self.primary = self.enterContext(closing(
            sqlite3.connect(self.primary_path, isolation_level=None),
        ))
        self.primary.executescript("""
            CREATE TABLE effect (value TEXT NOT NULL);
            CREATE TABLE success_event (
                physical_attempt_id TEXT PRIMARY KEY, logical_key TEXT NOT NULL,
                outcome TEXT NOT NULL
            );
        """)
        with closing(sqlite3.connect(self.denials_path, isolation_level=None)) as denials:
            denials.execute("""
                CREATE TABLE denial_event (
                    physical_attempt_id TEXT PRIMARY KEY, logical_key TEXT NOT NULL,
                    outcome TEXT NOT NULL, reason_code TEXT NOT NULL
                )
            """)
        self.gaps = []

    def _mutate(self, connection):
        self.assertTrue(connection.in_transaction)
        connection.execute("INSERT INTO effect VALUES (?)", (_SOURCE_MARKER,))

    def _append_success(self, connection, event):
        self.assertTrue(connection.in_transaction)
        connection.execute(
            "INSERT INTO success_event VALUES (?, ?, ?)",
            (event["physical_attempt_id"], event["logical_key"], event["outcome"]),
        )

    def _append_denial(self, event):
        self.assertFalse(self.primary.in_transaction)
        self.assertNotIn(_SOURCE_MARKER, repr(event))
        with closing(sqlite3.connect(self.denials_path, isolation_level=None)) as denials:
            denials.execute(
                "INSERT INTO denial_event VALUES (?, ?, ?, ?)",
                (event["physical_attempt_id"], event["logical_key"],
                 event["outcome"], event["reason_code"]),
            )

    @staticmethod
    def _unavailable(*_):
        raise OSError(f"Synthetic sink failure: {_SOURCE_MARKER}")

    def _run(self, attempt, *, permit=True, success=None, denial=None):
        return self.audit.run_audited(
            connection=self.primary,
            tenant_id="synthetic-l2-tenant",
            actor_id="synthetic-l2-actor",
            logical_key=_LOGICAL_KEY,
            physical_attempt_id=attempt,
            authorize=lambda: permit,
            mutate=self._mutate,
            append_success=success or self._append_success,
            append_denial=denial or self._append_denial,
            report_gap=self.gaps.append,
        )

    @staticmethod
    def _read(database, sql):
        with closing(sqlite3.connect(database)) as reader:
            return reader.execute(sql).fetchall()

    def test_success_and_its_event_commit_together(self):
        result = self._run("synthetic-success-attempt")
        self.assertEqual(result["outcome"], "succeeded")
        self.assertEqual(
            self._read(self.primary_path, "SELECT * FROM effect"),
            [(_SOURCE_MARKER,)],
        )
        self.assertEqual(
            self._read(self.primary_path, "SELECT * FROM success_event"),
            [("synthetic-success-attempt", _LOGICAL_KEY, "succeeded")],
        )

    def test_success_append_failure_rolls_back_and_persists_sanitized_denial(self):
        result = self._run("synthetic-rollback-attempt", success=self._unavailable)
        self.assertEqual(result["outcome"], "denied")
        self.assertNotIn(_SOURCE_MARKER, repr(result))
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(
            self._read(self.denials_path, "SELECT * FROM denial_event"),
            [("synthetic-rollback-attempt", _LOGICAL_KEY, "denied", "audit_unavailable")],
        )

    def test_authorized_retry_does_not_rewrite_denied_physical_attempt(self):
        denied = self._run("synthetic-first-attempt", permit=False)
        self.assertEqual(denied["outcome"], "denied")
        original = self._read(self.denials_path, "SELECT * FROM denial_event")
        self.assertEqual(len(original), 1)
        retry = self._run("synthetic-retry-attempt")
        self.assertEqual(retry["outcome"], "succeeded")
        self.assertEqual(self._read(self.denials_path, "SELECT * FROM denial_event"), original)
        self.assertEqual(
            self._read(self.primary_path, "SELECT * FROM success_event"),
            [("synthetic-retry-attempt", _LOGICAL_KEY, "succeeded")],
        )

    def test_both_sinks_unavailable_fail_closed_and_report_a_gap(self):
        attempt = "synthetic-gap-attempt"
        result = self._run(attempt, success=self._unavailable, denial=self._unavailable)
        self.assertEqual(result["outcome"], "denied")
        self.assertEqual(result["code"], "audit_gap")
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(self._read(self.denials_path, "SELECT * FROM denial_event"), [])
        self.assertEqual(len(self.gaps), 1)
        self.assertEqual(self.gaps[0]["physical_attempt_id"], attempt)
        self.assertNotIn(_SOURCE_MARKER, repr((self.gaps, result)))
