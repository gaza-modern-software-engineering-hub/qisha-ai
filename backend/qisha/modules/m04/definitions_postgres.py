"""Disposable L2 PostgreSQL persistence for M04 skill definitions."""

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from json import loads

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import InsufficientPrivilege
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from qisha.modules.m02.ports import create_canonical_skill_definition_access
from qisha.modules.m12.contracts import AuditOutcome
from qisha.modules.m12.ports import append_postgres_event

from .definitions_http import (
    _DefinitionsHandler, _DenialAuditUnavailable, _StoreForbidden, _StoreUnavailable,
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
    def __init__(self, *, port, open_application, replay_ttl):
        self._access = None
        self._port = port
        self._open_application = open_application
        self._replay_ttl = replay_ttl
        self._request = ContextVar("m04_definition_request", default=None)

    def bind_access(self, access):
        if self._access is not None:
            raise ValueError("Definition store access may only be bound once")
        self._access = access

    def _active(self):
        request = self._request.get()
        if request is None or request[0].info.transaction_status != TransactionStatus.INTRANS:
            raise _StoreUnavailable
        return request[0]

    def _proofs(self):
        self._active()
        return self._request.get()[1:3]

    @staticmethod
    def _verify_runtime(connection, port):
        row = connection.execute("""
            SELECT current_database() = %s
                   AND current_setting('cluster_name') = 'qisha_f05_03_disposable'
                   AND inet_server_addr() = %s::inet
                   AND inet_server_port() = %s
                   AND session_user = %s AND current_user = session_user
                   AND current_setting('row_security') = 'on'
                   AND current_setting('transaction_isolation') = 'read committed'
                   AND actor.rolcanlogin AND NOT actor.rolinherit
                   AND NOT (actor.rolsuper OR actor.rolbypassrls OR actor.rolcreaterole
                            OR actor.rolcreatedb OR actor.rolreplication)
                   AND NOT EXISTS (
                       SELECT 1 FROM pg_auth_members WHERE member = actor.oid
                   )
                   AND NOT has_table_privilege(
                       actor.oid, 'defs.definition_reason_code', 'INSERT, UPDATE, DELETE, TRUNCATE'
                   )
                   AND NOT has_any_column_privilege(
                       actor.oid, 'defs.definition_reason_code', 'INSERT, UPDATE'
                   )
                   AND (
                       SELECT count(*) = 5 AND bool_and(
                           relation.relrowsecurity AND relation.relforcerowsecurity
                           AND NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER')
                           AND NOT has_table_privilege(actor.oid, relation.oid, 'UPDATE, DELETE, TRUNCATE')
                           AND (namespace.nspname = 'audit'
                                OR NOT has_table_privilege(actor.oid, relation.oid, 'INSERT'))
                           AND NOT has_any_column_privilege(actor.oid, relation.oid, 'UPDATE')
                           AND (namespace.nspname = 'audit' OR NOT
                                has_any_column_privilege(actor.oid, relation.oid, 'INSERT'))
                           AND (relation.relname <> 'definition_justification'
                                OR NOT has_table_privilege(actor.oid, relation.oid, 'SELECT'))
                       )
                       FROM pg_class AS relation
                       JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
                       WHERE (namespace.nspname, relation.relname) IN (
                           ('defs', 'skill_version'), ('defs', 'definition_approval'),
                           ('defs', 'definition_replay'), ('defs', 'definition_justification'),
                           ('audit', 'audit_event')
                       )
                   ) AS trusted
            FROM pg_roles AS actor WHERE actor.rolname = session_user
        """, (_DATABASE, _LOOPBACK, port, _LOGIN)).fetchone()
        if row is None or row["trusted"] is not True:
            raise _StoreUnavailable

    def _verify_binding(self, connection, actor):
        if not self._bound_to_tenant(connection, actor.tenant_id):
            raise _StoreForbidden

    @staticmethod
    def _bound_to_tenant(connection, tenant_id):
        row = connection.execute(
            "SELECT app.current_tenant() = %s::uuid AS matches", (tenant_id,),
        ).fetchone()
        return row is not None and row["matches"] is True

    @contextmanager
    def open_request(self, proof, csrf):
        denials = []
        try:
            with self._open_application(proof) as connection:
                if connection is None:
                    yield None
                    return
                if connection.info.transaction_status != TransactionStatus.INTRANS:
                    raise _StoreUnavailable
                row_factory = connection.row_factory
                connection.row_factory = dict_row
                token = self._request.set((connection, proof, csrf, denials))
                try:
                    self._verify_runtime(connection, self._port)
                    yield connection
                finally:
                    self._request.reset(token)
                    connection.row_factory = row_factory
        except (_StoreForbidden, _StoreUnavailable):
            self._append_denials(proof, denials)
            raise
        except (psycopg.Error, OSError):
            self._append_denials(proof, denials)
            raise _StoreUnavailable from None
        else:
            self._append_denials(proof, denials)

    def _append_denials(self, proof, denials):
        if not denials:
            return
        try:
            with self._open_application(proof) as connection:
                if connection is None or connection.info.transaction_status != TransactionStatus.INTRANS:
                    raise _DenialAuditUnavailable
                row_factory = connection.row_factory
                connection.row_factory = dict_row
                try:
                    self._verify_runtime(connection, self._port)
                    tenant_id = denials[0].tenant_id
                    if not tenant_id or not self._bound_to_tenant(connection, tenant_id):
                        raise _DenialAuditUnavailable
                    for event in denials:
                        if event.tenant_id != tenant_id or not append_postgres_event(connection, event):
                            raise _DenialAuditUnavailable
                finally:
                    connection.row_factory = row_factory
        except (_StoreUnavailable, psycopg.Error, OSError):
            raise _DenialAuditUnavailable from None

    @contextmanager
    def request(self, actor):
        connection = self._active()
        self._verify_binding(connection, actor)
        connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4))", (actor.tenant_id,))
        yield
        if not self._access.current(actor):
            raise _StoreForbidden
        self._verify_binding(connection, actor)

    def append_audit(self, event):
        connection = self._active()
        if event.outcome is AuditOutcome.DENIED:
            # The response waits for this event after the business transaction closes.
            self._request.get()[3].append(event)
            return True
        return append_postgres_event(connection, event)

    def reason_allowed(self, status, code, *, kind="skills"):
        row = self._active().execute("""
            SELECT count(*) AS entries,
                   coalesce(bool_or(active AND code = %s), false) AS allowed
            FROM defs.definition_reason_code WHERE kind = %s AND status = %s
        """, (code, kind, status)).fetchone()
        if row is None or row["entries"] == 0:
            raise _StoreUnavailable
        return row["allowed"]

    def rubric_approvable(self, skill):
        row = self._active().execute(
            "SELECT app.m04_rubric_approvable(%s) AS allowed", (skill.id,)).fetchone()
        return row is not None and row["allowed"] is True

    def rubric_approver_independent(self, skill, approver_id):
        """Whether the identity registry proves that the approver is another person than the drafter."""
        row = self._active().execute(
            "SELECT app.m04_rubric_approver_independent(%s, %s) AS allowed", (skill.id, approver_id)).fetchone()
        return row is not None and row["allowed"] is True

    def occurrence_approvable(self, skill):
        row = self._active().execute(
            "SELECT app.m04_occurrence_approvable(%s) AS allowed", (skill.id,)).fetchone()
        return row is not None and row["allowed"] is True

    def rows(self, tenant_id, kind):
        rows = self._active().execute(
            "SELECT * FROM defs.skill_version WHERE tenant_id = %s AND kind = %s",
            (tenant_id, kind),
        )
        return [_skill(row) for row in rows]

    def get(self, tenant_id, skill_id):
        row = self._active().execute("""
            SELECT tenant_id, id, program_id, cohort_id, group_id, namespace,
                   code, def_version, status, content, content_canonical, kind, supersedes_id,
                   content_sha256, drafted_by, approved_by, version
            FROM defs.skill_version
            WHERE tenant_id = %s AND id = %s
        """, (tenant_id, skill_id)).fetchone()
        return _skill(row)

    def approval_time(self, tenant_id, definition_id):
        row = self._active().execute("""
            SELECT e.occurred_at FROM defs.definition_approval a
            JOIN audit.audit_event e ON (e.tenant_id,e.id)=(a.tenant_id,a.audit_ref)
            JOIN defs.skill_version d ON (d.tenant_id,d.id)=(a.tenant_id,a.artifact_id)
            WHERE a.tenant_id=%s AND a.artifact_id=%s AND d.status='approved'
              AND a.content_sha256=d.content_sha256 AND a.drafted_by<>a.approved_by
              AND e.outcome='succeeded'
        """, (tenant_id,definition_id)).fetchone()
        return row["occurred_at"] if row is not None else None

    def replay(self, key, _now):
        tenant_id, actor_id, auth_epoch, operation, idempotency_key = key
        # Serialize identical requests across processes before taking a read snapshot.
        lock_id = int.from_bytes(sha256(repr(key).encode()).digest()[:8], "big", signed=True)
        self._active().execute("SELECT pg_advisory_xact_lock(%s::bigint)", (lock_id,))
        row = self._active().execute("""
            SELECT request_digest, resource_id, expires_at <= clock_timestamp() AS expired
            FROM defs.definition_replay
            WHERE tenant_id = %s AND actor_id = %s AND auth_epoch = %s
              AND operation = %s AND key_digest = %s
        """, (
            tenant_id, actor_id, auth_epoch, operation,
            sha256(idempotency_key.encode("ascii")).digest(),
        )).fetchone()
        if row is None:
            return None
        return row["request_digest"].hex(), str(row["resource_id"]), row["expired"]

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

    def _command_result(self, statement, parameters):
        try:
            row = self._active().execute(statement, parameters).fetchone()
        except InsufficientPrivilege:
            raise _StoreForbidden from None
        if row is None or row["result"] not in ("saved", "conflict"):
            raise _StoreUnavailable
        return row["result"]

    def create(self, skill, _natural_key, replay_key, request_digest, _expires_at, event, _append_audit):
        program_id, cohort_id, group_id = skill.scope
        idempotency_key = replay_key[-1]
        return self._command_result("""
            SELECT app.m04_create_skill(
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            ) AS result
        """, (
            *self._proofs(), skill.id, program_id, cohort_id, group_id,
            skill.namespace, skill.code, skill.def_version, skill.content,
            sha256(idempotency_key.encode("ascii")).digest(),
            bytes.fromhex(request_digest), self._replay_ttl, event.event_id, event.reference,
            skill.kind, skill.supersedes_id,
        ))

    def update(self, previous, updated, event, _append_audit, *, reason_note):
        return self._command_result("""
            SELECT app.m04_update_skill(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) AS result
        """, (
            *self._proofs(), previous.id, previous.version, updated.status,
            updated.content, event.reason_code, reason_note, event.event_id, event.reference,
        ))


def create_postgres_definitions_handler(
    *,
    scopes,
    application_dsn,
    open_application,
    session_policy,
    staff_reader,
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
        or not callable(open_application)
        or not callable(staff_reader)
    ):
        raise ValueError("Expected the disposable F05-03 application connection")

    store = _PostgresDefinitionStore(
        port=int(port), open_application=open_application, replay_ttl=replay_ttl,
    )
    access = create_canonical_skill_definition_access(
        open_request=store.open_request, staff_reader=staff_reader, session_policy=session_policy,
        record_event=store.append_audit, unavailable=_StoreUnavailable,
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
