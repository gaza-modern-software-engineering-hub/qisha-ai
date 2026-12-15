"""F05-07 transaction and failure-path tests using synthetic L2 data."""

import asyncio
import sqlite3
import sys
import unittest
from concurrent.futures import CancelledError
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

    def _run(self, attempt, *, permit=True, authorize=None, mutate=None,
             success=None, denial=None, report_gap=None):
        return self.audit.run_audited(
            connection=self.primary,
            tenant_id="synthetic-l2-tenant",
            actor_id="synthetic-l2-actor",
            logical_key=_LOGICAL_KEY,
            physical_attempt_id=attempt,
            authorize=authorize or (lambda: permit),
            mutate=mutate or self._mutate,
            append_success=success or self._append_success,
            append_denial=denial or self._append_denial,
            report_gap=report_gap or self.gaps.append,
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

    def test_callback_transaction_control_is_blocked_before_completion(self):
        controls = {
            "sql_commit": lambda conn: conn.execute("/* synthetic */ END TRANSACTION"),
            "sql_rollback": lambda conn: conn.execute("ROLLBACK"),
            "savepoint": lambda conn: conn.execute("SAVEPOINT synthetic"),
            "driver_commit": lambda conn: conn.commit(),
            "driver_rollback": lambda conn: conn.rollback(),
            "script": lambda conn: conn.executescript("SELECT 1"),
        }
        # Exercise a legacy-mode connection where executescript would
        # implicitly commit the old raw connection before executing SELECT.
        self.primary.isolation_level = ""
        for name, control in controls.items():
            for stage in ("mutate", "success"):
                with self.subTest(control=name, stage=stage):
                    def mutate(conn):
                        self._mutate(conn)
                        control(conn)

                    def success(conn, event):
                        self._append_success(conn, event)
                        control(conn)

                    callback = mutate if stage == "mutate" else success
                    result = self._run(f"synthetic-{stage}-{name}", **{stage: callback})
                    self.assertEqual(result["outcome"], "denied")
                    self.assertFalse(self.primary.in_transaction)
                    self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
                    self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(self._read(self.denials_path, "SELECT count(*) FROM denial_event"), [(12,)])

    def test_implicit_rollback_prevents_followup_writes_on_the_scoped_adapter(self):
        self.primary.execute("CREATE UNIQUE INDEX effect_value ON effect (value)")

        def mutate(conn):
            self._mutate(conn)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT OR ROLLBACK INTO effect VALUES (?)", (_SOURCE_MARKER,))
            self.assertFalse(conn.in_transaction)
            with self.assertRaisesRegex(sqlite3.OperationalError, "audit_transaction_inactive"):
                self._mutate(conn)

        result = self._run("synthetic-implicit-rollback", mutate=mutate)
        self.assertEqual(result["reason_code"], "operation_unavailable")
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(self._read(self.denials_path, "SELECT count(*) FROM denial_event"), [(1,)])

    def test_batch_parameters_cannot_roll_back_the_outer_statement(self):
        self.primary.execute("CREATE UNIQUE INDEX effect_value ON effect (value)")
        errors = []

        def mutate(conn):
            def parameters():
                yield (_SOURCE_MARKER,)
                try:
                    conn.execute("INSERT OR ROLLBACK INTO effect VALUES (?)", (_SOURCE_MARKER,))
                except sqlite3.Error as error:
                    errors.append(str(error))
                yield ("synthetic-followup",)

            conn.executemany("INSERT INTO effect VALUES (?)", parameters())
            self._unavailable()

        result = self._run("synthetic-batch-rollback", mutate=mutate)
        self.assertEqual(result["reason_code"], "operation_unavailable")
        self.assertEqual(errors, ["audit_sql_reentrant"])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(self._read(self.denials_path, "SELECT count(*) FROM denial_event"), [(1,)])

    def test_authorization_and_partial_mutation_exceptions_are_sanitized(self):
        def mutate(conn):
            self._mutate(conn)
            self._unavailable()

        for stage, callback, reason in (
            ("authorize", self._unavailable, "authorization_unavailable"),
            ("mutate", mutate, "operation_unavailable"),
        ):
            with self.subTest(stage=stage):
                attempt = f"synthetic-{stage}-failure"
                result = self._run(attempt, **{stage: callback})
                self.assertEqual(result["reason_code"], reason)
                self.assertNotIn(_SOURCE_MARKER, repr(result))
                self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
                self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
                self.assertIn(
                    (attempt, _LOGICAL_KEY, "denied", reason),
                    self._read(self.denials_path, "SELECT * FROM denial_event"),
                )

    def test_gap_reporter_failure_still_returns_sanitized_gap(self):
        reports = []

        def report_gap(event):
            reports.append(event.copy())
            self._unavailable()

        result = self._run("synthetic-unreported-gap", success=self._unavailable,
                           denial=self._unavailable, report_gap=report_gap)
        self.assertEqual(result["code"], "audit_gap")
        self.assertEqual(reports, [result])
        self.assertNotIn(_SOURCE_MARKER, repr(reports))
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(self._read(self.denials_path, "SELECT * FROM denial_event"), [])

    def test_cancellation_and_process_control_propagate_after_rollback(self):
        for interruption in (asyncio.CancelledError, CancelledError, KeyboardInterrupt, SystemExit):
            with self.subTest(interruption=interruption.__name__):
                def success(conn, event):
                    self._append_success(conn, event)
                    raise interruption

                with self.assertRaises(interruption):
                    self._run("synthetic-interrupted", success=success)
                self.assertFalse(self.primary.in_transaction)
                self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
                self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
                self.assertEqual(self._read(self.denials_path, "SELECT * FROM denial_event"), [])
                self.assertEqual(self.gaps, [])

    def test_cancellation_from_uncertain_commit_gap_reporter_propagates_once(self):
        class LostAcknowledgment(sqlite3.Connection):
            def execute(self, sql, *args):
                result = super().execute(sql, *args)
                if sql == "COMMIT":
                    raise sqlite3.OperationalError("Synthetic commit acknowledgment loss")
                return result

        self.primary = self.enterContext(closing(sqlite3.connect(
            self.primary_path, isolation_level=None, factory=LostAcknowledgment,
        )))
        reports = []

        def report_gap(result):
            reports.append(result["code"])
            if len(reports) == 1:
                raise CancelledError

        with self.assertRaises(CancelledError):
            self._run("synthetic-uncertain-commit", report_gap=report_gap)
        self.assertEqual(reports, ["audit_gap"])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [(_SOURCE_MARKER,)])
        self.assertEqual(self._read(self.primary_path, "SELECT outcome FROM success_event"), [("succeeded",)])
        self.assertEqual(self._read(self.denials_path, "SELECT * FROM denial_event"), [])

    def test_cancellation_during_rollback_acknowledgment_propagates(self):
        class InterruptedRollback(sqlite3.Connection):
            def execute(self, sql, *args):
                result = super().execute(sql, *args)
                if sql == "ROLLBACK":
                    raise CancelledError
                return result

        self.primary = self.enterContext(closing(sqlite3.connect(
            self.primary_path, isolation_level=None, factory=InterruptedRollback,
        )))
        with self.assertRaises(CancelledError):
            self._run("synthetic-interrupted-rollback", success=self._unavailable)
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM effect"), [])
        self.assertEqual(self._read(self.primary_path, "SELECT * FROM success_event"), [])
        self.assertEqual(self._read(self.denials_path, "SELECT * FROM denial_event"), [])
        self.assertEqual(self.gaps, [])
