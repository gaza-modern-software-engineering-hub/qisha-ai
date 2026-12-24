"""Own the SQLite transaction for one protected physical attempt."""

import sqlite3
from concurrent.futures import CancelledError
from contextlib import ExitStack, closing, contextmanager
from typing import Callable

from .contracts import AuditOutcome, _token


DENIAL_REASONS = frozenset({
    "authorization_denied", "authorization_unavailable",
    "operation_unavailable", "audit_unavailable",
})


class _StatementResult:
    """Expose query results without a cursor's connection or execution methods."""

    def __init__(self, cursor):
        self._cursor = cursor

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._cursor)

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def rowcount(self):
        return self._cursor.rowcount


class _AttemptSQL:
    """A callback-scoped SQL interface on the owner's current transaction."""

    def __init__(self, connection):
        self._connection = connection
        self._cursors = ExitStack()
        self._executing = False

    @property
    def in_transaction(self):
        return self._connection is not None and self._connection.in_transaction

    def _execute(self, method, sql, parameters):
        # SQLite can automatically roll back on a write error. Even if the
        # callback catches that error, its next statement must not autocommit.
        if not self.in_transaction:
            raise sqlite3.OperationalError("audit_transaction_inactive")
        if self._executing:
            raise sqlite3.OperationalError("audit_sql_reentrant")
        # A parameter iterator or binder can run Python inside execute. It
        # must not end the transaction underneath the outer SQLite statement.
        self._executing = True
        try:
            cursor = getattr(self._connection, method)(sql, parameters)
        finally:
            self._executing = False
        return _StatementResult(self._cursors.enter_context(closing(cursor)))

    def execute(self, sql, parameters=()):
        return self._execute("execute", sql, parameters)

    def executemany(self, sql, parameters):
        return self._execute("executemany", sql, parameters)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._connection = None
        self._cursors.close()


@contextmanager
def _guard_transactions(connection):
    def authorize_sql(action, *_):
        if action in (sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT,
                      sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    connection.set_authorizer(authorize_sql)
    try:
        yield
    finally:
        connection.set_authorizer(None)


def run_audited(
    *,
    connection: sqlite3.Connection,
    tenant_id: str,
    actor_id: str,
    logical_key: str,
    physical_attempt_id: str,
    authorize: Callable[[], bool],
    mutate: Callable[[_AttemptSQL], object],
    append_success: Callable[[_AttemptSQL, dict], None],
    append_denial: Callable[[dict], None],
    report_gap: Callable[[dict], None],
) -> dict:
    """Run one attempt with trusted adapters and server-issued opaque references.

    Authorization is an affirmative boolean from the existing policy. The
    caller supplies a fresh physical attempt ID and binds any business replay
    to its original scope before invoking its mutation. The primary connection
    is dedicated, idle and has no caller-installed SQLite authorizer. Mutation
    and success adapters use the scoped execute/executemany interface and can
    read its query results during the call. Authorization returns a decision
    only. Adapters must confine effects to this SQL interface and primary store.
    The guard is for trusted adapters. Arbitrary Python, reentrant SQL functions
    and use of a captured connection are outside that guarantee.

    The success port must append or raise. The denial port must durably append
    or raise. If the gap reporter fails, the caller still receives the
    sanitized audit_gap result but no durable gap record is guaranteed.
    Cancellation and process-control exceptions propagate after cleanup.
    An interruption may leave an unrecorded attempt or an already committed
    effect that the caller can reconcile by its scoped logical key.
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
        except CancelledError:
            raise
        except Exception:
            # The caller still receives the gap when its reporting port is down.
            pass
        return result

    reason = "operation_unavailable"
    interruption = None
    commit_started = False
    try:
        connection.execute("BEGIN IMMEDIATE")
        with _guard_transactions(connection), _AttemptSQL(connection) as sql:
            reason = "authorization_unavailable"
            permitted = authorize() is True
            if permitted:
                reason = "operation_unavailable"
                mutate(sql)
                if not sql.in_transaction:
                    raise sqlite3.OperationalError("audit_transaction_inactive")
                reason = "audit_unavailable"
                success = {**event, "outcome": AuditOutcome.SUCCEEDED.value}
                append_success(sql, success.copy())
        if permitted:
            commit_started = True
            connection.execute("COMMIT")
            return success
        reason = "authorization_denied"
    except BaseException as error:
        if isinstance(error, CancelledError) or not isinstance(error, Exception):
            interruption = error

    try:
        transaction_active = connection.in_transaction
        if transaction_active:
            connection.execute("ROLLBACK")
    except Exception as cleanup_error:
        # Release an unusable connection before calling any independent port.
        try:
            connection.close()
        except Exception:
            pass
        if interruption is None:
            if isinstance(cleanup_error, CancelledError):
                raise
            return gap()

    if interruption is not None:
        raise interruption
    if commit_started and not transaction_active:
        # A completed COMMIT may have lost its acknowledgment. Report the
        # gap outside rollback handling so reporter cancellation propagates.
        return gap()

    denial = {**event, "outcome": AuditOutcome.DENIED.value, "reason_code": reason}
    try:
        append_denial(denial.copy())
    except CancelledError:
        raise
    except Exception:
        return gap()
    return denial
