"""Trusted M01 bindings for the institutional staff identity registry."""

from dataclasses import dataclass

from psycopg.pq import TransactionStatus
from psycopg.rows import tuple_row


class StaffIdentityUnavailable(ValueError):
    """The transaction cannot establish verified current identity."""


@dataclass(frozen=True)
class StaffPersonBinding:
    person_id: str
    binding_id: str
    historical_person_ids: frozenset[str]


def _require_transaction(sql):
    if sql.info.transaction_status != TransactionStatus.INTRANS:
        raise StaffIdentityUnavailable("staff_identity_unavailable")


def resolve_staff_person(sql, *, tenant_id, account_id):
    """Resolve a person and verified identity history under the shared M01 fence."""
    _require_transaction(sql)
    with sql.cursor(row_factory=tuple_row) as cursor:
        fence = cursor.execute("""
            SELECT 1 FROM int001_private.authority_fence
            WHERE tenant_id = %s AND tenant_id = app.current_tenant()
              AND current_setting('transaction_isolation') = 'read committed'
            FOR SHARE
        """, (tenant_id,)).fetchone()
        if fence is None:
            raise StaffIdentityUnavailable("staff_identity_unavailable")

        binding = cursor.execute("""
            SELECT id::text, person_id::text, operation
            FROM int001_private.identity_staff_binding_event
            WHERE (tenant_id, account_id) = (%s, %s)
            ORDER BY revision DESC LIMIT 1
        """, (tenant_id, account_id)).fetchone()
        if binding is None or binding[2] == "revoke":
            raise StaffIdentityUnavailable("staff_identity_unavailable")
        history = cursor.execute("""
            SELECT person_id::text FROM int001_private.identity_staff_persons(%s, %s)
        """, (tenant_id, account_id)).fetchall()
    person_id = binding[1]
    people = frozenset(row[0] for row in history)
    if person_id not in people:
        raise StaffIdentityUnavailable("staff_identity_unavailable")
    return StaffPersonBinding(person_id, binding[0], people)


def request_staff_identity(sql, *, session_proof, csrf_proof, account_id, person_id,
                           operation, expected_binding_id, evidence_sha256):
    """Record an attributed proposal using the trusted same-origin M01 proofs."""
    _require_transaction(sql)
    with sql.cursor(row_factory=tuple_row) as cursor:
        request_id, = cursor.execute("""
            SELECT int001_private.request_staff_identity(%s, %s, %s, %s, %s, %s, %s)::text
        """, (session_proof, csrf_proof, account_id, person_id, operation,
              expected_binding_id, evidence_sha256)).fetchone()
    if request_id is None:
        raise StaffIdentityUnavailable("staff_identity_unavailable")
    return request_id


def approve_staff_identity(sql, *, session_proof, csrf_proof, request_id):
    """Apply a proposed change with current evidence and separate human authority."""
    _require_transaction(sql)
    with sql.cursor(row_factory=tuple_row) as cursor:
        binding_id, = cursor.execute("""
            SELECT int001_private.approve_staff_identity(%s, %s, %s)::text
        """, (session_proof, csrf_proof, request_id)).fetchone()
    if binding_id is None:
        raise StaffIdentityUnavailable("staff_identity_unavailable")
    return binding_id
