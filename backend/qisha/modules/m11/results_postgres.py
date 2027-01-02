"""Canonical persisted measurement source for R13 result composition.

Private source only. Public release requires the actual M11 joint-history
ledger transaction; this module grants no disclosure permission.
"""
import logging
from uuid import uuid4

from psycopg.rows import tuple_row

from qisha.modules.m02.ports import (
    postgres_current_session, read_postgres_aggregate_inputs,
)
from qisha.modules.m06.ports import verify_persisted_result
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event


_log = logging.getLogger(__name__)


def record_refusal(sql, session_proof, *, resource="R13", action="R", reason="aggregate_unavailable",
                   resource_id=None, policy_version=None):
    """Record the outcome of an authorized request that released nothing."""
    actor = postgres_current_session(sql, session_proof)
    if actor is None:
        raise OSError("result_audit_unavailable")
    with sql.cursor(row_factory=tuple_row) as cursor:
        now = cursor.execute("SELECT clock_timestamp()").fetchone()[0]
    event = AuditEvent(
        event_id=str(uuid4()), occurred_at=now,
        event_type="access.decision",
        tenant_id=actor.tenant_id, actor_id=actor.user_id,
        actor_role=actor.role.value, resource_type=resource, resource_id=resource_id,
        action=action, outcome=AuditOutcome.DENIED,
        reason_code=reason, policy_version=policy_version,
        reference=None, before_reference=None, after_reference=None,
        coi_result=None)
    if not append_postgres_event(sql, event):
        raise OSError("result_audit_unavailable")


class PersistedResultSource:
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    @staticmethod
    def current_in_transaction(sql, session_proof, request):
        """Return (result, row), or None when the source is unavailable.

        Source locks are held until the caller's transaction ends. The caller
        must commit before denying: raising inside the transaction would roll
        back the SQL access or denial audit event.
        """
        rows = read_postgres_aggregate_inputs(sql, session_proof, [request])
        try:
            result = verify_persisted_result(request, rows)
        except Exception as error:
            if not isinstance(error, (PermissionError, ValueError, TypeError, KeyError)):
                # Type name only: the message may carry evidence values.
                _log.error("result_verification_fault type=%s", type(error).__name__)
            # Verification is pure Python over fetched rows, so the
            # transaction is still usable. A NULL row is the SQL denial
            # sentinel, whose audit event already exists.
            if not any(row[0] is None for row in rows):
                record_refusal(sql, session_proof)
            return None
        return result, rows[0]

    def current(self, session_proof, *, scope, run_id):
        request = dict(scope, run_id=run_id)
        with self._open(session_proof) as sql:
            found = self.current_in_transaction(sql, session_proof, request)
        if found is None:
            raise PermissionError("aggregate_unavailable")
        return found[0]
