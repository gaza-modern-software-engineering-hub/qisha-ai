"""Append-only SQLite audit streams for the synthetic L2 spike.

Each sink has a separate per-tenant sequence and domain-separated hashes.
Checkpoints must come from a trusted source outside both event databases.
The local check covers an anchored prefix and the integrity of the stored
suffix. A rewrite or truncation entirely within an unanchored suffix can
escape detection. SQLite files share the local operator trust boundary.
"""

import json
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from sqlite3 import Connection, connect
from uuid import uuid4

from .atomic import run_audited


_GENESIS = "0" * 64
_FIELDS = ("actor_id", "logical_key", "physical_attempt_id", "outcome")
_SCHEMA = """
CREATE TABLE audit_event (
    tenant_id TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK (seq > 0),
    physical_attempt_id TEXT NOT NULL UNIQUE,
    content TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL,
    PRIMARY KEY (tenant_id, seq)
);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_event BEGIN
    SELECT RAISE(ABORT, 'audit_append_only');
END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_event BEGIN
    SELECT RAISE(ABORT, 'audit_append_only');
END;
CREATE TRIGGER audit_no_replace BEFORE INSERT ON audit_event
WHEN EXISTS (SELECT 1 FROM audit_event
             WHERE physical_attempt_id = NEW.physical_attempt_id)
  OR EXISTS (SELECT 1 FROM audit_event
             WHERE tenant_id = NEW.tenant_id AND seq = NEW.seq)
BEGIN
    SELECT RAISE(ABORT, 'audit_append_only');
END;
"""


@dataclass(frozen=True)
class Checkpoint:
    tenant_id: str
    stream: str
    seq: int
    event_hash: str


class AuditIntegrityError(ValueError):
    """The selected tenant stream failed its integrity check."""


def initialize_chain(connection: Connection) -> None:
    """Initialize a new event store before serving attempts."""
    if connection.in_transaction:
        raise ValueError("An idle audit store is required")
    connection.executescript(_SCHEMA)


def _digest(tenant_id, stream, seq, previous, attempt_id, content):
    canonical = json.dumps(
        [tenant_id, stream, seq, attempt_id, content],
        ensure_ascii=True, separators=(",", ":"),
    )
    return sha256(bytes.fromhex(previous) + canonical.encode("ascii")).hexdigest()


def verify_chain(
    connection: Connection, tenant_id: str, stream: str, anchor: Checkpoint | None = None,
) -> Checkpoint:
    """Check one tenant stream in a single snapshot and return its current head."""
    head = Checkpoint(tenant_id, stream, 0, _GENESIS)
    if anchor is not None and (anchor.tenant_id, anchor.stream) != (tenant_id, stream):
        raise AuditIntegrityError("audit_anchor_scope")
    anchor_found = anchor is None or anchor == head
    rows = connection.execute(
        "SELECT seq, physical_attempt_id, content, prev_hash, event_hash "
        "FROM audit_event WHERE tenant_id = ? ORDER BY seq",
        (tenant_id,),
    )
    for seq, attempt_id, content, previous, digest in rows:
        if seq != head.seq + 1 or previous != head.event_hash:
            raise AuditIntegrityError("audit_chain_link")
        if digest != _digest(tenant_id, stream, seq, previous, attempt_id, content):
            raise AuditIntegrityError("audit_chain_digest")
        head = Checkpoint(tenant_id, stream, seq, digest)
        anchor_found = anchor_found or anchor == head
    if not anchor_found:
        raise AuditIntegrityError("audit_anchor_mismatch")
    return head


def _append(connection, stream, event, anchor):
    if not connection.in_transaction:
        raise ValueError("An audit write requires an active transaction")
    tenant_id = event["tenant_id"]
    attempt_id = event["physical_attempt_id"]
    head = verify_chain(connection, tenant_id, stream, anchor)
    seq = head.seq + 1
    content = {field: event[field] for field in _FIELDS}
    content["occurred_at"] = datetime.now(UTC).isoformat()
    if stream == "denial":
        content["reason_code"] = event["reason_code"]
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    digest = _digest(tenant_id, stream, seq, head.event_hash, attempt_id, canonical)
    connection.execute(
        "INSERT INTO audit_event "
        "(tenant_id, seq, physical_attempt_id, content, prev_hash, event_hash) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (tenant_id, seq, attempt_id, canonical, head.event_hash, digest),
    )


def run_local_audited(
    *,
    connection: Connection,
    denial_path: Path,
    tenant_id: str,
    actor_id: str,
    logical_key: str,
    authorize,
    mutate,
    report_gap,
    success_anchor: Checkpoint,
    denial_anchor: Checkpoint,
) -> dict:
    """Wire the two SQLite sinks; require checkpoints supplied by the verifier.

    The caller can provision both checkpoints at genesis, then periodically
    pin verified heads outside these stores. Use dedicated seeded L2 stores.
    """
    denial_uri = Path(denial_path).resolve().as_uri()
    if any(
        filename and Path(filename).resolve().as_uri() == denial_uri
        for _, _, filename in connection.execute("PRAGMA database_list")
    ):
        raise ValueError("The denial sink must use a separate database")


    def append_success(primary, event):
        if success_anchor is None or denial_anchor is None:
            raise AuditIntegrityError("audit_anchor_required")
        with closing(connect(f"{denial_uri}?mode=ro", uri=True)) as denials:
            verify_chain(denials, tenant_id, "denial", denial_anchor)
        _append(primary, "success", event, success_anchor)

    def append_denial(event):
        if denial_anchor is None:
            raise AuditIntegrityError("audit_anchor_required")
        with closing(connect(f"{denial_uri}?mode=rw", uri=True)) as denials:
            with denials:
                denials.execute("BEGIN IMMEDIATE")
                _append(denials, "denial", event, denial_anchor)

    return run_audited(
        connection=connection,
        tenant_id=tenant_id,
        actor_id=actor_id,
        logical_key=logical_key,
        physical_attempt_id=uuid4().hex,
        authorize=authorize,
        mutate=mutate,
        append_success=append_success,
        append_denial=append_denial,
        report_gap=report_gap,
    )
