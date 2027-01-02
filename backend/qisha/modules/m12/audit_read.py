"""Persisted, scoped R24 audit chronology and internal chain status."""

import base64
from datetime import datetime, timezone
import hmac
import json
import re
from uuid import UUID, uuid4

from psycopg import Error, errors
from psycopg.rows import tuple_row

from .import_chain import IMPORT_CHAIN_TYPES, import_chain_hash


_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
_HEX_HASH = re.compile(r"[0-9a-f]{64}")
_CURSOR_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,512}")
_PAGE = """
    SELECT event_id, occurred_at, action, resource_type, resource_ref, outcome,
           program_id::text, cohort_id::text, group_id::text
    FROM app.read_r24_audit(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
_CHAIN = """
    SELECT chain_seq, tenant_id::text, id, event_type, actor_id, resource_id,
           outcome, reason_code, versions, justification_ref::text, prev_hash, event_hash
    FROM audit.audit_event
    WHERE tenant_id = %s
      AND (event_hash IS NOT NULL OR prev_hash IS NOT NULL OR event_type = ANY(%s))
    ORDER BY chain_seq
"""


class ReviewError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _time_bound(value):
    if value is None:
        return None
    try:
        if isinstance(value, str) and _RFC3339.fullmatch(value):
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ReviewError(422, "validation_failed") from None


def _validate_filter(value, limit):
    if value is not None and (
            not isinstance(value, str) or not 1 <= len(value) <= limit
            or not value.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in value)):
        raise ReviewError(422, "validation_failed")


def _event_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _project(row):
    identifier, when, action, resource_type, safe_ref, outcome, *_ = row
    event = {"event_id": identifier, "occurred_at": _utc(when), "action": action, "outcome": outcome}
    if resource_type is not None:
        event["resource_type"] = resource_type
    if safe_ref is not None:
        event["resource_ref"] = safe_ref
    return event


def _chain_status(db, tenant):
    status = {"verification": "not_run", "anchor_state": "not_configured"}
    previous = "0" * 64
    head = None
    # A single PostgreSQL cursor retains one statement snapshot while streaming.
    with db.cursor(name="r24_import_chain", row_factory=tuple_row) as cursor:
        cursor.itersize = 512
        cursor.execute(_CHAIN, (tenant, list(IMPORT_CHAIN_TYPES)))
        for sequence, row_tenant, identifier, event_type, actor, batch, outcome, reason, versions, justification, predecessor, digest in cursor:
            if event_type not in IMPORT_CHAIN_TYPES:
                return status
            if (row_tenant != tenant or type(sequence) is not int or sequence <= 0
                    or head is not None and sequence <= head or predecessor != previous
                    or not isinstance(digest, str) or not _HEX_HASH.fullmatch(digest)):
                return {**status, "verification": "broken"}
            expected = import_chain_hash(previous, row_tenant, identifier, event_type,
                                         actor, batch, outcome, reason, versions, justification)
            if not hmac.compare_digest(digest, expected):
                return {**status, "verification": "broken"}
            previous = digest
            head = sequence
    if head is not None:
        return {**status, "verification": "intact", "head_seq": head,
                "last_verified_at": _utc(datetime.now(timezone.utc))}
    return status


class AuditReadService:
    """Enforce R24 in the bound application transaction before any release."""

    def __init__(self, *, open_application, authority, cursor_key):
        if not isinstance(cursor_key, bytes) or len(cursor_key) < 32:
            raise ValueError("A server-owned audit cursor key of at least 32 bytes is required")
        self._open_application = open_application
        self._authority = authority
        self._cursor_key = cursor_key

    def _run(self, proof, operation):
        if not isinstance(proof, str) or not proof:
            raise ReviewError(401, "unauthenticated")
        opened = False
        try:
            with self._open_application(proof) as db:
                opened = True
                db.execute("SET LOCAL statement_timeout = '5s'")
                db.execute("SET LOCAL lock_timeout = '2s'")
                actor = self._authority.current(db, proof)
                if actor is None:
                    raise ReviewError(401, "unauthenticated")
                # Normal denials are returned here and raised only after the
                # transaction commits its canonical access decision.
                result = operation(db, actor)
                # The authority fence prevents concurrent revocation, but
                # the session or a role binding can expire while the read runs.
                if self._authority.current(db, proof) != actor:
                    self._authority.deny(db, actor, "unauthenticated")
                    result = ReviewError(401, "unauthenticated")
        except (errors.InsufficientPrivilege, PermissionError):
            if not opened:
                raise ReviewError(401, "unauthenticated") from None
            raise ReviewError(503, "audit_unavailable") from None
        except (Error, OSError):
            raise ReviewError(503, "audit_unavailable") from None
        if isinstance(result, ReviewError):
            raise result
        return result

    def _rows(self, db, proof, *, event_id=None, filters=(None,) * 5,
              before=(None, None), limit=1):
        with db.cursor(row_factory=tuple_row) as cursor:
            return cursor.execute(_PAGE, (proof, event_id, *filters, *before, limit)).fetchall()

    def _cursor_binding(self, actor, scopes, filters, limit):
        resource_type, resource_ref, action, from_time, to_time = filters
        return json.dumps([
            actor.tenant_id, actor.user_id, actor.session_id, actor.auth_epoch,
            actor.role.value, actor.bindings, scopes, resource_type, resource_ref, action,
            _utc(from_time) if from_time is not None else None,
            _utc(to_time) if to_time is not None else None, limit,
        ], separators=(",", ":")).encode()

    def _cursor_signature(self, binding, payload):
        return hmac.digest(self._cursor_key, b"R24 audit cursor\0" + binding + b"\0" + payload, "sha256")

    def _encode_cursor(self, binding, row):
        payload = json.dumps([_utc(row[1]), row[0]], separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(payload + self._cursor_signature(binding, payload)).decode().rstrip("=")

    def _decode_cursor(self, binding, cursor):
        if cursor is None:
            return None, None
        if not isinstance(cursor, str) or not _CURSOR_TOKEN.fullmatch(cursor):
            raise ReviewError(400, "malformed_request")
        try:
            encoded = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
            payload, supplied = encoded[:-32], encoded[-32:]
            if (base64.urlsafe_b64encode(encoded).decode().rstrip("=") != cursor
                    or not hmac.compare_digest(supplied, self._cursor_signature(binding, payload))):
                raise ValueError
            when, identifier = json.loads(payload)
            if not _event_id(identifier):
                raise ValueError
            return _time_bound(when), identifier
        except (TypeError, ValueError, UnicodeError, ReviewError):
            raise ReviewError(400, "malformed_request") from None

    def deny(self, proof, code, resource_id=None):
        """Record a transport denial without persisting request-provided references."""
        return self._run(proof, lambda db, actor: self._authority.deny(db, actor, code))

    def list_events(self, proof, *, resource_type=None, resource_ref=None,
                    action=None, from_time=None, to_time=None, limit=50, cursor=None,
                    request_id=None):
        def read(db, actor):
            try:
                _validate_filter(resource_type, 64)
                _validate_filter(resource_ref, 256)
                _validate_filter(action, 64)
                lower, upper = _time_bound(from_time), _time_bound(to_time)
                if ((lower is not None and upper is not None and lower > upper)
                        or type(limit) is not int or not 1 <= limit <= 200):
                    raise ReviewError(422, "validation_failed")
                filters = resource_type, resource_ref, action, lower, upper
                scopes = self._authority.scope_binding(db, proof, actor)
                binding = self._cursor_binding(actor, scopes, filters, limit)
                before = self._decode_cursor(binding, cursor)
            except ReviewError as rejected:
                self._authority.deny(db, actor, rejected.code)
                return rejected
            if not self._authority.permitted(db, proof, actor, "API-AU-01"):
                return ReviewError(403, "forbidden")
            rows = self._rows(db, proof, filters=filters, before=before, limit=limit + 1)
            has_more = len(rows) > limit
            items = rows[:limit]
            if not self._authority.permit_page(db, proof, actor, items):
                return ReviewError(403, "forbidden")
            return {
                "data": [_project(row) for row in items],
                "page": {
                    "has_more": has_more,
                    "next_cursor": self._encode_cursor(binding, items[-1]) if has_more else None,
                },
                # The guarded PostgreSQL profile permits only L2 synthetic tenants.
                "meta": {"privacy_level": "L2", "synthetic": True,
                         "request_id": request_id or str(uuid4())},
            }

        return self._run(proof, read)

    def get_event(self, proof, event_id):
        def read(db, actor):
            if not _event_id(event_id):
                self._authority.deny(db, actor, "not_found")
                return ReviewError(404, "not_found")
            rows = self._rows(db, proof, event_id=event_id)
            if not rows:
                self._authority.deny(db, actor, "not_found")
                return ReviewError(404, "not_found")
            row, = rows
            if not self._authority.permitted(
                    db, proof, actor, "API-AU-02", event_id=event_id, scope=row[6:9]):
                return ReviewError(404, "not_found")
            return _project(row)

        return self._run(proof, read)

    def chain_status(self, proof):
        def read(db, actor):
            if not self._authority.permitted(db, proof, actor, "API-AU-04"):
                return ReviewError(403, "forbidden")
            return _chain_status(db, actor.tenant_id)

        return self._run(proof, read)


def create_postgres_audit_service(*, open_application, authority, cursor_key):
    return AuditReadService(open_application=open_application, authority=authority,
                            cursor_key=cursor_key)
