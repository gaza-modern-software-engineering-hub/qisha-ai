"""Transactional PostgreSQL storage for the disposable L2 P-02/P-07 exercise."""

from concurrent.futures import CancelledError
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from hashlib import sha256
from json import dumps, loads
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import InsufficientPrivilege, UniqueViolation
from psycopg.rows import dict_row

from qisha.modules.m12.contracts import AuditOutcome
from qisha.modules.m12.ports import next_audit_link, verify_audit_stream

from .program_create_http import _Rejected, create_program_create_handler


class _BindingRejected(Exception):
    pass


class _StorageUnavailable(Exception):
    pass


def _lock(connection, domain, *key):
    encoded = dumps((domain, *key), separators=(",", ":")).encode("utf-8")
    lock = int.from_bytes(sha256(encoded).digest()[:8], "big", signed=True)
    connection.execute("SELECT pg_catalog.pg_advisory_xact_lock(%s::bigint)", (lock,))



_LOOPBACK = "127.0.0.1"
_LOGIN = "qisha_app"
_DATABASE = "qisha_f05_03_test"
_CLUSTER = "qisha_f05_03_disposable"
_DSN_KEYS = {"host", "port", "dbname", "user", "connect_timeout"}


class _PostgresProgramStore:
    def __init__(self, connection):
        self.connection = connection

    def get_row(self, tenant, cohort, resource_id):
        locked = self.connection.execute("SELECT app.lock_program_create_row(%s, %s) AS locked",
                                         (cohort, resource_id)).fetchone()
        if locked["locked"] is not True:
            return None
        if cohort:
            row = self.connection.execute("""
                SELECT id::text, program_id::text, cohort_code, to_char(lower(period), 'YYYY-MM-DD') AS period_start,
                       to_char(upper(period), 'YYYY-MM-DD') AS period_end, declared_versions, version
                FROM core.cohort WHERE tenant_id = %s AND id = %s
                  AND isfinite(lower(period)) AND isfinite(upper(period))
                  AND lower(period) >= DATE '0001-01-01' AND upper(period) < DATE '10000-01-01'
                  AND lower_inc(period) AND NOT upper_inc(period)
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

    def get_replay(self, replay_key):
        # A lock covers the first insert as well as replays across handler instances.
        tenant, actor, operation, program_id, key_digest = replay_key
        _lock(self.connection, "bl001-replay", tenant, actor, operation, program_id, key_digest.hex())
        self.connection.execute("SELECT app.lock_program_create_receipt(%s, %s, %s, %s)", replay_key[1:])
        row = self.connection.execute("""
            SELECT request_digest, resource_id::text AS resource_id, expires_at
            FROM core.program_create_replay
            WHERE tenant_id = %s AND actor_id = %s AND operation = %s
              AND parent_id IS NOT DISTINCT FROM %s::uuid AND key_digest = %s
        """, replay_key).fetchone()
        return (row["request_digest"], row["resource_id"], row["expires_at"]) if row else None

    def versions_exist(self, tenant, program_id, versions):
        if not versions:
            return True
        result = self.connection.execute(
            "SELECT app.lock_program_create_versions(%s, %s::uuid[]) AS matches",
            (program_id, [UUID(value) for value in versions]),
        ).fetchone()
        return result["matches"] is True

    def conflicts(self, tenant, cohort, natural_key, *, excluding=""):
        _lock(self.connection, "bl001-natural", tenant, cohort, sorted(natural_key.items()))
        if cohort:
            statement = """SELECT 1 FROM core.cohort WHERE tenant_id = %s AND program_id = %s
                           AND cohort_code = %s AND id IS DISTINCT FROM %s::uuid"""
            values = natural_key["program_id"], natural_key["cohort_code"]
        else:
            statement = """SELECT 1 FROM core.program WHERE tenant_id = %s AND program_code = %s
                           AND program_version = %s AND id IS DISTINCT FROM %s::uuid"""
            values = natural_key["program_code"], natural_key["program_version"]
        return self.connection.execute(statement, (tenant, *values, excluding or None)).fetchone() is not None

    def publish(self, tenant, cohort, row, replay_key, request_digest, expires_at):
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
            raise _Rejected("state_conflict")
        receipt = self.connection.execute("""
            INSERT INTO core.program_create_replay
                (tenant_id, actor_id, operation, parent_id, key_digest, request_digest,
                 resource_id, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (*replay_key, request_digest, row["id"], expires_at))
        if receipt.rowcount != 1:
            raise _StorageUnavailable


def _verify_binding(connection, actor):
    result = connection.execute("SELECT app.current_tenant() = %s::uuid AS matches",
                                (actor.tenant_id,)).fetchone()
    if result["matches"] is not True:
        raise _BindingRejected


def _audit_head(connection, tenant, stream, checkpoint):
    details = {}

    def entries():
        for row in connection.execute("""
            SELECT seq, id::text AS id, content, prev_hash, event_hash, detail,
                   actor_id, actor_role, operation, event_type, resource_id::text AS resource_id,
                   occurred_at, policy_version, outcome, reason_code
            FROM audit.program_create_event WHERE tenant_id = %s AND stream = %s ORDER BY seq
        """, (tenant, stream)):
            details[row["id"]] = row
            yield row["seq"], row["id"], row["content"], row["prev_hash"], row["event_hash"]

    def verify_detail(identifier, digest):
        row = details.pop(identifier)
        detail = loads(row["detail"])
        envelope = loads(row["content"])
        if (sha256(row["detail"].encode("ascii")).hexdigest() != digest
                or detail["event_id"] != identifier or detail["tenant_id"] != tenant
                or envelope["actor_id"] != row["actor_id"] or envelope["logical_key"] != row["operation"]
                or envelope["outcome"] != row["outcome"]
                or any(detail[key] != row[key] for key in (
                    "actor_id", "actor_role", "event_type", "resource_id", "policy_version",
                    "outcome", "reason_code"))
                or detail["action"] != row["operation"]
                or datetime.fromisoformat(detail["occurred_at"]) != row["occurred_at"]):
            raise _StorageUnavailable

    return verify_audit_stream(entries(), tenant, stream, checkpoint(tenant, stream), verify_detail=verify_detail)


def _append_event(connection, event, stream, checkpoint, *, reason=None):
    tenant = event.tenant_id
    _lock(connection, "bl001-audit", tenant)
    if stream == "success":
        _audit_head(connection, tenant, "denial", checkpoint)
    head = _audit_head(connection, tenant, stream, checkpoint)
    detail = asdict(event)
    detail["occurred_at"] = event.occurred_at.isoformat()
    detail = dumps(detail, sort_keys=True, separators=(",", ":"))
    attempt = {"actor_id": event.actor_id, "logical_key": event.action,
               "physical_attempt_id": event.event_id, "outcome": event.outcome.value}
    if reason is not None:
        attempt["reason_code"] = reason
    seq, content, digest = next_audit_link(head, attempt, sha256(detail.encode("ascii")).hexdigest())
    result = connection.execute("""
        INSERT INTO audit.program_create_event (
            tenant_id, id, actor_id, actor_role, operation, event_type, resource_id,
            occurred_at, policy_version, outcome, reason_code, stream, seq,
            prev_hash, event_hash, content, detail
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (tenant, event.event_id, event.actor_id, event.actor_role, event.action,
          event.event_type, event.resource_id, event.occurred_at, event.policy_version,
          event.outcome.value, event.reason_code, stream, seq, head.event_hash, digest, content, detail))
    if result.rowcount != 1:
        raise _StorageUnavailable
    _audit_head(connection, tenant, stream, checkpoint)


def _verify_runtime(connection, port):
    row = connection.execute("""
        SELECT current_database() = %s AND current_setting('cluster_name') = %s
               AND inet_server_addr() = %s::inet AND inet_server_port() = %s
               AND session_user = %s AND current_user = session_user
               AND current_setting('row_security') = 'on'
               AND current_setting('transaction_isolation') = 'read committed'
               AND actor.rolcanlogin AND NOT actor.rolinherit
               AND NOT (actor.rolsuper OR actor.rolbypassrls OR actor.rolcreaterole
                        OR actor.rolcreatedb OR actor.rolreplication)
               AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = actor.oid) AND (
                   SELECT count(*) = 5 AND bool_and(
                       relation.relrowsecurity AND relation.relforcerowsecurity
                       AND NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER')
                       AND NOT has_any_column_privilege(actor.oid, relation.oid, 'UPDATE')
                       AND NOT has_table_privilege(actor.oid, relation.oid, 'DELETE, TRUNCATE')
                   )
                   FROM pg_class AS relation JOIN pg_namespace AS ns ON ns.oid = relation.relnamespace
                   WHERE (ns.nspname, relation.relname) IN (
                       ('core', 'program'), ('core', 'cohort'), ('core', 'program_create_replay'),
                       ('audit', 'program_create_event'), ('core', 'program_declared_version')
                   )
               ) AS trusted
        FROM pg_roles AS actor WHERE actor.rolname = session_user
    """, (_DATABASE, _CLUSTER, _LOOPBACK, port, _LOGIN)).fetchone()
    if row is None or row["trusted"] is not True:
        raise _StorageUnavailable


class _PostgresStore:
    def __init__(self, access, dsn, port, resolve_proof, audit_unbound, secret, checkpoint):
        self.access = access
        self.dsn = dsn
        self.port = port
        self.resolve_proof = resolve_proof
        self.audit_unbound = audit_unbound
        self.digest_key = secret
        self.checkpoint = checkpoint

    @contextmanager
    def bound(self, actor, proof):
        with closing(psycopg.connect(self.dsn, hostaddr=_LOOPBACK, row_factory=dict_row,
                                     autocommit=True)) as connection, connection.transaction():
            connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _verify_runtime(connection, self.port)
            try:
                connection.execute("SELECT app.bind_session(%s)", (proof,))
            except InsufficientPrivilege:
                raise _BindingRejected from None
            _verify_binding(connection, actor)
            yield connection

    def proof(self, actor):
        proof = self.resolve_proof(actor)
        if type(proof) is not str or not proof or "\x00" in proof or len(proof) > 256:
            raise _BindingRejected
        proof.encode("utf-8")
        return proof

    def expire(self, actor, key, expires_at):
        try:
            with self.bound(actor, self.proof(actor)) as connection:
                if not self.access.current(actor):
                    raise _StorageUnavailable
                connection.execute("SELECT app.expire_program_create_receipt(%s, %s, %s, %s, %s)",
                                   (*key[1:], expires_at))
        except (psycopg.Error, _BindingRejected, _StorageUnavailable, ValueError):
            raise OSError("Replay maintenance unavailable") from None

    def run(self, actor, operation, attempt_id, *, authorize, mutate, success_event,
            denial_event, verify_publication, gap):
        reason = "authorization_unavailable"
        proof = None
        bound = False
        final_checks_complete = False
        problem = None
        try:
            proof = self.proof(actor)
            if not self.access.current(actor):
                raise _Rejected("unauthenticated")
            with self.bound(actor, proof) as connection:
                bound = True
                tx = _PostgresProgramStore(connection)
                if not self.access.current(actor):
                    raise _Rejected("unauthenticated")
                if authorize(tx) is not True:
                    reason = "authorization_denied"
                    raise _StorageUnavailable
                _verify_binding(connection, actor)
                if not self.access.current(actor):
                    raise _Rejected("unauthenticated")
                reason = "operation_unavailable"
                mutate(tx)
                reason = "audit_unavailable"
                _append_event(connection, success_event(), "success", self.checkpoint)
                # Flush deferred constraints and run their checks before the final authority checks.
                connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
                try:
                    connection.execute("SELECT app.lock_program_create_grant()")
                except InsufficientPrivilege:
                    raise _BindingRejected from None
                _verify_binding(connection, actor)
                verify_publication(tx)
                _verify_binding(connection, actor)
                if not self.access.current(actor):
                    raise _Rejected("unauthenticated")
                final_checks_complete = True
            return {"outcome": AuditOutcome.SUCCEEDED.value}
        except CancelledError:
            raise
        except Exception as error:
            # Only a driver-reported rollback may justify denial once the
            # transaction context has started to exit.
            state = error.sqlstate if isinstance(error, psycopg.Error) else None
            known_rollback = state is not None and (
                state.startswith("23") or state in {"40001", "40002", "40P01"}
            )
            if final_checks_complete and not known_rollback:
                # The server may have committed before the client lost the result.
                # A retry must resolve the durable receipt, not an invented denial.
                gap(None)
                return {"outcome": AuditOutcome.DENIED.value, "code": "audit_gap"}
            if isinstance(error, _Rejected):
                problem = error.code
            elif isinstance(error, _BindingRejected):
                problem = "forbidden"
            elif isinstance(error, UniqueViolation) and reason == "operation_unavailable":
                problem = "state_conflict"

        outcome = {"outcome": AuditOutcome.DENIED.value, "problem": problem}
        event = denial_event(problem or reason)

        def audit_without_binding():
            acknowledgement = self.audit_unbound(event)
            if acknowledgement is not None and acknowledgement is not True:
                raise _StorageUnavailable

        try:
            if bound:
                try:
                    with self.bound(actor, proof) as connection:
                        _append_event(connection, event, "denial", self.checkpoint, reason=reason)
                except _BindingRejected:
                    audit_without_binding()
            else:
                audit_without_binding()
        except CancelledError:
            raise
        except Exception:
            gap(None)
            return {"outcome": AuditOutcome.DENIED.value, "code": "audit_gap"}
        return outcome


def create_postgres_program_create_handler(*, access, application_dsn, resolve_db_proof, clock,
                                           record_audit, replay_secret, checkpoint=None,
                                           replay_ttl=timedelta(minutes=15)):
    """Compose P-02/P-07 with a newly provisioned disposable PostgreSQL schema.

    F05-03 proves tenant and login. The local M01 fence and explicit current
    authority checks bind the operation to its application actor. The unbound
    audit port records failures when there is no verified database tenant.
    """
    try:
        settings = conninfo_to_dict(application_dsn)
    except (psycopg.Error, TypeError, ValueError):
        raise ValueError("Expected the disposable F05-03 application connection") from None
    port = settings.get("port", "")
    if (settings.get("host") != _LOOPBACK or settings.get("dbname") != _DATABASE
            or settings.get("user") != _LOGIN or not port.isascii() or not port.isdecimal()
            or not 1 <= len(port) <= 5 or not 1 <= int(port) <= 65535 or int(port) == 5432
            or set(settings) - _DSN_KEYS):
        raise ValueError("Expected the disposable F05-03 application connection")
    if type(replay_secret) is not bytes or len(replay_secret) < 32:
        raise ValueError("A stable replay secret of at least 32 bytes is required")
    if not callable(resolve_db_proof) or not callable(record_audit):
        raise ValueError("A trusted proof resolver and unbound denial recorder are required")
    store = _PostgresStore(access, application_dsn, int(port), resolve_db_proof,
                           record_audit, replay_secret, checkpoint or (lambda *_: None))
    return create_program_create_handler(access=access, clock=clock, store=store, replay_ttl=replay_ttl)
