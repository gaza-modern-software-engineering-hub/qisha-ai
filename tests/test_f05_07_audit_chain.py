"""Local F05-07 chain and checkpoint tests using synthetic L2 references."""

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
    initialize_chain,
    run_local_audited,
    verify_chain,
)


_TENANT = "synthetic-l2-tenant"
_MARKER = "SYNTHETIC_L2_PRIVATE_VALUE"


class AuditChainTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory(prefix="qisha-f05-07-chain-")))
        self.denial_path = directory / "denials.sqlite"
        self.primary = self.enterContext(closing(
            sqlite3.connect(directory / "primary.sqlite", isolation_level=None),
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

    def _run(self, *, permit=True, tenant_id=_TENANT, key="synthetic-l2-logical-operation"):
        if tenant_id == _TENANT:
            success_anchor = self._anchor("success")
            denial_anchor = self._anchor("denial")
        else:
            success_anchor = Checkpoint(tenant_id, "success", 0, "0" * 64)
            denial_anchor = Checkpoint(tenant_id, "denial", 0, "0" * 64)
        return run_local_audited(
            connection=self.primary,
            denial_path=self.denial_path,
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
