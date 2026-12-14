"""Transactional PostgreSQL storage for the disposable L2 P-02/P-07 exercise."""

from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
from json import dumps
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row

from .program_create_http import (
    _BindingRejected, _ProgramCreateHandler, _Replay, _StorageUnavailable,
)


_LOOPBACK = "127.0.0.1"
_LOGIN = "qisha_app"
_DATABASE = "qisha_f05_03_test"
_CLUSTER = "qisha_f05_03_disposable"
_DSN_KEYS = {"host", "port", "dbname", "user", "connect_timeout"}


class _PostgresProgramStore:
    def __init__(self, connection):
        self.connection = connection

    def get_row(self, tenant, cohort, resource_id):
        if cohort:
            row = self.connection.execute("""
                SELECT id::text, program_id::text, cohort_code, lower(period)::text AS period_start,
                       upper(period)::text AS period_end, declared_versions, version
                FROM core.cohort WHERE tenant_id = %s AND id = %s
            """, (tenant, resource_id)).fetchone()
            if row is not None:
                row["declared_versions"] = [str(item) for item in row["declared_versions"]]
            return row
        row = self.connection.execute("""
            SELECT id::text, program_code, program_version, title_ar, title_en, purpose, type,
                   status, version
            FROM core.program WHERE tenant_id = %s AND id = %s
        """, (tenant, resource_id)).fetchone()
        return {name: value for name, value in row.items() if value is not None} if row else None

    def get_replay(self, replay_key, _now):
        # A lock covers the first insert as well as replays across handler instances.
        tenant, actor, operation, program_id, key_digest = replay_key
        scope = dumps((tenant, actor, operation, program_id, key_digest.hex())).encode("utf-8")
        lock = int.from_bytes(sha256(scope).digest()[:8], "big", signed=True)
        self.connection.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (lock,))
        row = self.connection.execute("""
            SELECT request_digest, resource_id::text, expires_at
            FROM core.program_create_replay
            WHERE tenant_id = %s AND actor_id = %s AND operation = %s
              AND parent_id IS NOT DISTINCT FROM %s::uuid AND key_digest = %s
        """, replay_key).fetchone()
        return _Replay(**row) if row else None

    def versions_exist(self, tenant, program_id, versions):
        if not versions:
            return True
        row = self.connection.execute("""
            SELECT version_id::text FROM core.program_declared_version
            WHERE tenant_id = %s AND program_id = %s AND version_id = ANY(%s::uuid[])
        """, (tenant, program_id, versions))
        return {item["version_id"] for item in row} == set(versions)

    def publish(self, tenant, cohort, row, event, replay_key, replay):
        if cohort:
            cursor = self.connection.execute("""
                INSERT INTO core.cohort
                    (tenant_id, id, program_id, cohort_code, period, declared_versions)
                VALUES (%s, %s, %s, %s, daterange(%s, %s, '[)'), %s)
                ON CONFLICT (tenant_id, program_id, cohort_code) DO NOTHING
            """, (tenant, row["id"], row["program_id"], row["cohort_code"],
                  row["period_start"], row["period_end"],
                  [UUID(item) for item in row["declared_versions"]]))
        else:
            cursor = self.connection.execute("""
                INSERT INTO core.program
                    (tenant_id, id, program_code, program_version, title_ar, title_en, purpose, type)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, program_code, program_version) DO NOTHING
            """, (tenant, row["id"], row["program_code"], row["program_version"], row["title_ar"],
                  row["title_en"], row.get("purpose"), row.get("type")))
        if cursor.rowcount != 1:
            return False

        receipt = self.connection.execute("""
            INSERT INTO core.program_create_replay
                (tenant_id, actor_id, operation, parent_id, key_digest, request_digest,
                 resource_id, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (*replay_key, replay.request_digest, replay.resource_id, replay.expires_at))
        audit = self.connection.execute("""
            INSERT INTO core.program_create_event
                (tenant_id, id, actor_id, actor_role, operation, event_type, resource_id,
                 occurred_at, policy_version)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (tenant, event.event_id, event.actor_id, event.actor_role, event.action,
              event.event_type, event.resource_id, event.occurred_at, event.policy_version))
        if receipt.rowcount != 1 or audit.rowcount != 1:
            raise _StorageUnavailable
        return True


def _verify_runtime(connection, port):
    row = connection.execute("""
        SELECT current_database() = %s AND current_setting('cluster_name') = %s
               AND inet_server_addr() = %s::inet AND inet_server_port() = %s
               AND session_user = %s AND current_user = session_user
               AND NOT actor.rolsuper AND NOT actor.rolbypassrls AND (
                   SELECT count(*) = 5 AND bool_and(
                       relation.relrowsecurity AND relation.relforcerowsecurity
                       AND NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER')
                   )
                   FROM pg_class AS relation JOIN pg_namespace AS ns ON ns.oid = relation.relnamespace
                   WHERE ns.nspname = 'core' AND relation.relname IN (
                       'program', 'cohort', 'program_create_replay', 'program_create_event',
                       'program_declared_version'
                   )
               ) AS trusted
        FROM pg_roles AS actor WHERE actor.rolname = session_user
    """, (_DATABASE, _CLUSTER, _LOOPBACK, port, _LOGIN)).fetchone()
    if row is None or row["trusted"] is not True:
        raise _StorageUnavailable


def create_postgres_program_create_handler(*, access, application_dsn, resolve_db_proof, clock,
                                           record_audit, replay_secret,
                                           replay_ttl=timedelta(minutes=15)):
    """Bind the disposable application login to a current M01 identity.

    The host injects the M02 access adapter. Its proof resolver receives the
    verified principal and uses a server-owned proof. The host also supplies
    the stable, private replay secret.
    Success events commit with the resource and replay receipt. M02 and HTTP
    denial events use the supplied audit callback.
    """
    settings = conninfo_to_dict(application_dsn)
    port = settings.get("port", "")
    if (settings.get("host") != _LOOPBACK or settings.get("dbname") != _DATABASE
            or settings.get("user") != _LOGIN or not port.isascii() or not port.isdecimal()
            or not 1 <= int(port) <= 65535 or int(port) == 5432 or set(settings) - _DSN_KEYS):
        raise ValueError("Expected the disposable F05-03 application connection")
    if not isinstance(replay_secret, bytes) or len(replay_secret) < 32:
        raise ValueError("A stable replay secret of at least 32 bytes is required")

    @contextmanager
    def open_store(actor):
        proof = resolve_db_proof(actor)
        if not isinstance(proof, str) or not proof:
            raise _BindingRejected
        try:
            with psycopg.connect(application_dsn, hostaddr=_LOOPBACK, row_factory=dict_row) as connection:
                connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                _verify_runtime(connection, int(port))
                try:
                    connection.execute("SELECT app.bind_session(%s)", (proof,))
                except InsufficientPrivilege:
                    raise _BindingRejected from None
                binding = connection.execute("SELECT app.current_tenant()::text AS tenant").fetchone()
                if binding["tenant"] != actor.tenant_id:
                    raise _BindingRejected
                yield _PostgresProgramStore(connection)
        except psycopg.Error:
            raise _StorageUnavailable from None

    return _ProgramCreateHandler(
        access=access, clock=clock, open_store=open_store,
        record_audit=record_audit, replay_ttl=replay_ttl, digest_key=replay_secret,
    )
