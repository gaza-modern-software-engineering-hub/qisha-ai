"""Resolve the M01 principal on the caller's bound PostgreSQL transaction."""

from contextlib import contextmanager
from dataclasses import dataclass

from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus
from psycopg.rows import tuple_row

from .contracts import Role
from .session import _referer_origin


@dataclass(frozen=True)
class PostgresSessionAuthority:
    tenant_id: str
    user_id: str
    session_id: str
    auth_epoch: int
    role: Role
    program_id: str | None
    cohort_id: str | None
    group_id: str | None
    fresh_step_up: bool
    bindings: tuple = ()

    def covers(self, scope):
        return any(all(bound is None or bound == actual for bound, actual in zip(binding, scope))
                   for _, binding in self.bindings)


def lock_current_session(sql, session_proof):
    """Hold the current tenant's authority fence on an existing transaction."""
    if sql.autocommit and sql.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("An explicit PostgreSQL transaction is required")
    with sql.cursor(row_factory=tuple_row) as cursor:
        row = cursor.execute("SELECT * FROM app.lock_int001_session(%s)", (session_proof,)).fetchone()
    if row is None:
        return None
    tenant, user, session, epoch, role, program, cohort, group, fresh_step_up = row
    with sql.cursor(row_factory=tuple_row) as cursor:
        rows = cursor.execute("SELECT * FROM app.int001_session_bindings(%s)", (session_proof,)).fetchall()
    bindings = tuple((str(identifier), tuple(str(value) if value else None for value in scope))
                     for identifier, *scope in rows)
    return PostgresSessionAuthority(str(tenant), str(user), str(session), epoch, Role(role),
                                    str(program) if program else None,
                                    str(cohort) if cohort else None,
                                    str(group) if group else None, fresh_step_up, bindings)


def trusted_csrf_proof(headers, session_policy):
    """Pass the synchronizer token to M01 only from the allowed browser context."""
    origin = headers.get("origin")
    if origin is None and session_policy.allow_referer_fallback:
        origin = _referer_origin(headers.get("referer"))
    if (origin in session_policy.allowed_origins
            and headers.get("sec-fetch-site") in (None, "same-origin", "none")):
        return headers.get("x-csrf-token")
    return None


def checked_transaction_factory(open_transaction, application_dsn, expected_login):
    """Reject a participating store connected to a different profile database."""
    settings = conninfo_to_dict(application_dsn)
    if settings.get("host") != "127.0.0.1" or settings.get("dbname") != "qisha_f05_03_test":
        raise ValueError("Expected the disposable F05-03 loopback profile")
    port = int(settings["port"])

    @contextmanager
    def checked(*args):
        with open_transaction(*args) as sql:
            with sql.cursor(row_factory=tuple_row) as cursor:
                verified = cursor.execute("""
                    SELECT current_database() = 'qisha_f05_03_test'
                       AND current_setting('cluster_name') = 'qisha_f05_03_disposable'
                       AND inet_server_addr() = '127.0.0.1'::inet AND inet_server_port() = %s
                       AND session_user = %s AND current_user = session_user AND NOT role.rolsuper
                       AND NOT role.rolbypassrls AND NOT role.rolcreaterole AND NOT role.rolinherit
                       AND current_setting('row_security') = 'on'
                       AND current_setting('transaction_isolation') = 'read committed'
                    FROM pg_roles AS role WHERE role.rolname = session_user
                """, (port, expected_login)).fetchone()
            if verified != (True,):
                raise OSError("The authority transaction is outside the configured PostgreSQL profile")
            yield sql

    return checked


def current_step_up_deadline(sql, authority):
    """Read the current step-up expiry from the already fenced M01 session."""
    with sql.cursor(row_factory=tuple_row) as cursor:
        row = cursor.execute("""
            SELECT step_up_expires_at FROM core.session
            WHERE (tenant_id, id, user_id, auth_epoch) = (%s, %s, %s, %s)
              AND revoked_at IS NULL
        """, (authority.tenant_id, authority.session_id, authority.user_id, authority.auth_epoch)).fetchone()
    return row[0] if row else None