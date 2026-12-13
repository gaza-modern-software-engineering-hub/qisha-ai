"""PostgreSQL reader for the F05-03 L2 program and cohort HTTP routes."""

from contextlib import contextmanager
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row

from .program_read_http import ProgramReadUnavailable, create_scoped_program_read_handler


_DATABASE = "qisha_f05_03_test"
_CLUSTER = "qisha_f05_03_disposable"
_LOGIN = "qisha_app"
_LOOPBACK = "127.0.0.1"
_DSN_KEYS = {"host", "port", "dbname", "user", "connect_timeout", "passfile"}

_PROGRAM_FIELDS = """
    id::text, program_code, program_version::text,
    coalesce(title_ar, program_code) AS title_ar, coalesce(title_en, program_code) AS title_en,
    status
"""
_COHORT_FIELDS = """
    id::text, program_id::text, cohort_code,
    lower(period)::text AS period_start, upper(period)::text AS period_end
"""


class _PostgresProgramReader:
    def __init__(self, connection, tenant, scope):
        self.connection = connection
        self.tenant = tenant
        self.tenant_id = str(tenant)
        self.program_ids = [UUID(str(item)) for item in scope.program_ids] if scope is not None else []
        self.cohort_ids = [UUID(str(item)) for item in scope.cohort_ids] if scope is not None else []

    def program(self, resource_id):
        if resource_id is None:
            return None
        row = self.connection.execute(f"""
            SELECT {_PROGRAM_FIELDS}
            FROM core.program
            WHERE tenant_id = %s AND id = %s::uuid AND id = ANY(%s::uuid[])
        """, (self.tenant, resource_id, self.program_ids)).fetchone()
        return _public_values(row) if row is not None else None

    def cohort(self, resource_id):
        if resource_id is None:
            return None
        row = self.connection.execute(f"""
            SELECT {_COHORT_FIELDS}
            FROM core.cohort
            WHERE tenant_id = %s AND id = %s::uuid AND id = ANY(%s::uuid[])
              AND program_id = ANY(%s::uuid[])
        """, (self.tenant, resource_id, self.cohort_ids, self.program_ids)).fetchone()
        return _public_values(row) if row is not None else None

    def program_window(self, *, status, after, size):
        rows = self.connection.execute(f"""
            SELECT {_PROGRAM_FIELDS}
            FROM core.program
            WHERE tenant_id = %s AND id = ANY(%s::uuid[])
              AND (%s::text IS NULL OR status = %s)
              AND (%s::uuid IS NULL OR id > %s::uuid)
            ORDER BY id
            LIMIT %s
        """, (self.tenant, self.program_ids, status, status, after, after, size)).fetchall()
        return [_public_values(row) for row in rows]

    def cohort_window(self, program_id, *, after, size):
        rows = self.connection.execute(f"""
            SELECT {_COHORT_FIELDS}
            FROM core.cohort
            WHERE tenant_id = %s AND program_id = %s::uuid
              AND program_id = ANY(%s::uuid[]) AND id = ANY(%s::uuid[])
              AND (%s::uuid IS NULL OR id > %s::uuid)
            ORDER BY id
            LIMIT %s
        """, (self.tenant, program_id, self.program_ids, self.cohort_ids, after, after, size)).fetchall()
        return [_public_values(row) for row in rows]


def _public_values(row):
    # The public contract represents absent optional fields by omission.
    return {field: value for field, value in row.items() if value is not None}


def _verify_runtime(connection, port):
    row = connection.execute("""
        SELECT current_database() = %s AND current_setting('cluster_name') = %s
               AND inet_server_addr() = %s::inet AND inet_server_port() = %s
               AND session_user = %s AND current_user = session_user
               AND NOT actor.rolsuper AND NOT actor.rolbypassrls AND (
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
    if not row or row["trusted"] is not True:
        raise ProgramReadUnavailable


def create_postgres_program_read_handler(*, sessions, application_dsn, resolve_scope, resolve_db_proof):
    """Resolve the cookie through M01 and bind an F05-03 runtime transaction.

    The server-owned scope and proof providers receive only the current M01
    identity. A proof must bind the same tenant as that identity. Each request
    gets its own connection and checks current authority before querying.
    """
    settings = conninfo_to_dict(application_dsn)
    port = settings.get("port", "")
    if (settings.get("host") != _LOOPBACK or settings.get("dbname") != _DATABASE
            or settings.get("user") != _LOGIN or not port.isascii() or not port.isdecimal()
            or not 1 <= int(port) <= 65535 or int(port) == 5432 or set(settings) - _DSN_KEYS):
        raise ValueError("Expected the disposable F05-03 application connection.")

    @contextmanager
    def open_reader(token):
        identity = sessions.current(token)
        if identity is None:
            yield None
            return

        tenant = UUID(identity.tenant_id)
        scope = resolve_scope(identity)
        proof = resolve_db_proof(identity)
        if not proof:
            yield None
            return

        try:
            with psycopg.connect(application_dsn, hostaddr=_LOOPBACK, row_factory=dict_row) as connection:
                # F05-03 creates a private binding in this same READ COMMITTED transaction.
                connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                _verify_runtime(connection, int(port))
                try:
                    connection.execute("SELECT app.bind_session(%s)", (proof,))
                except InsufficientPrivilege:
                    connection.rollback()
                    yield None
                    return
                binding = connection.execute(
                    "SELECT app.current_tenant() = %s AS matches", (tenant,),
                ).fetchone()
                if binding["matches"] is not True:
                    connection.rollback()
                    yield None
                    return
                yield _PostgresProgramReader(connection, tenant, scope)
        except psycopg.Error:
            raise ProgramReadUnavailable from None

    return create_scoped_program_read_handler(open_reader=open_reader)
