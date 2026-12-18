"""PostgreSQL roster and M12 audit transactions for the disposable L2 runtime."""

from concurrent.futures import CancelledError
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import digest
from json import dumps, loads

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from qisha.modules.m12.contracts import AuditOutcome
from qisha.modules.m12.ports import next_audit_link, verify_audit_stream

from .program_create_postgres import (
    _CLUSTER, _DATABASE, _DSN_KEYS, _LOGIN, _LOOPBACK, _lock,
)
from .roster_http import _PublicationDenied, _Roster, _RosterHandler, _StorageUnavailable


_RUNTIME_CHECK = """
    SELECT current_database() = %(database)s AND current_setting('cluster_name') = %(cluster)s
       AND inet_server_addr() = %(host)s::inet AND inet_server_port() = %(port)s
       AND session_user = %(login)s AND current_user = session_user
       AND current_setting('row_security') = 'on'
       AND actor.rolcanlogin AND NOT actor.rolinherit
       AND NOT (actor.rolsuper OR actor.rolbypassrls OR actor.rolcreaterole
                OR actor.rolcreatedb OR actor.rolreplication)
       AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = actor.oid)
       AND (SELECT count(*) = 6 AND bool_and(
                    relation.relrowsecurity AND relation.relforcerowsecurity
                    AND NOT pg_has_role(actor.oid, relation.relowner, 'MEMBER'))
              FROM pg_class AS relation JOIN pg_namespace AS ns ON ns.oid = relation.relnamespace
             WHERE (ns.nspname, relation.relname) IN (
                ('core', 'cohort_group'), ('core', 'trainee_in_program'), ('core', 'roster_version'),
                ('core', 'roster_membership'), ('core', 'roster_replay'), ('audit', 'roster_event')
             ))
       AND NOT has_any_column_privilege('audit.roster_event', 'UPDATE')
       AND NOT has_table_privilege('audit.roster_event', 'DELETE,TRUNCATE') AS trusted
    FROM pg_roles AS actor WHERE actor.rolname = session_user
"""


@contextmanager
def _transaction(sql):
    try:
        with sql.transaction():
            yield
    except _PublicationDenied:
        # A driver can preserve the original exception on a failed rollback.
        if sql.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            raise _StorageUnavailable from None
        raise


class _PostgresRosterStore:
    def __init__(self, access, dsn, port, resolve_proof, assignment_guard, replay_secret, checkpoint):
        self.access = access
        self.dsn = dsn
        self.identity = dict(database=_DATABASE, cluster=_CLUSTER, host=_LOOPBACK, login=_LOGIN, port=port)
        self.resolve_proof = resolve_proof
        self.assignment_guard = assignment_guard
        self.replay_secret = replay_secret
        self.checkpoint = checkpoint

    @contextmanager
    def open(self, actor, *, write):
        refusal = None
        receipt = None
        try:
            if actor is None or not self.access.current(actor):
                raise _StorageUnavailable
            proof = self.resolve_proof(actor)
            if type(proof) is not str or not 1 <= len(proof) <= 256 or "\x00" in proof:
                raise _StorageUnavailable
            with closing(psycopg.connect(self.dsn, hostaddr=_LOOPBACK, row_factory=dict_row,
                                         autocommit=True)) as sql, ExitStack() as guards, _transaction(sql):
                sql.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                if not sql.execute(_RUNTIME_CHECK, self.identity).fetchone()["trusted"]:
                    raise _StorageUnavailable
                sql.execute("SELECT app.bind_session(%s)", (proof,))
                self._verify_tenant(sql, actor.tenant_id)
                canonical = getattr(self.access, "bind_transaction", None)
                if canonical is not None:
                    guards.enter_context(canonical(sql, actor))
                    if not self.access.current(actor):
                        refusal = _PublicationDenied("unauthenticated")
                        raise refusal
                store = _RosterTransaction(sql, write, self.replay_secret, self.checkpoint)
                yield store
                if write:
                    # Recheck and lock the disposable session grant through commit.
                    if canonical is None:
                        sql.execute("SELECT app.lock_program_create_grant()")
                    self._verify_tenant(sql, actor.tenant_id)
                    if not self.access.current(actor):
                        refusal = _PublicationDenied("unauthenticated")
                        raise refusal
                    if store.has_success:
                        sql.execute("SET CONSTRAINTS ALL IMMEDIATE")
                if store.has_success or (not write and store.has_publication_check):
                    # The fence outlives transaction exit and cannot suppress errors.
                    if canonical is None:
                        guard = self.assignment_guard()
                        guard.__enter__()
                        guards.callback(guard.__exit__, None, None, None)
                    try:
                        store.check_publication(lambda: self._verify_tenant(sql, actor.tenant_id))
                    except _PublicationDenied as error:
                        refusal = error
                        raise
                if canonical is not None and store.has_success:
                    receipt = store.success_receipt
        except CancelledError:
            raise
        except Exception as error:
            # Only a refusal originating inside the transaction can justify
            # another audit transaction. Exit/cleanup failures may follow COMMIT.
            if refusal is error:
                raise
            if receipt is not None and isinstance(error, psycopg.OperationalError):
                if self._reconcile_committed(actor, proof, receipt):
                    return
            raise _StorageUnavailable from error

    def _reconcile_committed(self, actor, proof, receipt):
        event_id, resource_id, action = receipt
        try:
            with psycopg.connect(self.dsn, hostaddr=_LOOPBACK, row_factory=dict_row) as sql:
                sql.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                if not sql.execute(_RUNTIME_CHECK, self.identity).fetchone()["trusted"]:
                    return False
                sql.execute("SELECT app.bind_session(%s)", (proof,))
                self._verify_tenant(sql, actor.tenant_id)
                with self.access.bind_transaction(sql, actor):
                    if not self.access.current(actor):
                        return False
                    result = sql.execute("""
                        SELECT EXISTS (SELECT 1 FROM audit.roster_event
                            WHERE (tenant_id, id, stream) = (%s, %s, 'success')
                              AND detail::jsonb ->> 'actor_id' = %s
                              AND detail::jsonb ->> 'resource_id' = %s
                              AND detail::jsonb ->> 'action' = %s) AS committed
                    """, (actor.tenant_id, event_id, actor.user_id, resource_id, action)).fetchone()
                    return result["committed"] is True
        except CancelledError:
            raise
        except Exception:
            return False

    @staticmethod
    def _verify_tenant(sql, tenant):
        row = sql.execute("SELECT app.current_tenant() = %s::uuid AS matches", (tenant,)).fetchone()
        if row["matches"] is not True:
            raise _StorageUnavailable


class _RosterTransaction:
    def __init__(self, sql, write, replay_secret, checkpoint):
        self.sql = sql
        self.write = write
        self.replay_secret = replay_secret
        self.checkpoint = checkpoint
        self.has_success = False
        self.success_receipt = None
        self._receipt = None
        self._publication_check = None

    def authorize_publication(self, check):
        self._publication_check = check

    @property
    def has_publication_check(self):
        return self._publication_check is not None

    def check_publication(self, verify_binding):
        if self._publication_check is None:
            raise _StorageUnavailable
        self._publication_check(verify_binding)

    def group(self, tenant, group_id, *, for_write):
        if for_write:
            _lock(self.sql, "bl002-group", tenant, group_id)
        return self.sql.execute("""
            SELECT program_id::text, cohort_id::text, group_id::text
            FROM app.roster_group_scope(%s, %s)
        """, (tenant, group_id)).fetchone()

    def group_roster(self, tenant, group_id):
        row = self.sql.execute("""
            SELECT id::text FROM core.roster_version WHERE tenant_id = %s AND group_id = %s
        """, (tenant, group_id)).fetchone()
        return self.roster(tenant, row["id"], for_write=self.write) if row else None

    def roster(self, tenant, roster_id, *, for_write=False):
        if for_write:
            locked = self.sql.execute("""
                SELECT 1 FROM core.roster_version WHERE tenant_id = %s AND id = %s FOR UPDATE
            """, (tenant, roster_id)).fetchone()
            if locked is None:
                return None

        # A single statement keeps the ETag and rows in the same MVCC snapshot.
        row = self.sql.execute("""
            SELECT r.program_id::text, r.cohort_id::text, r.group_id::text,
                   r.version, r.frozen_at, r.frozen_by::text,
                   coalesce(members.data, '[]'::jsonb) AS memberships
            FROM core.roster_version r
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object(
                    'membership_id', m.id, 'trainee_in_program_id', m.trainee_id,
                    'trainee_pseudo_id', t.pseudo_id, 'eligible', m.eligible
                )) AS data
                FROM core.roster_membership m JOIN core.trainee_in_program t
                  ON (m.tenant_id, m.program_id, m.trainee_id) = (t.tenant_id, t.program_id, t.id)
                WHERE m.tenant_id = r.tenant_id AND m.roster_id = r.id
            ) members ON true
            WHERE r.tenant_id = %s AND r.id = %s
        """, (tenant, roster_id)).fetchone()
        if row is None:
            return None
        scope = {field: row[field] for field in ("program_id", "cohort_id", "group_id")}
        members = {member["membership_id"]: member for member in row["memberships"]}
        return _Roster(roster_id, tenant, scope, members, row["version"], row["frozen_at"], row["frozen_by"])


    def pseudonym(self, tenant, program_id, trainee):
        row = self.sql.execute("""
            SELECT pseudo_id FROM core.trainee_in_program
            WHERE tenant_id = %s AND program_id = %s AND id = %s
        """, (tenant, program_id, trainee)).fetchone()
        return row["pseudo_id"] if row else None

    def _replay_key(self, key):
        tenant, group, actor, epoch, client_key = key
        key_digest = digest(self.replay_secret, client_key.encode("ascii"), "sha256")
        return tenant, group, actor, epoch, key_digest

    def replay(self, key, now):
        row = self.sql.execute("""
            SELECT roster_id::text, expires_at FROM core.roster_replay
            WHERE (tenant_id, group_id, actor_id, auth_epoch, key_digest) = (%s, %s, %s, %s, %s)
              AND expires_at > %s
        """, (*self._replay_key(key), now)).fetchone()
        self._receipt = (key, row) if row else None
        return row["roster_id"] if row else None

    def receipt_current(self, key, now, roster_id):
        # Receipts are immutable to the application. Avoid a delayed query
        # after the last identity, assignment and step-up checks.
        return bool(self._receipt and self._receipt[0] == key
                    and self._receipt[1]["roster_id"] == roster_id and now < self._receipt[1]["expires_at"])

    def publish(self, roster, event, *, previous=None, replay=None):
        tenant, roster_id = roster.tenant_id, roster.id
        program = roster.scope["program_id"]
        if previous is None:
            self.sql.execute("""
                INSERT INTO core.roster_version (tenant_id, program_id, cohort_id, group_id, id)
                VALUES (%s, %s, %s, %s, %s)
            """, (tenant, program, roster.scope["cohort_id"], roster.scope["group_id"], roster_id))
            key, expiry = replay
            self.sql.execute("""
                INSERT INTO core.roster_replay
                    (tenant_id, group_id, actor_id, auth_epoch, key_digest, roster_id, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (*self._replay_key(key), roster_id, expiry))
        else:
            updated = self.sql.execute("""
                UPDATE core.roster_version SET version = %s, frozen_at = %s, frozen_by = %s
                WHERE tenant_id = %s AND id = %s AND version = %s AND frozen_at IS NULL
            """, (roster.version, roster.frozen_at, roster.frozen_by, tenant, roster_id, previous.version))
            if updated.rowcount != 1:
                raise _StorageUnavailable
            for member_id in previous.members.keys() - roster.members.keys():
                self.sql.execute("""
                    DELETE FROM core.roster_membership WHERE tenant_id = %s AND roster_id = %s AND id = %s
                """, (tenant, roster_id, member_id))
            for member_id, member in roster.members.items():
                if previous.members.get(member_id) == member:
                    continue
                self.sql.execute("""
                    INSERT INTO core.roster_membership (tenant_id, program_id, roster_id, id, trainee_id, eligible)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, roster_id, id) DO UPDATE SET eligible = EXCLUDED.eligible
                """, (tenant, program, roster_id, member_id, member["trainee_in_program_id"], member["eligible"]))

        # At this point effects exist only in this transaction; any audit error
        # propagates through open() and undoes both effects and audit.
        self.append(event)

    def _head(self, tenant, stream):
        details = {}

        def rows():
            for row in self.sql.execute("""
                SELECT seq, id::text, content, detail, prev_hash, event_hash FROM audit.roster_event
                WHERE tenant_id = %s AND stream = %s ORDER BY seq
            """, (tenant, stream)):
                details[row["id"]] = (row["detail"], row["content"])
                yield row["seq"], row["id"], row["content"], row["prev_hash"], row["event_hash"]

        def verify_detail(identifier, detail_hash):
            raw, content = details.pop(identifier)
            detail, envelope = loads(raw), loads(content)
            if (sha256(raw.encode("ascii")).hexdigest() != detail_hash
                    or detail["event_id"] != identifier or detail["tenant_id"] != tenant
                    or detail["actor_id"] != envelope["actor_id"] or detail["action"] != envelope["logical_key"]
                    or detail["outcome"] != envelope["outcome"]
                    or (stream == "denial" and envelope["reason_code"] != "operation_unavailable")):
                raise _StorageUnavailable

        return verify_audit_stream(rows(), tenant, stream, self.checkpoint(tenant, stream),
                                   verify_detail=verify_detail)

    def append(self, event):
        tenant = event.tenant_id
        _lock(self.sql, "bl002-audit", tenant)
        stream = "success" if event.outcome is AuditOutcome.SUCCEEDED else "denial"
        if stream == "success":
            self._head(tenant, "denial")
        head = self._head(tenant, stream)
        payload = asdict(event)
        payload["occurred_at"] = event.occurred_at.isoformat()
        detail = dumps(payload, sort_keys=True, separators=(",", ":"))
        attempt = dict(actor_id=event.actor_id, logical_key=event.action,
                       physical_attempt_id=event.event_id, outcome=event.outcome.value)
        if stream == "denial":
            attempt["reason_code"] = "operation_unavailable"
        seq, content, event_hash = next_audit_link(head, attempt, sha256(detail.encode("ascii")).hexdigest())
        cursor = self.sql.execute("""
            INSERT INTO audit.roster_event (tenant_id, id, stream, seq, content, detail, prev_hash, event_hash)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (tenant, event.event_id, stream, seq, content, detail, head.event_hash, event_hash))
        if cursor.rowcount != 1:
            raise _StorageUnavailable
        self._head(tenant, stream)
        if stream == "success":
            self.has_success = True
            self.success_receipt = event.event_id, event.resource_id, event.action


def create_postgres_roster_handler(*, access, application_dsn, resolve_db_proof, assignment_guard, replay_secret,
                                   clock=lambda: datetime.now(timezone.utc),
                                   replay_ttl=timedelta(minutes=5), checkpoint=None):
    """Bind a local assignment reader fenced against all its writers through commit."""
    try:
        settings = conninfo_to_dict(application_dsn)
        port = settings.get("port", "")
        if (settings.get("host") != _LOOPBACK or settings.get("dbname") != _DATABASE
                or settings.get("user") != _LOGIN or set(settings) - _DSN_KEYS
                or not port.isascii() or not port.isdecimal() or not 1 <= len(port) <= 5
                or int(port) == 5432 or not 1 <= int(port) <= 65535):
            raise ValueError
    except (psycopg.Error, TypeError, ValueError):
        raise ValueError("Expected the disposable F05-03 application connection") from None
    if type(replay_secret) is not bytes or len(replay_secret) < 32 or not callable(resolve_db_proof):
        raise ValueError("Expected a stable local replay secret and a trusted DB proof resolver")
    if not callable(assignment_guard) and not callable(getattr(access, 'bind_transaction', None)):
        raise ValueError("Expected a current assignment fence")
    store = _PostgresRosterStore(access, application_dsn, int(port), resolve_db_proof, assignment_guard,
                                replay_secret, checkpoint or (lambda *_: None))
    # Domain separation keeps cursor signatures distinct from UUID receipt keys.
    cursor_key = digest(replay_secret, b"qisha.roster.cursor.v1", "sha256")
    return _RosterHandler(access=access, store=store, clock=clock, replay_ttl=replay_ttl,
                          cursor_key=cursor_key)
