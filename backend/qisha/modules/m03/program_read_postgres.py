"""PostgreSQL reader for the F05-03 L2 program and cohort HTTP routes."""

from collections.abc import Mapping
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from .program_read_http import (
    ProgramReadUnauthenticated,
    ProgramReadUnavailable,
    _canonical_uuid,
    _COHORT_FIELDS,
    _COHORT_REQUIRED,
    _PROGRAM_FIELDS,
    _PROGRAM_REQUIRED,
    _project,
    _scope_ids,
    create_scoped_program_read_handler,
)


_DATABASE = "qisha_f05_03_test"
_CLUSTER = "qisha_f05_03_disposable"
_LOGIN = "qisha_app"
_LOOPBACK = "127.0.0.1"
_DSN_KEYS = {"host", "port", "dbname", "user", "connect_timeout", "passfile"}

_PROGRAM_COLUMNS = """
    tenant_id::text, id::text, program_code, program_version::text, title_ar, title_en, status
"""
_COHORT_COLUMNS = """
    tenant_id::text, id::text, program_id::text, cohort_code,
    to_char(lower(period), 'YYYY-MM-DD') AS period_start,
    to_char(upper(period), 'YYYY-MM-DD') AS period_end,
    (isfinite(lower(period)) AND isfinite(upper(period)) AND lower(period) >= DATE '0001-01-01'
        AND upper(period) < DATE '10000-01-01' AND lower_inc(period) AND NOT upper_inc(period))
        AS finite_period
"""


class _PostgresProgramReader:
    def __init__(self, connection, tenant, scope):
        self.connection = connection
        self.tenant_id = tenant
        self.program_ids, self.cohort_ids = (list(ids) for ids in scope)

    def program(self, resource_id):
        if resource_id is None:
            return None
        row = self.connection.execute(f"""
            SELECT {_PROGRAM_COLUMNS}
            FROM core.program
            WHERE tenant_id = %s AND id = %s::uuid AND id = ANY(%s::uuid[])
        """, (self.tenant_id, resource_id, self.program_ids)).fetchone()
        if row is not None and resource_id not in self.program_ids:
            raise ProgramReadUnavailable
        return _public_values(row, self.tenant_id, resource_id) if row is not None else None

    def cohort(self, resource_id):
        if resource_id is None:
            return None
        row = self.connection.execute(f"""
            SELECT {_COHORT_COLUMNS}
            FROM core.cohort
            WHERE tenant_id = %s AND id = %s::uuid AND id = ANY(%s::uuid[])
              AND program_id = ANY(%s::uuid[])
        """, (self.tenant_id, resource_id, self.cohort_ids, self.program_ids)).fetchone()
        if row is None:
            return None
        if resource_id not in self.cohort_ids:
            raise ProgramReadUnavailable
        projection = _public_values(row, self.tenant_id, resource_id, cohort=True)
        if projection["program_id"] not in self.program_ids:
            raise ProgramReadUnavailable
        return projection

    def program_window(self, *, status, after, size):
        rows = self.connection.execute(f"""
            SELECT {_PROGRAM_COLUMNS}
            FROM core.program
            WHERE tenant_id = %s AND id = ANY(%s::uuid[])
              AND (%s::text IS NULL OR status = %s)
              AND (%s::uuid IS NULL OR id > %s::uuid)
            ORDER BY id
            LIMIT %s
        """, (self.tenant_id, self.program_ids, status, status, after, after, size)).fetchall()
        return self._window(rows, ids=self.program_ids, after=after, size=size, status=status)

    def cohort_window(self, program_id, *, after, size):
        rows = self.connection.execute(f"""
            SELECT {_COHORT_COLUMNS}
            FROM core.cohort
            WHERE tenant_id = %s AND program_id = %s::uuid
              AND program_id = ANY(%s::uuid[]) AND id = ANY(%s::uuid[])
              AND (%s::uuid IS NULL OR id > %s::uuid)
            ORDER BY id
            LIMIT %s
        """, (self.tenant_id, program_id, self.program_ids, self.cohort_ids, after, after, size)).fetchall()
        return self._window(rows, ids=self.cohort_ids, after=after, size=size, parent=program_id)

    def _window(self, rows, *, ids, after, size, status=None, parent=None):
        if not isinstance(rows, list) or len(rows) > size:
            raise ProgramReadUnavailable
        ids = set(ids)
        projected = []
        for row in rows:
            resource_id = row.get("id") if isinstance(row, Mapping) else None
            projection = _public_values(row, self.tenant_id, resource_id, cohort=parent is not None)
            if (resource_id not in ids or (after is not None and resource_id <= after)
                    or (parent is not None and projection["program_id"] != parent)
                    or (status is not None and projection.get("status") != status)):
                raise ProgramReadUnavailable
            projected.append(projection)
            after = resource_id
        return projected


def _public_values(row, tenant, resource_id, *, cohort=False):
    if not isinstance(row, Mapping) or row.get("tenant_id") != tenant:
        raise ProgramReadUnavailable
    fields, required = (_COHORT_FIELDS, _COHORT_REQUIRED) if cohort else (_PROGRAM_FIELDS, _PROGRAM_REQUIRED)
    values = {field: row[field] for field in fields if row.get(field) is not None}
    projection = _project(values, tenant, resource_id, fields, required)
    if projection is None or (cohort and (row.get("finite_period") is not True
            or not projection.get("period_start") or not projection.get("period_end")
            or projection["period_start"] >= projection["period_end"])):
        raise ProgramReadUnavailable
    return projection


def _verify_runtime(connection, port):
    row = connection.execute("""
        SELECT current_database() = %s AND current_setting('cluster_name') = %s
               AND inet_server_addr() = %s::inet AND inet_server_port() = %s
               AND session_user = %s AND current_user = session_user
               AND current_setting('row_security') = 'on'
               AND current_setting('transaction_isolation') = 'read committed'
               AND actor.rolcanlogin AND NOT actor.rolinherit
               AND NOT actor.rolsuper AND NOT actor.rolbypassrls
               AND NOT actor.rolcreaterole AND NOT actor.rolcreatedb AND NOT actor.rolreplication AND (
                   SELECT count(*) = 2 AND bool_and(
                       relation.relrowsecurity AND relation.relforcerowsecurity
                       AND NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER')
                   )
                   FROM pg_class AS relation
                   WHERE relation.oid IN ('core.program'::regclass, 'core.cohort'::regclass)
               ) AS trusted
        FROM pg_roles AS actor
        WHERE actor.rolname = session_user
    """, (_DATABASE, _CLUSTER, _LOOPBACK, port, _LOGIN)).fetchone()
    if not isinstance(row, Mapping) or row.get("trusted") is not True:
        raise ProgramReadUnavailable


def _verify_binding(connection, tenant):
    row = connection.execute(
        "SELECT app.current_tenant() = %s::uuid AS matches", (tenant,),
    ).fetchone()
    if not isinstance(row, Mapping) or row.get("matches") is not True:
        raise ProgramReadUnavailable


def create_postgres_program_read_handler(*, sessions, application_dsn, resolve_scope, resolve_db_proof):
    """Resolve the cookie through M01 and bind an F05-03 runtime transaction.

    The server-owned scope and proof providers receive only the current M01
    identity. F05-03 checks the proof's tenant, login, expiry and revocation,
    and binds the login and tenant to one transaction. The proof contains
    no M01 actor, session or epoch binding. Identity and authorization are
    revalidated independently before reads and after transaction completion.
    These checks do not establish atomicity between M01, scope and PostgreSQL.
    """
    try:
        settings = conninfo_to_dict(application_dsn)
    except (psycopg.Error, TypeError, ValueError):
        raise ValueError("Expected the disposable F05-03 application connection.") from None
    port = settings.get("port", "")
    if (settings.get("host") != _LOOPBACK or settings.get("dbname") != _DATABASE
            or settings.get("user") != _LOGIN or not port.isascii() or not port.isdecimal()
            or not 1 <= len(port) <= 5 or not 1 <= int(port) <= 65535 or int(port) == 5432
            or set(settings) - _DSN_KEYS):
        raise ValueError("Expected the disposable F05-03 application connection.")

    def current(token):
        try:
            identity = sessions.current(token)
            if identity is None:
                return None, None
            tenant, user, role, epoch = identity.tenant_id, identity.user_id, identity.role, identity.auth_epoch
            if (not _canonical_uuid(tenant) or not isinstance(user, str) or not user
                    or not isinstance(role, str) or not role or type(epoch) is not int or epoch < 1):
                raise ValueError
            return identity, (tenant, user, role, epoch)
        except Exception:
            raise ProgramReadUnavailable from None

    def scope_for(identity):
        try:
            scope = resolve_scope(identity)
            return _scope_ids(scope.program_ids), _scope_ids(scope.cohort_ids)
        except Exception:
            raise ProgramReadUnavailable from None

    def verify_authority(token, expected_identity, expected_scope):
        identity, current_identity = current(token)
        if current_identity != expected_identity:
            raise ProgramReadUnauthenticated
        scope = scope_for(identity)
        if current(token)[1] != expected_identity:
            raise ProgramReadUnauthenticated
        if scope != expected_scope:
            raise ProgramReadUnavailable

    @contextmanager
    def open_reader(token):
        identity, identity_key = current(token)
        if identity is None:
            yield None
            return

        tenant = identity_key[0]
        scope = scope_for(identity)
        if current(token)[1] != identity_key:
            raise ProgramReadUnauthenticated
        try:
            proof = resolve_db_proof(identity)
            if type(proof) is not str or not proof or "\x00" in proof:
                raise ValueError
            proof.encode("utf-8")
        except Exception:
            raise ProgramReadUnavailable from None

        try:
            with psycopg.connect(application_dsn, hostaddr=_LOOPBACK, row_factory=dict_row,
                                 autocommit=False) as connection:
                # F05-03 creates a private binding in this same READ COMMITTED transaction.
                connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                _verify_runtime(connection, int(port))
                connection.execute("SELECT app.bind_session(%s)", (proof,))
                verify_authority(token, identity_key, scope)
                _verify_binding(connection, tenant)
                yield _PostgresProgramReader(connection, tenant, scope)
                _verify_binding(connection, tenant)
        except (psycopg.Error, OSError):
            raise ProgramReadUnavailable from None
        verify_authority(token, identity_key, scope)

    return create_scoped_program_read_handler(open_reader=open_reader)
