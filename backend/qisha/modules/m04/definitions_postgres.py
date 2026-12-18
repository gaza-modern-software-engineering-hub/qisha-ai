"""Disposable L2 PostgreSQL persistence for M04 skill definitions."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
from hashlib import sha256
from json import loads

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import ExclusionViolation, InsufficientPrivilege
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from qisha.modules.m02.ports import create_skill_definition_access

from .definitions_http import (
    _DefinitionsHandler, _StoreForbidden, _StoreUnavailable,
)
from .skill_definition import Skill, canonical


_DATABASE = "qisha_f05_03_test"
_LOGIN = "qisha_app"
_LOOPBACK = "127.0.0.1"
_DSN_KEYS = {"host", "port", "dbname", "user", "connect_timeout"}


def _skill(row):
    if row is None:
        return None
    content = row["content_canonical"]
    parsed = loads(content)
    if canonical(parsed).decode("utf-8") != content or parsed != row["content"]:
        raise _StoreUnavailable
    return Skill(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        scope=(str(row["program_id"]),
               str(row["cohort_id"]) if row["cohort_id"] is not None else None,
               str(row["group_id"]) if row["group_id"] is not None else None),
        kind=row["kind"],
        supersedes_id=str(row["supersedes_id"]) if row["supersedes_id"] else None,
        code=row["code"],
        namespace=row["namespace"],
        def_version=row["def_version"],
        content=content,
        drafted_by=str(row["drafted_by"]),
        version=row["version"],
        status=row["status"],
        content_sha256=row["content_sha256"],
        approved_by=str(row["approved_by"]) if row["approved_by"] is not None else None,
    )


class _PostgresDefinitionStore:
    def __init__(self, *, dsn, port, resolve_db_proof):
        self._access = None
        self._dsn = dsn
        self._port = port
        self._resolve_db_proof = resolve_db_proof
        self._connection = ContextVar("m04_definition_connection", default=None)

    def bind_access(self, access):
        if self._access is not None:
            raise ValueError("Definition store access may only be bound once")
        self._access = access

    def _active(self):
        connection = self._connection.get()
        if connection is None or connection.info.transaction_status != TransactionStatus.INTRANS:
            raise _StoreUnavailable
        return connection

    @staticmethod
    def _verify_runtime(connection, port):
        row = connection.execute("""
            SELECT current_database() = %s
                   AND current_setting('cluster_name') = 'qisha_f05_03_disposable'
                   AND inet_server_addr() = %s::inet
                   AND inet_server_port() = %s
                   AND session_user = %s AND current_user = session_user
                   AND current_setting('row_security') = 'on'
                   AND actor.rolcanlogin AND NOT actor.rolinherit
                   AND NOT (actor.rolsuper OR actor.rolbypassrls OR actor.rolcreaterole
                            OR actor.rolcreatedb OR actor.rolreplication)
                   AND NOT EXISTS (
                       SELECT 1 FROM pg_auth_members WHERE member = actor.oid
                   )
                   AND (
                       SELECT count(*) = 4 AND bool_and(
                           relation.relrowsecurity AND relation.relforcerowsecurity
                           AND NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER')
                           AND NOT has_table_privilege(actor.oid, relation.oid, 'DELETE, TRUNCATE')
                       )
                       FROM pg_class AS relation
                       JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
                       WHERE (namespace.nspname, relation.relname) IN (
                           ('defs', 'skill_version'), ('defs', 'definition_approval'),
                           ('defs', 'definition_replay'), ('audit', 'audit_event')
                       )
                   ) AS trusted
            FROM pg_roles AS actor WHERE actor.rolname = session_user
        """, (_DATABASE, _LOOPBACK, port, _LOGIN)).fetchone()
        if row is None or row["trusted"] is not True:
            raise _StoreUnavailable

    @staticmethod
    def _verify_binding(connection, actor):
        row = connection.execute(
            """SELECT app.current_tenant() = %s::uuid
                      AND app.lock_definition_actor(%s, %s, %s, %s) AS matches""",
            (actor.tenant_id, actor.user_id, actor.active_role.value, actor.auth_epoch,
             sha256(actor.session_id.encode()).digest()),
        ).fetchone()
        if row is None or row["matches"] is not True:
            raise _StoreForbidden

    @contextmanager
    def request(self, actor):
        binding = self._resolve_db_proof(actor)
        if type(binding) is not tuple or len(binding) != 2 or binding[0] != actor:
            raise _StoreForbidden
        proof = binding[1]
        if type(proof) is not str or not proof or "\x00" in proof or len(proof) > 256:
            raise _StoreForbidden
        try:
            with closing(psycopg.connect(
                self._dsn,
                hostaddr=_LOOPBACK,
                row_factory=dict_row,
                autocommit=True,
            )) as connection, connection.transaction():
                connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                self._verify_runtime(connection, self._port)
                try:
                    connection.execute("SELECT app.bind_session(%s)", (proof,))
                except InsufficientPrivilege:
                    raise _StoreForbidden from None
                self._verify_binding(connection, actor)
                token = self._connection.set(connection)
                try:
                    # Order reads of linked approvals and retirements across service instances.
                    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4))",
                                       (actor.tenant_id,))
                    yield
                    if not self._access.current(actor) or self._resolve_db_proof(actor) != binding:
                        raise _StoreForbidden
                    self._verify_binding(connection, actor)
                finally:
                    self._connection.reset(token)
        except (_StoreForbidden, _StoreUnavailable):
            raise
        except psycopg.Error:
            raise _StoreUnavailable from None

    def append_audit(self, event):
        connection = self._active()
        result = connection.execute("""
            INSERT INTO audit.audit_event (
                tenant_id, id, occurred_at, event_type, actor_id, actor_role,
                resource_type, resource_id, action, outcome, reason_code,
                policy_version, reference, before_reference, after_reference,
                coi_result, versions
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
        """, (
            event.tenant_id, event.event_id, event.occurred_at, event.event_type,
            event.actor_id, event.actor_role, event.resource_type, event.resource_id,
            event.action, event.outcome.value, event.reason_code, event.policy_version,
            event.reference, event.before_reference, event.after_reference,
            event.coi_result, list(event.versions),
        ))
        return result.rowcount == 1

    def rows(self, tenant, kind):
        rows = self._active().execute(
            "SELECT * FROM defs.skill_version WHERE tenant_id = %s AND kind = %s",
            (tenant, kind),
        )
        return [_skill(row) for row in rows]

    def get(self, tenant_id, skill_id):
        row = self._active().execute("""
            SELECT kind, supersedes_id, tenant_id, id, program_id, cohort_id, group_id, namespace,
                   code, def_version, status, content, content_canonical,
                   content_sha256, drafted_by, approved_by, version
            FROM defs.skill_version
            WHERE tenant_id = %s AND id = %s
        """, (tenant_id, skill_id)).fetchone()
        return _skill(row)

    def replay(self, key, now):
        tenant_id, actor_id, auth_epoch, operation, idempotency_key = key
        # Serialize identical requests across processes before taking a read snapshot.
        lock_id = int.from_bytes(sha256(repr(key).encode()).digest()[:8], "big", signed=True)
        self._active().execute("SELECT pg_advisory_xact_lock(%s::bigint)", (lock_id,))
        row = self._active().execute("""
            SELECT request_digest, resource_id, expires_at
            FROM defs.definition_replay
            WHERE tenant_id = %s AND actor_id = %s AND auth_epoch = %s
              AND operation = %s AND key_digest = %s
            ORDER BY expires_at DESC LIMIT 1
        """, (
            tenant_id, actor_id, auth_epoch, operation,
            sha256(idempotency_key.encode("ascii")).digest(),
        )).fetchone()
        if row is None or row["expires_at"] <= now:
            return None
        return row["request_digest"].hex(), str(row["resource_id"]), row["expires_at"]

    def has_natural_key(self, key):
        tenant_id, kind, scope, namespace, code, def_version = key
        program_id, cohort_id, group_id = scope
        return self._active().execute("""
            SELECT 1 FROM defs.skill_version
            WHERE tenant_id = %s AND program_id = %s
              AND cohort_id IS NOT DISTINCT FROM %s::uuid
              AND group_id IS NOT DISTINCT FROM %s::uuid
              AND kind = %s AND namespace = %s AND code = %s AND def_version = %s
        """, (
            tenant_id, program_id, cohort_id, group_id, kind, namespace, code, def_version,
        )).fetchone() is not None

    def _lock_parent(self, skill):
        program, cohort, _ = skill.scope
        if cohort is not None and not self._active().execute("""
            SELECT 1 FROM core.cohort
            WHERE tenant_id=%s AND program_id=%s AND id=%s FOR SHARE
        """, (skill.tenant_id, program, cohort)).fetchone():
            raise _StoreForbidden

    def create(self, skill, natural_key, replay_key, request_digest, expires_at, event, append_audit):
        connection = self._active()
        self._lock_parent(skill)
        program_id, cohort_id, group_id = skill.scope
        connection.execute("SAVEPOINT skill_definition_create")
        inserted = connection.execute("""
            INSERT INTO defs.skill_version (
                tenant_id, id, program_id, cohort_id, group_id, namespace,
                code, def_version, status, content, content_canonical,
                content_sha256, drafted_by, approved_by, version, kind, supersedes_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s, NULL, %s, NULL, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING id
        """, (
            skill.tenant_id, skill.id, program_id, cohort_id, group_id,
            skill.namespace, skill.code, skill.def_version,
            Jsonb(loads(skill.content)), skill.content,
            skill.drafted_by, skill.version, skill.kind, skill.supersedes_id,
        )).fetchone()
        if inserted is None:
            connection.execute("ROLLBACK TO SAVEPOINT skill_definition_create")
            connection.execute("RELEASE SAVEPOINT skill_definition_create")
            return "conflict"

        tenant_id, actor_id, auth_epoch, operation, idempotency_key = replay_key
        receipt = connection.execute("""
            INSERT INTO defs.definition_replay (
                tenant_id, actor_id, auth_epoch, operation, key_digest,
                request_digest, resource_id, expires_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING resource_id
        """, (
            tenant_id, actor_id, auth_epoch, operation,
            sha256(idempotency_key.encode("ascii")).digest(),
            bytes.fromhex(request_digest), skill.id, expires_at,
        )).fetchone()
        if receipt is None:
            connection.execute("ROLLBACK TO SAVEPOINT skill_definition_create")
            connection.execute("RELEASE SAVEPOINT skill_definition_create")
            return "conflict"
        if not append_audit(event):
            connection.execute("ROLLBACK TO SAVEPOINT skill_definition_create")
            connection.execute("RELEASE SAVEPOINT skill_definition_create")
            return "unavailable"
        connection.execute("RELEASE SAVEPOINT skill_definition_create")
        return "saved"

    def update(self, previous, updated, event, append_audit):
        connection = self._active()
        self._lock_parent(updated)
        program_id, cohort_id, group_id = updated.scope
        connection.execute("SAVEPOINT skill_definition_update")
        try:
            changed = connection.execute("""
                UPDATE defs.skill_version
                SET program_id = %s, cohort_id = %s, group_id = %s,
                    namespace = %s, code = %s, def_version = %s, status = %s,
                    content = %s, content_canonical = %s, content_sha256 = %s,
                    drafted_by = %s, approved_by = %s, version = %s
                WHERE tenant_id = %s AND id = %s AND version = %s AND status = %s
                RETURNING id
            """, (
                program_id, cohort_id, group_id, updated.namespace, updated.code,
                updated.def_version, updated.status, Jsonb(loads(updated.content)),
                updated.content, updated.content_sha256, updated.drafted_by,
                updated.approved_by, updated.version, previous.tenant_id, previous.id,
                previous.version, previous.status,
            )).fetchone()
        except ExclusionViolation:
            connection.execute("ROLLBACK TO SAVEPOINT skill_definition_update")
            connection.execute("RELEASE SAVEPOINT skill_definition_update")
            return "overlap"
        if changed is None:
            connection.execute("ROLLBACK TO SAVEPOINT skill_definition_update")
            connection.execute("RELEASE SAVEPOINT skill_definition_update")
            return "conflict"
        if not append_audit(event):
            connection.execute("ROLLBACK TO SAVEPOINT skill_definition_update")
            connection.execute("RELEASE SAVEPOINT skill_definition_update")
            return "unavailable"
        if updated.status == "approved":
            connection.execute("""
                INSERT INTO defs.definition_approval (
                    tenant_id, artifact_type, artifact_id, content_sha256,
                    drafted_by, approved_by, audit_ref
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (
                updated.tenant_id, updated.kind, updated.id, updated.content_sha256,
                updated.drafted_by, updated.approved_by, event.event_id,
            ))
        connection.execute("RELEASE SAVEPOINT skill_definition_update")
        return "saved"


def create_postgres_definitions_handler(
    *,
    sessions,
    assignments,
    scopes,
    application_dsn,
    resolve_db_proof,
    clock,
    replay_ttl,
):
    """Compose the skill-only D-02..D-06 adapter with a scoped PostgreSQL store."""
    try:
        settings = conninfo_to_dict(application_dsn)
    except (psycopg.Error, TypeError, ValueError):
        raise ValueError("Expected the disposable F05-03 application connection") from None
    port = settings.get("port", "")
    if (
        settings.get("host") != _LOOPBACK
        or settings.get("dbname") != _DATABASE
        or settings.get("user") != _LOGIN
        or not port.isascii()
        or not port.isdecimal()
        or not 1 <= len(port) <= 5
        or not 1 <= int(port) <= 65535
        or int(port) == 5432
        or set(settings) - _DSN_KEYS
        or not callable(resolve_db_proof)
    ):
        raise ValueError("Expected the disposable F05-03 application connection")

    store = _PostgresDefinitionStore(
        dsn=application_dsn, port=int(port), resolve_db_proof=resolve_db_proof,
    )
    access = create_skill_definition_access(
        sessions=sessions, assignments=assignments, record_event=store.append_audit,
    )
    store.bind_access(access)
    return _DefinitionsHandler(
        access=access,
        scopes=scopes,
        clock=clock,
        record_audit=store.append_audit,
        replay_ttl=replay_ttl,
        store=store,
    )
