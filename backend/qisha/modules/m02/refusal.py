"""Keep the audit of a refused command after its domain writes roll back."""

import logging
from uuid import uuid4

from psycopg import Error as DatabaseError
from psycopg.errors import InsufficientPrivilege

from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event

from .policy import POLICY_VERSION
from .postgres_authority import current_session

_log = logging.getLogger(__name__)


class Attempt:
    """The identifiers a command has resolved for this caller, for its denial audit."""

    resource_id = None
    reference = None


def run_audited(connect, credentials, command, *, refused, resource_type, action, unavailable,
                record_event=None):
    """Commit command(sql, attempt), or commit one denial in place of its writes and raise.

    connect supplies this command's own tenant-bound transaction, which must
    commit on a clean exit. A refusal whose denial cannot be stored is reported
    as unavailable. refused is the caller's exception type, built from a status
    and a code. A storage guard that refuses permission is a refusal too, audited as
    storage_refused. The denial names only what the command stored on the attempt after
    it resolved the row, and a not_found denial names nothing.
    """
    record_event = record_event or append_postgres_event
    refusal, attempt = None, Attempt()
    try:
        with connect(credentials) as sql:
            try:
                with sql.transaction():
                    return command(sql, attempt)
            except refused as error:
                refusal = error
            except InsufficientPrivilege as error:
                # A guard raises its refusal itself. The server's own refusal means a missing grant or
                # policy, which is a fault of the deployment and not of the caller.
                if error.diag.source_function != "exec_stmt_raise":
                    _log.error("qisha.storage.permission_fault resource=%s action=%s", resource_type, action)
                refusal = refused(403, "forbidden")
                refusal.reason = "storage_refused"
            known = refusal.status != 404
            _append_denial(sql, credentials, refusal, record_event, resource_type, action,
                           attempt.resource_id if known else None, attempt.reference if known else None)
    except (DatabaseError, OSError):
        if refusal is not None and refusal.status == 503:
            raise refusal from None
        raise refused(503, unavailable) from None
    raise refusal from None


def _append_denial(sql, credentials, refusal, record_event, resource_type, action, resource_id, reference):
    reason = getattr(refusal, "reason", refusal.code)
    try:
        # The rollback released the session lock, so resolve the actor again.
        proof = credentials.get("session_proof")
        actor = current_session(sql, proof) if isinstance(proof, str) else None
        tenant, now = sql.execute("SELECT app.current_tenant()::text, clock_timestamp()").fetchone()
        with sql.transaction():
            stored = record_event(sql, AuditEvent(
                event_id=str(uuid4()), occurred_at=now, event_type="access.denied", tenant_id=tenant,
                actor_id=actor.user_id if actor else None, actor_role=actor.role.value if actor else None,
                resource_type=resource_type, resource_id=resource_id, action=action,
                outcome=AuditOutcome.DENIED, reason_code=reason,
                policy_version=POLICY_VERSION, reference=reference,
                before_reference=None, after_reference=None,
                coi_result="conflict" if reason == "separation_of_duties" else None,
            ))
    except Exception:
        raise OSError("The denial audit is unavailable") from None
    if stored is not True:
        raise OSError("The denial audit is unavailable")
