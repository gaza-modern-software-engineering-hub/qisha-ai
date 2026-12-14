"""SQLite persistence for the local synthetic P-02/P-07 binding."""

from collections.abc import Mapping
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from secrets import token_bytes
from sqlite3 import Error, connect

from .program_read_http import ProgramReadUnavailable

_SCHEMA = """
CREATE TABLE resource (
    kind INTEGER NOT NULL, tenant TEXT NOT NULL, id TEXT NOT NULL, content TEXT NOT NULL,
    PRIMARY KEY (kind, tenant, id)
);
CREATE TABLE declared_version (
    tenant TEXT NOT NULL, parent TEXT NOT NULL, id TEXT NOT NULL,
    PRIMARY KEY (tenant, parent, id)
);
CREATE TABLE replay (
    tenant TEXT NOT NULL, actor TEXT NOT NULL, operation TEXT NOT NULL, parent TEXT NOT NULL,
    key_digest BLOB NOT NULL, request_digest BLOB, resource_id TEXT, expires_at TEXT,
    PRIMARY KEY (tenant, actor, operation, parent, key_digest)
);
"""
_DETAILS = """
CREATE TABLE program_audit_detail (
    event_id TEXT PRIMARY KEY, content TEXT NOT NULL,
    FOREIGN KEY (event_id) REFERENCES audit_event(physical_attempt_id)
);
CREATE TRIGGER program_audit_no_update BEFORE UPDATE ON program_audit_detail
BEGIN SELECT RAISE(ABORT, 'audit_append_only'); END;
CREATE TRIGGER program_audit_no_delete BEFORE DELETE ON program_audit_detail
BEGIN SELECT RAISE(ABORT, 'audit_append_only'); END;
CREATE TRIGGER program_audit_no_replace BEFORE INSERT ON program_audit_detail
WHEN EXISTS (SELECT 1 FROM program_audit_detail WHERE event_id = NEW.event_id)
BEGIN SELECT RAISE(ABORT, 'audit_append_only'); END;
"""


def _scope(key):
    tenant, actor, operation, parent, digest = key
    return tenant, actor, operation, parent or "", digest


class _Rows(Mapping):
    """Read adapter for the existing local read handler."""

    def __init__(self, store, cohort):
        self.store = store
        self.cohort = cohort

    def __getitem__(self, key):
        try:
            with self.store.connection() as sql:
                row = _resource(sql, self.cohort, *key)
        except (Error, ValueError):
            raise ProgramReadUnavailable from None
        if row is None:
            raise KeyError(key)
        return row

    def __iter__(self):
        try:
            with self.store.connection() as sql:
                return iter(sql.execute("SELECT tenant, id FROM resource WHERE kind = ?",
                                        (self.cohort,)).fetchall())
        except Error:
            raise ProgramReadUnavailable from None

    def __len__(self):
        try:
            with self.store.connection() as sql:
                return sql.execute("SELECT count(*) FROM resource WHERE kind = ?",
                                   (self.cohort,)).fetchone()[0]
        except Error:
            raise ProgramReadUnavailable from None


def _resource(sql, cohort, tenant, resource_id):
    result = sql.execute("SELECT content FROM resource WHERE kind = ? AND tenant = ? AND id = ?",
                         (cohort, tenant, resource_id)).fetchone()
    return loads(result[0]) if result else None


def _event_detail(event):
    detail = asdict(event)
    detail["occurred_at"] = event.occurred_at.isoformat()
    return dumps(detail, sort_keys=True, separators=(",", ":"))


def _detail_hash(content):
    return sha256(content.encode("ascii")).hexdigest()


class ProgramCreateSQLite:
    """Own a new pair of local fixture databases in a trusted directory.

    Share this store between handlers of the same fixture. The digest key
    lives for the fixture lifetime. Supply trusted checkpoints for a pinned
    prefix (the initial empty-store checkpoints are the default).
    """

    def __init__(self, directory, *, initialize_audit, run_audited, checkpoint):
        directory = Path(directory).resolve(strict=True)
        self.primary = directory / "program-create.sqlite"
        self.denials = directory / "program-create-denials.sqlite"
        self.digest_key = token_bytes(32)
        self.checkpoint = checkpoint
        self.run_audited = run_audited
        for path in (self.primary, self.denials):
            path.touch(exist_ok=False)
            with self.connection(path) as sql:
                initialize_audit(sql)
                sql.executescript(_DETAILS)
                if path == self.primary:
                    sql.executescript(_SCHEMA)
        self.programs = _Rows(self, False)
        self.cohorts = _Rows(self, True)

    @contextmanager
    def connection(self, path=None):
        with closing(connect((path or self.primary).resolve().as_uri() + "?mode=rw",
                             uri=True, isolation_level=None)) as sql:
            sql.execute("PRAGMA foreign_keys = ON")
            yield sql

    @staticmethod
    def append_detail(sql, event):
        if sql.execute("INSERT INTO program_audit_detail VALUES (?, ?)",
                       (event.event_id, _event_detail(event))).rowcount != 1:
            raise OSError("Audit detail was not appended")

    @staticmethod
    def verify_detail(sql, attempt_id, expected):
        row = sql.execute("SELECT content FROM program_audit_detail WHERE event_id = ?",
                          (attempt_id,)).fetchone()
        if row is None or type(row[0]) is not str or not row[0].isascii() or _detail_hash(row[0]) != expected:
            raise ValueError("program_audit_detail_mismatch")

    def run(self, actor, operation, attempt_id, *, authorize, mutate, success_event,
            denial_event, verify_publication, gap):
        def append_success(tx, _):
            self.append_detail(tx, success_event())
            verify_publication(_Transaction(tx))

        with self.connection() as sql:
            return self.run_audited(
                connection=sql, denial_path=self.denials, tenant_id=actor.tenant_id,
                actor_id=actor.user_id, logical_key=operation, physical_attempt_id=attempt_id,
                authorize=lambda: authorize(_Transaction(sql)),
                mutate=lambda tx: mutate(_Transaction(tx)),
                report_gap=gap, success_anchor=self.checkpoint(actor.tenant_id, "success"),
                denial_anchor=self.checkpoint(actor.tenant_id, "denial"),
                after_success_append=append_success,
                after_denial_append=lambda tx, attempt: self.append_detail(
                    tx, denial_event(attempt["reason_code"])),
                detail_digest=lambda stream, attempt: _detail_hash(_event_detail(
                    success_event() if stream == "success" else denial_event(attempt["reason_code"]))),
                verify_detail=self.verify_detail,
            )

    def expire(self, _actor, key, expires_at):
        """Reduce an expired receipt to its scoped key tombstone."""
        with self.connection() as sql:
            _Transaction(sql).expire(key, expires_at)


class _Transaction:
    def __init__(self, sql):
        self.sql = sql

    def get_row(self, tenant, cohort, resource_id):
        return _resource(self.sql, cohort, tenant, resource_id)

    def versions_exist(self, tenant, parent, versions):
        return all(self.sql.execute("SELECT 1 FROM declared_version WHERE tenant = ? "
                                    "AND parent = ? AND id = ?", (tenant, parent, version)).fetchone()
                   for version in versions)

    def get_replay(self, key):
        value = self.sql.execute(
            "SELECT request_digest, resource_id, expires_at FROM replay WHERE "
            "(tenant, actor, operation, parent, key_digest) = (?, ?, ?, ?, ?)", _scope(key)
        ).fetchone()
        if value and value[0] is not None:
            return value[0], value[1], datetime.fromisoformat(value[2])
        return value

    def conflicts(self, tenant, cohort, natural_key, *, excluding=""):
        return any(type(row) is not dict or all(row.get(field) == value
                   for field, value in natural_key.items())
                   for (content,) in self.sql.execute(
                       "SELECT content FROM resource WHERE kind = ? AND tenant = ? AND id <> ?",
                       (cohort, tenant, excluding))
                   for row in (loads(content),))

    def publish(self, tenant, cohort, row, key, request_digest, expires_at):
        if (self.sql.execute("INSERT INTO resource VALUES (?, ?, ?, ?)",
                             (cohort, tenant, row["id"], dumps(row))).rowcount != 1
                or self.sql.execute("INSERT INTO replay VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                    (*_scope(key), request_digest, row["id"],
                                     expires_at.isoformat())).rowcount != 1):
            raise OSError("Creation effects did not reconcile")

    def expire(self, key, expires_at):
        self.sql.execute(
            "UPDATE replay SET request_digest = NULL, resource_id = NULL, expires_at = NULL "
            "WHERE (tenant, actor, operation, parent, key_digest) = (?, ?, ?, ?, ?) "
            "AND expires_at = ?", (*_scope(key), expires_at.isoformat())
        )
