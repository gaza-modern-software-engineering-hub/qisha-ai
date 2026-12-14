"""Transactional SQLite ledgers for local synthetic M02 bindings."""

from dataclasses import asdict
from json import dumps
from sqlite3 import Row, connect
from uuid import uuid4

from qisha.modules.m12.contracts import AuditOutcome


_GRANT_SCHEMA = """
CREATE TABLE grant_requests (
    tenant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    grantee_id TEXT NOT NULL,
    grant_type TEXT NOT NULL,
    grantee_role TEXT NOT NULL,
    requester_id TEXT NOT NULL,
    replay_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    scope TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    state TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    request_ref TEXT NOT NULL,
    request_note TEXT,
    approved_by TEXT,
    approval_ref TEXT,
    approval_note TEXT,
    rejection_ref TEXT,
    rejection_note TEXT,
    revoked_by TEXT,
    revocation_ref TEXT,
    revoked_at TEXT,
    revoke_reason TEXT,
    revoke_note TEXT,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, requester_id, replay_key),
    FOREIGN KEY (request_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED,
    CHECK (approved_by IS NULL OR (approved_by <> requester_id AND approved_by <> grantee_id)),
    CHECK (state <> 'active' OR (approved_by IS NOT NULL AND approval_ref IS NOT NULL)),
    FOREIGN KEY (approval_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (rejection_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (revocation_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX grant_subject ON grant_requests (tenant_id, grantee_id, state);
"""

_AUDIT_SCHEMA = """
CREATE TABLE grant_audit (
    event_id TEXT PRIMARY KEY,
    tenant_id TEXT,
    resource_id TEXT,
    event_type TEXT NOT NULL,
    actor_id TEXT,
    content TEXT NOT NULL
);
"""


class AuditedLedger:
    """Own the primary and independent denial transactions for one L2 binding.

    The SQLite stores are process-local. The optional observer is a synthetic
    test hook that runs before appending to the authoritative store and may
    raise to fail the operation. External observer effects are not transactional.
    The caller serializes access to both connections.
    """

    def __init__(self, run_audited, observe, *, schema):
        self._db = connect(":memory:", isolation_level=None, check_same_thread=False)
        self._db.row_factory = Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_AUDIT_SCHEMA + schema)
        self._denials = connect(":memory:", isolation_level=None, check_same_thread=False)
        self._denials.executescript(_AUDIT_SCHEMA)
        self._run_audited = run_audited
        self._observe = observe

    def close(self):
        """Release the local primary and denial connections."""
        self._db.close()
        self._denials.close()

    def _append(self, connection, event):
        if self._observe is not None and self._observe(event) is False:
            raise OSError("Audit append rejected")
        content = asdict(event)
        content["occurred_at"] = event.occurred_at.isoformat()
        connection.execute(
            "INSERT INTO grant_audit VALUES (?, ?, ?, ?, ?, ?)",
            (event.event_id, event.tenant_id, event.resource_id, event.event_type,
             event.actor_id, dumps(content)),
        )

    def record(self, event):
        connection = self._denials if event.outcome is AuditOutcome.DENIED else self._db
        self._append(connection, event)

    def has_event(self, tenant, reference, grant_id, event_type, actor):
        return self._db.execute(
            """
            SELECT 1 FROM grant_audit
            WHERE event_id = ? AND tenant_id = ? AND resource_id = ?
              AND event_type = ? AND actor_id = ?
            """,
            (reference, tenant, grant_id, event_type, actor),
        ).fetchone() is not None

    def write(self, event, *, authorize, mutate, denied_event, related_events=(), verify_after_audit=None):
        def append_success(sql, _):
            self._append(sql, event)
            for related_event in related_events:
                self._append(sql, related_event)
            if verify_after_audit is not None and verify_after_audit() is not True:
                raise OSError("Authorization evidence changed before commit")

        return self._run_audited(
            connection=self._db,
            tenant_id=event.tenant_id,
            actor_id=event.actor_id,
            logical_key=event.resource_id,
            physical_attempt_id=str(uuid4()),
            authorize=authorize,
            mutate=mutate,
            append_success=append_success,
            append_denial=lambda attempt: self.record(denied_event(attempt["reason_code"])),
            report_gap=lambda gap: self.record(denied_event(gap["code"])),
        )


class GrantLedger(AuditedLedger):
    """Own the local independent grant records."""

    def __init__(self, run_audited, observe):
        super().__init__(run_audited, observe, schema=_GRANT_SCHEMA)

    def get(self, tenant, grant_id):
        return self._db.execute(
            "SELECT * FROM grant_requests WHERE tenant_id = ? AND id = ?", (tenant, grant_id)
        ).fetchone()

    def replay(self, tenant, actor, key):
        return self._db.execute(
            "SELECT * FROM grant_requests WHERE tenant_id = ? AND requester_id = ? AND replay_key = ?",
            (tenant, actor, key),
        ).fetchone()

    def list(self, tenant, grantee=None):
        if grantee is None:
            return self._db.execute(
                "SELECT * FROM grant_requests WHERE tenant_id = ? ORDER BY id", (tenant,)
            ).fetchall()
        return self._db.execute(
            "SELECT * FROM grant_requests WHERE tenant_id = ? AND grantee_id = ? ORDER BY id",
            (tenant, grantee),
        ).fetchall()
