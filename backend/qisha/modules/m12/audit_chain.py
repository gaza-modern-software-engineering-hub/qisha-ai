"""Append-only SQLite audit streams for the synthetic L2 spike.

Each sink has a separate per-tenant sequence and domain-separated hashes.
Checkpoints must come from a trusted source outside both event databases.
The local check covers an anchored prefix and the integrity of the stored
suffix. A rewrite or truncation entirely within an unanchored suffix can
escape detection. SQLite files share the local operator trust boundary.
Every append verifies its entire tenant stream, so cumulative work grows
quadratically with the stream length. The spike uses bounded synthetic data.
"""

import json
from contextlib import ExitStack, closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from os.path import samestat
from pathlib import Path
from re import fullmatch
from sqlite3 import Connection, connect
from uuid import uuid4

from .atomic import DENIAL_REASONS, run_audited
from .contracts import AuditOutcome, _token


_GENESIS = "0" * 64
_FIELDS = ("actor_id", "logical_key", "physical_attempt_id", "outcome")
_OUTCOMES = {"success": AuditOutcome.SUCCEEDED.value, "denial": AuditOutcome.DENIED.value}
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


def local_audit_components(checkpoint):
    if checkpoint is None:
        def checkpoint(tenant, stream):
            return Checkpoint(tenant, stream, 0, _GENESIS)

    return initialize_chain, run_local_audited, checkpoint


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


def _canonical_content(event):
    return json.dumps(event, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _valid_hash(value):
    return type(value) is str and fullmatch(r"[0-9a-f]{64}", value) is not None


def _verify_content(stream, attempt_id, content):
    fields = {*_FIELDS, "occurred_at"}
    if stream == "denial":
        fields.add("reason_code")
    try:
        event = json.loads(content)
        if not isinstance(event, dict) or event.keys() not in (fields, fields | {"detail_sha256"}):
            raise ValueError
        if "detail_sha256" in event and not _valid_hash(event["detail_sha256"]):
            raise ValueError
        if not all(_token(event[field]) for field in _FIELDS[:-1]):
            raise ValueError
        if (event["physical_attempt_id"] != attempt_id
                or event["outcome"] != _OUTCOMES[stream]):
            raise ValueError
        if stream == "denial" and event["reason_code"] not in DENIAL_REASONS:
            raise ValueError
        if datetime.fromisoformat(event["occurred_at"]).utcoffset() is None:
            raise ValueError
        # The writer emits canonical JSON. This also rejects duplicate keys.
        if _canonical_content(event) != content:
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise AuditIntegrityError("audit_chain_content") from None
    return event.get("detail_sha256")


def verify_chain(
    connection: Connection, tenant_id: str, stream: str, anchor: Checkpoint | None = None,
    *, verify_detail=None,
) -> Checkpoint:
    """Check one tenant stream in a single snapshot and return its current head."""
    def rows():
        yield from connection.execute(
            "SELECT seq, physical_attempt_id, content, prev_hash, event_hash "
            "FROM audit_event WHERE tenant_id = ? ORDER BY seq",
            (tenant_id,),
        )

    with closing(rows()) as entries:
        return verify_audit_rows(
            entries, tenant_id, stream, anchor,
            verify_detail=(None if verify_detail is None else
                           lambda attempt_id, digest: verify_detail(connection, attempt_id, digest)),
        )


def verify_audit_rows(rows, tenant_id, stream, anchor=None, *, verify_detail=None):
    """Check ordered rows from a single backend transaction."""
    if not _token(tenant_id) or stream not in _OUTCOMES:
        raise AuditIntegrityError("audit_chain_scope")
    head = Checkpoint(tenant_id, stream, 0, _GENESIS)
    if anchor is not None:
        if not isinstance(anchor, Checkpoint) or (anchor.tenant_id, anchor.stream) != (tenant_id, stream):
            raise AuditIntegrityError("audit_anchor_scope")
        if type(anchor.seq) is not int or anchor.seq < 0:
            raise AuditIntegrityError("audit_anchor_mismatch")
    anchor_found = anchor is None or anchor == head
    for seq, attempt_id, content, previous, digest in rows:
        if type(seq) is not int or seq != head.seq + 1 or previous != head.event_hash:
            raise AuditIntegrityError("audit_chain_link")
        if not isinstance(content, str) or not isinstance(attempt_id, str):
            raise AuditIntegrityError("audit_chain_content")
        if digest != _digest(tenant_id, stream, seq, previous, attempt_id, content):
            raise AuditIntegrityError("audit_chain_digest")
        detail_digest = _verify_content(stream, attempt_id, content)
        if verify_detail is not None:
            verify_detail(attempt_id, detail_digest)
        head = Checkpoint(tenant_id, stream, seq, digest)
        anchor_found = anchor_found or anchor == head
    if not anchor_found:
        raise AuditIntegrityError("audit_anchor_mismatch")
    return head


def _append(connection, stream, event, anchor, *, detail_sha256=None, verify_detail=None):
    if not connection.in_transaction:
        raise ValueError("An audit write requires an active transaction")
    tenant_id = event["tenant_id"]
    attempt_id = event["physical_attempt_id"]
    head = verify_chain(connection, tenant_id, stream, anchor, verify_detail=verify_detail)
    seq, canonical, digest = build_audit_link(head, event, detail_sha256)
    inserted = connection.execute(
        "INSERT INTO audit_event "
        "(tenant_id, seq, physical_attempt_id, content, prev_hash, event_hash) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (tenant_id, seq, attempt_id, canonical, head.event_hash, digest),
    )
    if inserted.rowcount != 1:
        raise AuditIntegrityError("audit_event_not_appended")


def build_audit_link(head, event, detail_sha256=None):
    tenant_id, stream, seq = head.tenant_id, head.stream, head.seq + 1
    attempt_id = event["physical_attempt_id"]
    content = {field: event[field] for field in _FIELDS}
    content["occurred_at"] = datetime.now(UTC).isoformat()
    if stream == "denial":
        content["reason_code"] = event["reason_code"]
    if detail_sha256 is not None:
        if not _valid_hash(detail_sha256):
            raise AuditIntegrityError("audit_detail_digest")
        content["detail_sha256"] = detail_sha256
    canonical = _canonical_content(content)
    digest = _digest(tenant_id, stream, seq, head.event_hash, attempt_id, canonical)
    _verify_content(stream, attempt_id, canonical)
    return seq, canonical, digest


def _distinct_denial_path(connection, denial_path):
    path = Path(denial_path).resolve()
    try:
        identity = path.stat()
    except FileNotFoundError:
        # Opening with mode=rw will fail closed without creating a store.
        identity = None
    for _, _, filename in connection.execute("PRAGMA database_list"):
        if filename:
            other = Path(filename).resolve()
            if path == other:
                raise ValueError("The denial sink must use a separate database")
            if identity is not None:
                other_identity = other.stat()
                if not identity.st_ino or not other_identity.st_ino:
                    raise ValueError("Audit store file identity is unavailable")
                if samestat(identity, other_identity):
                    raise ValueError("The denial sink must use a separate database")
    return path.as_uri()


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
    physical_attempt_id: str | None = None,
    after_success_append=None,
    after_denial_append=None,
    detail_digest=None,
    verify_detail=None,
) -> dict:
    """Wire the two SQLite sinks; require checkpoints supplied by the verifier.

    The caller can provision both checkpoints at genesis, then periodically
    pin verified heads outside these stores. Use dedicated seeded L2 stores on
    a local filesystem with stable paths, file identities and SQLite locking.
    Replacing or changing file aliases during an attempt is outside this
    boundary. The denial-store lock fences ordinary SQLite writers until the
    primary commit or rollback. It provides no cross-database commit or
    protection from writes outside SQLite.
    A caller that correlates returned evidence may supply its own fresh
    server-issued attempt identifier. Otherwise this adapter issues one.
    Optional trusted hooks may write correlated details through the supplied
    transaction and raise to roll back that stream's append.
    The optional detail_digest supplies the digest of those details for the
    chain envelope. The detail store must reconcile its bytes with the digest.
    """
    denial_uri = _distinct_denial_path(connection, denial_path)
    with ExitStack() as denial_lock:
        def append_success(primary, event):
            if success_anchor is None or denial_anchor is None:
                raise AuditIntegrityError("audit_anchor_required")
            denials = denial_lock.enter_context(closing(connect(f"{denial_uri}?mode=rw", uri=True)))
            # A read snapshot alone would allow another writer in WAL mode.
            denials.execute("BEGIN IMMEDIATE")
            verify_chain(denials, tenant_id, "denial", denial_anchor, verify_detail=verify_detail)
            digest = detail_digest("success", event) if detail_digest is not None else None
            _append(primary, "success", event, success_anchor, detail_sha256=digest,
                    verify_detail=verify_detail)
            if after_success_append is not None:
                after_success_append(primary, event)
            if verify_detail is not None:
                verify_detail(primary, event["physical_attempt_id"], digest)

        def append_denial(event):
            denial_lock.close()
            if denial_anchor is None:
                raise AuditIntegrityError("audit_anchor_required")
            with closing(connect(f"{denial_uri}?mode=rw", uri=True)) as denials:
                with denials:
                    denials.execute("PRAGMA foreign_keys = ON")
                    denials.execute("BEGIN IMMEDIATE")
                    digest = detail_digest("denial", event) if detail_digest is not None else None
                    _append(denials, "denial", event, denial_anchor, detail_sha256=digest,
                            verify_detail=verify_detail)
                    if after_denial_append is not None:
                        after_denial_append(denials, event)
                    if verify_detail is not None:
                        verify_detail(denials, event["physical_attempt_id"], digest)

        return run_audited(
            connection=connection,
            tenant_id=tenant_id,
            actor_id=actor_id,
            logical_key=logical_key,
            physical_attempt_id=uuid4().hex if physical_attempt_id is None else physical_attempt_id,
            authorize=authorize,
            mutate=mutate,
            append_success=append_success,
            append_denial=append_denial,
            report_gap=report_gap,
        )
