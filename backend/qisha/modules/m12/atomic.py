"""Own the SQLite transaction for one protected physical attempt."""

from sqlite3 import Connection
from typing import Callable

from .contracts import AuditOutcome, _token


def run_audited(
    *,
    connection: Connection,
    tenant_id: str,
    actor_id: str,
    logical_key: str,
    physical_attempt_id: str,
    authorize: Callable[[], bool],
    mutate: Callable[[Connection], object],
    append_success: Callable[[Connection, dict], None],
    append_denial: Callable[[dict], None],
    report_gap: Callable[[dict], None],
) -> dict:
    """Run one attempt with trusted adapters and server-issued opaque references.

    Authorization is an affirmative boolean from the existing policy. The
    caller supplies a fresh physical attempt ID and binds any business replay
    to its original scope before invoking its mutation. The primary connection
    is exclusively owned for this call and must start outside a transaction.
    Primary callbacks may use it for SQL but must leave transaction control
    to this function. The denial port must durably append or raise.
    """
    event = {
        "tenant_id": tenant_id,
        "actor_id": actor_id,
        "logical_key": logical_key,
        "physical_attempt_id": physical_attempt_id,
    }
    if any(not _token(value) for value in event.values()):
        raise ValueError("Audit context requires opaque reference tokens")
    if connection.in_transaction:
        raise ValueError("An idle primary connection is required")

    def gap():
        result = {**event, "outcome": AuditOutcome.DENIED.value, "code": "audit_gap"}
        try:
            report_gap(result.copy())
        except Exception:
            # The caller still receives the gap when its reporting port is down.
            pass
        return result

    reason = "operation_unavailable"
    try:
        connection.execute("BEGIN IMMEDIATE")
        reason = "authorization_unavailable"
        if authorize() is True:
            reason = "operation_unavailable"
            mutate(connection)
            reason = "audit_unavailable"
            success = {**event, "outcome": AuditOutcome.SUCCEEDED.value}
            append_success(connection, success.copy())
            connection.execute("COMMIT")
            return success
        reason = "authorization_denied"
    except BaseException as error:
        try:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
        except Exception:
            # Release an unusable connection before calling any independent port.
            try:
                connection.close()
            except Exception:
                pass
            result = gap()
            if isinstance(error, Exception):
                return result
            raise
        if not isinstance(error, Exception):
            raise
    else:
        try:
            connection.execute("ROLLBACK")
        except Exception:
            try:
                connection.close()
            except Exception:
                pass
            return gap()

    denial = {**event, "outcome": AuditOutcome.DENIED.value, "reason_code": reason}
    try:
        append_denial(denial.copy())
    except Exception:
        return gap()
    return denial
