"""Batch 3 resource and assignment-reader adapters for the local M03 SQLite store."""

from contextlib import contextmanager
from datetime import UTC, datetime
from json import dumps, loads
from re import fullmatch
from secrets import token_bytes

from qisha.modules.m02.ports import StaffAssignmentView

from .program_create_http import _public_row, _uuid, _valid_text


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cohort_staff_resource (
    tenant TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('group', 'assignment')),
    id TEXT NOT NULL, cohort TEXT NOT NULL, owner TEXT, content TEXT NOT NULL,
    CHECK ((kind = 'assignment') = (owner IS NOT NULL)),
    PRIMARY KEY (tenant, kind, id)
);
CREATE INDEX IF NOT EXISTS cohort_staff_collection
    ON cohort_staff_resource(tenant, kind, cohort, id);
CREATE INDEX IF NOT EXISTS cohort_staff_owner
    ON cohort_staff_resource(tenant, kind, owner, cohort, id);
CREATE TABLE IF NOT EXISTS cohort_staff_binding (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    digest_key BLOB NOT NULL CHECK (length(digest_key) = 32)
);
"""
GROUP_FIELDS = ("id", "cohort_id", "group_code")
STAFF_FIELDS = ("id", "user_id", "cohort_id", "duty", "valid_from", "valid_to",
                "revoked_at", "version")


def timestamp(value):
    if type(value) is not str or not fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value
    ):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def utc_text(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Missing trusted operation time")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def assignment_values(row, duties):
    user, duty = _uuid(row["user_id"]), row["duty"]
    start, end = timestamp(row["valid_from"]), timestamp(row.get("valid_to"))
    if (user is None or type(duty) is not str or duty not in duties or start is None
            or (row.get("valid_to") is not None and (end is None or end <= start))):
        return None
    return {"user_id": user, "duty": duty, "valid_from": utc_text(start),
            "valid_to": utc_text(end) if end is not None else None}


def _row(kind, identifier, cohort, owner, content, duties):
    row = loads(content)
    if (type(row) is not dict or _uuid(identifier) != identifier or _uuid(cohort) != cohort
            or row.get("id") != identifier or row.get("cohort_id") != cohort):
        raise ValueError("Invalid cohort resource binding")
    if kind == "group":
        if (owner is None and row.keys() == set(GROUP_FIELDS)
                and _valid_text(row["group_code"], 40, True) is None):
            return row
    elif set(STAFF_FIELDS) <= row.keys() <= set(STAFF_FIELDS) | {"revocation_reason"}:
        values = assignment_values(row, duties)
        reason = row.get("revocation_reason")
        revoked = row["revoked_at"] is not None
        if (values is not None and row["user_id"] == owner
                and all(row[key] == value for key, value in values.items())
                and type(row["version"]) is int and row["version"] >= 1
                and (not revoked or (timestamp(row["revoked_at"]) is not None
                                     and _valid_reason(reason) and row["version"] > 1))
                and (revoked or "revocation_reason" not in row)):
            return row
    raise ValueError("Invalid persisted cohort resource")


def _valid_reason(reason):
    return (type(reason) is dict and {"code"} <= reason.keys() <= {"code", "note"}
            and type(reason["code"]) is str and fullmatch(r"[A-Za-z0-9_.-]{1,80}", reason["code"])
            and ("note" not in reason or _valid_text(reason["note"], 1000, False) is None))


def _synthetic(row):
    # Mainline's local store has implicit L2 provenance. Explicit indicators,
    # when present, must agree with that environment.
    return (type(row) is dict and row.get("privacy_level", "L2") == "L2"
            and row.get("synthetic", True) is True)


class CohortStaffStore:
    """Bind one local program store to Batch 3 and the canonical M02 reader port."""

    def __init__(self, program_store, *, duties):
        self.program_store = program_store
        self.duties = duties
        with program_store.connection() as sql:
            sql.executescript(_SCHEMA)
            sql.execute("INSERT OR IGNORE INTO cohort_staff_binding VALUES (1, ?)", (token_bytes(32),))
            self.digest_key = sql.execute(
                "SELECT digest_key FROM cohort_staff_binding WHERE singleton = 1"
            ).fetchone()[0]
            if type(self.digest_key) is not bytes or len(self.digest_key) != 32:
                raise ValueError("Invalid cohort fixture key")

    @contextmanager
    def read(self):
        with self.program_store.connection() as sql:
            sql.execute("BEGIN")
            yield CohortStaffRows(sql, self.duties)

    def assignments(self, *, tenant_id, user_id, as_of):
        """Expose only committed M03 assignment facts to BL-023 readers."""
        with self.read() as rows:
            return rows.assignments(tenant_id=tenant_id, user_id=user_id, as_of=as_of)


class CohortStaffRows:
    def __init__(self, sql, duties, *, prior_assignment=None, pending_assignment=None):
        self.sql = sql
        self.duties = duties
        self.prior_assignment = prior_assignment
        self.pending_assignment = pending_assignment

    def cohort(self, tenant, cohort):
        if cohort is None:
            return None
        record = self.sql.execute("SELECT content FROM resource WHERE kind = 1 AND tenant = ? AND id = ?",
                                  (tenant, cohort)).fetchone()
        if record is None:
            return None
        row = loads(record[0])
        program = row.get("program_id") if type(row) is dict else None
        if (not _synthetic(row) or _uuid(program) is None
                or _public_row(row, tenant, cohort, parent_id=program) is None):
            raise ValueError("Invalid local cohort")
        record = self.sql.execute("SELECT content FROM resource WHERE kind = 0 AND tenant = ? AND id = ?",
                                  (tenant, program)).fetchone()
        if record is None:
            raise ValueError("Missing local cohort parent")
        parent_row = loads(record[0])
        parent = _public_row(parent_row, tenant, program)
        if parent is None or not _synthetic(parent_row):
            raise ValueError("Invalid local cohort parent")
        return {"id": cohort, "program_id": program, "status": parent["status"]}

    def get(self, tenant, kind, identifier):
        record = self.sql.execute(
            "SELECT cohort, owner, content FROM cohort_staff_resource WHERE tenant = ? AND kind = ? AND id = ?",
            (tenant, kind, identifier),
        ).fetchone()
        return _row(kind, identifier, *record, self.duties) if record else None

    def collection(self, tenant, kind, cohort, *, owner=None, after="", limit=-1):
        query = ("SELECT id, owner, content FROM cohort_staff_resource WHERE tenant = ? "
                 "AND kind = ? AND cohort = ? AND id > ?")
        parameters = (tenant, kind, cohort, after)
        if owner is not None:
            query += " AND owner = ?"
            parameters += (owner,)
        records = self.sql.execute(query + " ORDER BY id LIMIT ?", (*parameters, limit))
        return (_row(kind, identifier, cohort, actual_owner, content, self.duties)
                for identifier, actual_owner, content in records)

    def assignments(self, *, tenant_id, user_id, as_of):
        records = self.sql.execute(
            "SELECT id, cohort, owner, content FROM cohort_staff_resource "
            "WHERE tenant = ? AND kind = 'assignment' AND owner = ? ORDER BY id", (tenant_id, user_id),
        ).fetchall()
        result = []
        for identifier, cohort_id, owner, content in records:
            if identifier == self.pending_assignment:
                continue
            row = _row("assignment", identifier, cohort_id, owner, content, self.duties)
            if self.prior_assignment is not None and identifier == self.prior_assignment["id"]:
                # Authorize the revocation against its preimage when the actor
                # revokes their own scope. Verify the actual new row separately.
                row = self.prior_assignment
            cohort = self.cohort(tenant_id, cohort_id)
            if cohort is None:
                raise ValueError("Missing local assignment cohort")
            result.append(StaffAssignmentView(
                tenant_id, user_id, cohort["program_id"], cohort_id, row["duty"],
                timestamp(row["valid_from"]), timestamp(row["valid_to"]), timestamp(row["revoked_at"]),
            ))
        return tuple(result)

    def insert(self, tenant, kind, row):
        written = self.sql.execute(
            "INSERT INTO cohort_staff_resource (tenant, kind, id, cohort, owner, content) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (tenant, kind, row["id"], row["cohort_id"], row.get("user_id"), dumps(row)),
        )
        if written.rowcount != 1:
            raise OSError("Cohort resource insert did not reconcile")

    def replace_assignment(self, tenant, before, row):
        written = self.sql.execute(
            "UPDATE cohort_staff_resource SET content = ? WHERE tenant = ? AND kind = 'assignment' "
            "AND id = ? AND cohort = ?", (dumps(row), tenant, before["id"], before["cohort_id"]),
        )
        if written.rowcount != 1:
            raise OSError("Assignment revocation did not reconcile")

    def insert_receipt(self, key, request_digest, resource_id, expires_at):
        if self.sql.execute("INSERT INTO replay VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (*key, request_digest, resource_id, expires_at.isoformat())).rowcount != 1:
            raise OSError("Cohort receipt did not reconcile")
