"""Local F05-07 chain and checkpoint tests using synthetic L2 references."""

import json
import os
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m12.audit_chain import (
    AuditIntegrityError,
    Checkpoint,
    _digest,
    initialize_chain,
    run_local_audited,
    verify_chain,
)


_TENANT = "synthetic-l2-tenant"
_MARKER = "SYNTHETIC_L2_PRIVATE_VALUE"
_DEFAULT_ANCHOR = object()


class AuditChainTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory(prefix="qisha-f05-07-chain-")))
        self.primary_path = directory / "primary.sqlite"
        self.denial_path = directory / "denials.sqlite"
        self.primary = self.enterContext(closing(
            sqlite3.connect(self.primary_path, isolation_level=None),
        ))
        self.primary.execute("CREATE TABLE effect (value TEXT NOT NULL)")
        initialize_chain(self.primary)
        self.denials = self.enterContext(closing(
            sqlite3.connect(self.denial_path, isolation_level=None),
        ))
        initialize_chain(self.denials)
        self.anchors = self.enterContext(closing(
            sqlite3.connect(directory / "checkpoints.sqlite", isolation_level=None),
        ))
        self.anchors.execute("""
            CREATE TABLE checkpoint (
                tenant_id TEXT, stream TEXT, seq INTEGER, event_hash TEXT,
                PRIMARY KEY (tenant_id, stream, seq)
            )
        """)
        self._pin(self.primary, "success")
        self._pin(self.denials, "denial")
        self.gaps = []

    def _pin(self, connection, stream):
        head = verify_chain(connection, _TENANT, stream)
        self.anchors.execute(
            "INSERT INTO checkpoint VALUES (?, ?, ?, ?)",
            (head.tenant_id, head.stream, head.seq, head.event_hash),
        )

    def _anchor(self, stream):
        row = self.anchors.execute(
            "SELECT * FROM checkpoint WHERE tenant_id = ? AND stream = ? ORDER BY seq DESC LIMIT 1",
            (_TENANT, stream),
        ).fetchone()
        return Checkpoint(*row)

    def _run(self, *, permit=True, tenant_id=_TENANT, key="synthetic-l2-logical-operation",
             denial_path=None, success_anchor=_DEFAULT_ANCHOR, denial_anchor=_DEFAULT_ANCHOR):
        if tenant_id == _TENANT:
            if success_anchor is _DEFAULT_ANCHOR:
                success_anchor = self._anchor("success")
            if denial_anchor is _DEFAULT_ANCHOR:
                denial_anchor = self._anchor("denial")
        else:
            success_anchor = Checkpoint(tenant_id, "success", 0, "0" * 64)
            denial_anchor = Checkpoint(tenant_id, "denial", 0, "0" * 64)
        return run_local_audited(
            connection=self.primary,
            denial_path=denial_path or self.denial_path,
            tenant_id=tenant_id,
            actor_id="synthetic-l2-actor",
            logical_key=key,
            authorize=lambda: permit,
            mutate=lambda conn: conn.execute("INSERT INTO effect VALUES (?)", (_MARKER,)),
            report_gap=self.gaps.append,
            success_anchor=success_anchor,
            denial_anchor=denial_anchor,
        )

    def test_append_only_and_independent_tenant_streams(self):
        self.assertEqual(self._run(permit=False)["outcome"], "denied")
        self.assertEqual(self._run()["outcome"], "succeeded")
        other = "synthetic-l2-other-tenant"
        self.assertEqual(self._run(tenant_id=other)["outcome"], "succeeded")
        self.assertEqual(verify_chain(self.primary, _TENANT, "success").seq, 1)
        self.assertEqual(verify_chain(self.primary, other, "success").seq, 1)
        self.assertEqual(verify_chain(self.denials, _TENANT, "denial").seq, 1)
        for sql in (
            "UPDATE audit_event SET content = '{}'",
            "DELETE FROM audit_event",
            "INSERT OR REPLACE INTO audit_event SELECT * FROM audit_event",
        ):
            with self.subTest(sql=sql):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "audit_append_only"):
                    self.primary.execute(sql)

    def test_partial_success_append_rolls_back_event_and_effect(self):
        self.primary.execute("""
            CREATE TRIGGER synthetic_append_failure AFTER INSERT ON audit_event BEGIN
                SELECT RAISE(FAIL, 'SYNTHETIC_L2_PRIVATE_VALUE');
            END
        """)
        result = self._run()
        self.assertEqual(result["reason_code"], "audit_unavailable")
        self.assertNotIn(_MARKER, repr(result))
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (0,))
        self.assertEqual(verify_chain(self.primary, _TENANT, "success").seq, 0)
        self.assertEqual(verify_chain(self.denials, _TENANT, "denial").seq, 1)

    def test_ignored_audit_inserts_do_not_report_persisted_outcomes(self):
        for store in (self.primary, self.denials):
            store.execute("""
                CREATE TRIGGER synthetic_ignore_append BEFORE INSERT ON audit_event BEGIN
                    SELECT RAISE(IGNORE);
                END
            """)
        result = self._run()
        self.assertEqual(result["code"], "audit_gap")
        self.assertEqual(self.gaps, [result])
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (0,))
        self.assertEqual(verify_chain(self.primary, _TENANT, "success").seq, 0)
        self.assertEqual(verify_chain(self.denials, _TENANT, "denial").seq, 0)

    def test_modified_content_is_detected_and_next_write_fails_closed(self):
        self._run()
        self._pin(self.primary, "success")
        self.primary.execute("DROP TRIGGER audit_no_update")
        self.primary.execute("UPDATE audit_event SET content = '{}'")
        with self.assertRaisesRegex(AuditIntegrityError, "audit_chain_digest"):
            verify_chain(self.primary, _TENANT, "success", self._anchor("success"))
        result = self._run()
        self.assertEqual(result["reason_code"], "audit_unavailable")
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (1,))
        self.assertEqual(verify_chain(self.denials, _TENANT, "denial").seq, 1)
        self.assertNotIn(_MARKER, repr(result))

    def test_checkpoint_detects_restored_valid_prefix(self):
        self._run()
        self._run(key="synthetic-l2-second-operation")
        self._pin(self.primary, "success")
        self.primary.execute("DROP TRIGGER audit_no_delete")
        self.primary.execute("DELETE FROM audit_event WHERE seq = 2")
        self.assertEqual(verify_chain(self.primary, _TENANT, "success").seq, 1)
        with self.assertRaisesRegex(AuditIntegrityError, "audit_anchor_mismatch"):
            verify_chain(self.primary, _TENANT, "success", self._anchor("success"))
        self.assertEqual(self._run()["outcome"], "denied")
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (2,))

    def test_broken_denial_chain_reports_gap_without_persisting_effect(self):
        self._run(permit=False)
        self.denials.execute("DROP TRIGGER audit_no_update")
        self.denials.execute("UPDATE audit_event SET prev_hash = event_hash")
        result = self._run()
        self.assertEqual(result["code"], "audit_gap")
        self.assertEqual(self.gaps, [result])
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (0,))
        self.assertEqual(verify_chain(self.primary, _TENANT, "success").seq, 0)

    def test_primary_file_cannot_be_used_as_denial_store(self):
        with self.assertRaisesRegex(ValueError, "separate database"):
            self._run(denial_path=self.primary_path)
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (0,))

    def test_hard_link_to_primary_cannot_be_used_as_denial_store(self):
        alias = self.primary_path.with_name("primary-hard-link.sqlite")
        try:
            os.link(self.primary_path, alias)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Hard links unavailable for this synthetic directory: {error}")
        with self.assertRaisesRegex(ValueError, "separate database"):
            self._run(denial_path=alias)
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (0,))

    def test_denial_writer_is_fenced_at_primary_commit_in_wal_mode(self):
        self.assertEqual(self.denials.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        observed = []

        def check_commit(sql):
            if sql == "COMMIT":
                try:
                    self.denials.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as error:
                    observed.append(error.sqlite_errorcode)
                else:
                    self.denials.execute("ROLLBACK")
                    observed.append("unlocked")

        self.denials.execute("PRAGMA busy_timeout=0")
        self.primary.set_trace_callback(check_commit)
        try:
            self.assertEqual(self._run()["outcome"], "succeeded")
        finally:
            self.primary.set_trace_callback(None)
        self.assertEqual(observed, [sqlite3.SQLITE_BUSY])
        self.denials.execute("BEGIN IMMEDIATE")
        self.denials.execute("ROLLBACK")

    def test_rehashed_event_must_match_local_content_contract(self):
        self._run(permit=False)
        self.denials.execute("DROP TRIGGER audit_no_update")
        seq, attempt, canonical, previous = self.denials.execute(
            "SELECT seq, physical_attempt_id, content, prev_hash FROM audit_event"
        ).fetchone()
        original = json.loads(canonical)
        missing = original.copy()
        del missing["reason_code"]
        cases = {
            "missing field": missing,
            "extra field": dict(original, free_text=_MARKER),
            "wrong outcome": dict(original, outcome="succeeded"),
            "wrong attempt": dict(original, physical_attempt_id="synthetic-different-attempt"),
            "unknown reason": dict(original, reason_code="unknown_code"),
            "naive time": dict(original, occurred_at="2026-12-11T10:00:00"),
            "invalid time": dict(original, occurred_at="2026-02-30T10:00:00+00:00"),
            "non-token reference": dict(original, logical_key="synthetic reference"),
            "non-object": [original],
        }
        for case, event in cases.items():
            with self.subTest(case=case):
                content = json.dumps(event, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
                digest = _digest(_TENANT, "denial", seq, previous, attempt, content)
                self.denials.execute("UPDATE audit_event SET content = ?, event_hash = ?", (content, digest))
                with self.assertRaisesRegex(AuditIntegrityError, "^audit_chain_content$"):
                    verify_chain(self.denials, _TENANT, "denial", self._anchor("denial"))

    def test_checkpoints_are_required_for_success_and_scoped_to_stream_and_tenant(self):
        self.assertEqual(self._run(success_anchor=None)["reason_code"], "audit_unavailable")
        self.assertEqual(self._run(denial_anchor=None)["code"], "audit_gap")
        for anchor in (self._anchor("denial"), Checkpoint("synthetic-other-tenant", "success", 0, "0" * 64)):
            with self.subTest(anchor=anchor):
                with self.assertRaisesRegex(AuditIntegrityError, "audit_anchor_scope"):
                    verify_chain(self.primary, _TENANT, "success", anchor)
                self.assertEqual(self._run(success_anchor=anchor)["outcome"], "denied")
        self.assertEqual(self.primary.execute("SELECT count(*) FROM effect").fetchone(), (0,))

    def test_rehashed_prefix_conflicts_with_checkpoint_and_unanchored_suffix_can_disappear(self):
        self._run()
        self._pin(self.primary, "success")
        anchor = self._anchor("success")
        self._run(key="synthetic-suffix")
        self.primary.execute("DROP TRIGGER audit_no_delete")
        self.primary.execute("DELETE FROM audit_event WHERE seq = 2")
        self.assertEqual(verify_chain(self.primary, _TENANT, "success", anchor), anchor)

        self.primary.execute("DROP TRIGGER audit_no_update")
        attempt, canonical, previous = self.primary.execute(
            "SELECT physical_attempt_id, content, prev_hash FROM audit_event WHERE seq = 1"
        ).fetchone()
        event = dict(json.loads(canonical), actor_id="synthetic-rewritten-actor")
        content = json.dumps(event, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        digest = _digest(_TENANT, "success", 1, previous, attempt, content)
        self.primary.execute("UPDATE audit_event SET content = ?, event_hash = ?", (content, digest))
        self.assertEqual(verify_chain(self.primary, _TENANT, "success").event_hash, digest)
        with self.assertRaisesRegex(AuditIntegrityError, "audit_anchor_mismatch"):
            verify_chain(self.primary, _TENANT, "success", anchor)
