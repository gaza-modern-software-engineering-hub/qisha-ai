"""Transactional role-assignment records for the local L2 binding."""

from threading import RLock

from .grant_ledger import AuditedLedger


_SCHEMA = """
CREATE TABLE role_assignments (
    tenant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    requester_id TEXT NOT NULL,
    role TEXT NOT NULL,
    scope TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    request_note TEXT,
    valid_to TEXT,
    replay_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    state TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    request_ref TEXT NOT NULL,
    approved_by TEXT,
    approval_ref TEXT,
    approval_note TEXT,
    rejection_ref TEXT,
    rejection_note TEXT,
    revoked_by TEXT,
    revoked_at TEXT,
    revocation_ref TEXT,
    revocation_note TEXT,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, requester_id, replay_key),
    CHECK (approved_by IS NULL OR (approved_by <> requester_id AND approved_by <> subject_id)),
    CHECK (state <> 'active' OR (approved_by IS NOT NULL AND approval_ref IS NOT NULL)),
    FOREIGN KEY (request_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (approval_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (rejection_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (revocation_ref) REFERENCES grant_audit(event_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX role_assignment_subject ON role_assignments (tenant_id, subject_id, state);
"""


class RoleAssignmentLedger(AuditedLedger):
    """Own a dedicated process-local SQLite store for L2 role assignments."""

    def __init__(self, run_audited, observe=None):
        super().__init__(run_audited, observe, schema=_SCHEMA)
        self.lock = RLock()

    def get(self, tenant, assignment_id):
        return self._db.execute(
            "SELECT * FROM role_assignments WHERE tenant_id = ? AND id = ?",
            (tenant, assignment_id),
        ).fetchone()

    def replay(self, tenant, requester, key):
        return self._db.execute(
            """
            SELECT * FROM role_assignments
            WHERE tenant_id = ? AND requester_id = ? AND replay_key = ?
            """,
            (tenant, requester, key),
        ).fetchone()

    def list(self, tenant, subject=None, *, after=""):
        query = "SELECT * FROM role_assignments WHERE tenant_id = ? AND id > ?"
        if subject is None:
            return self._db.execute(query + " ORDER BY id", (tenant, after)).fetchall()
        return self._db.execute(
            query + " AND subject_id = ? ORDER BY id", (tenant, after, subject)
        ).fetchall()
