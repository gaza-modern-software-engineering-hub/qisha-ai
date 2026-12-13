"""PostgreSQL storage for the S1-BL-022 L2 recovery handler."""

from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from hmac import compare_digest, digest
from logging import getLogger

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from qisha.modules.m01.contracts import recovery_context_cookie

from .recovery_http import (
    AccountBinding, AuditOutcome, RecoveryRequest, RecoveryVerifier, Replay, _RecoveryHandler,
    _SCOPE_FIELDS, _json, _recovery_response,
)


_DATABASE = "qisha_s1_bl_022_batch3_test"
_CLUSTER = "qisha_s1_bl_022_batch3_disposable"
_DISCOVERY = "qisha_batch3_lookup"
_LOGGER = getLogger(__name__)


def _tenant_login(tenant):
    return "qisha_b3_t_" + tenant.replace("-", "")


def _require_write(cursor, expected=1):
    if cursor.rowcount != expected:
        raise psycopg.DatabaseError("Unexpected recovery write cardinality")


def _request(row, verifier_row):
    if row is None:
        return None
    binding = row["binding"]
    scope = binding["scope"]
    binding["scope"] = tuple((field, scope[field]) for field in _SCOPE_FIELDS if field in scope)
    binding["lineage_time"] = datetime.fromisoformat(binding["lineage_time"])
    verifier = None
    if verifier_row is not None:
        verifier = RecoveryVerifier(
            verifier_row["keyed_verifier"], verifier_row["issued_at"], verifier_row["requester_epoch"],
            verifier_row["consumed_at"], verifier_row["revoked_at"],
        )
    return RecoveryRequest(
        receipt_id=str(row["id"]), tenant_id=str(row["tenant_id"]),
        requester_id=str(row["requester_ref"]), subject_id=str(row["subject_ref"]),
        binding=AccountBinding(**binding), expires_at=row["expires_at"],
        version_tag=row["version_tag"], state=row["state"],
        decision=(row["decision_reason"], None) if row["decision_reason"] else None,
        decided_by=str(row["decided_by"]) if row["decided_by"] else None,
        decided_at=row["decided_at"], authority_ref=row["authority_ref"],
        approver_epoch=row["approver_epoch"],
        revocation=(row["revocation_reason"], None) if row["revocation_reason"] else None,
        audit_ref=str(row["audit_ref"]), verifier=verifier,
    )


class _PostgresRecoveryHandler(_RecoveryHandler):
    def __init__(self, *, discovery_dsn, tenant_dsns, system_id, verifier_key, allowed_origins, **kwargs):
        super().__init__(accounts=None, record_audit=None, recovery_proofs=None, **kwargs)
        self.discovery_dsn = discovery_dsn
        self.tenant_dsns = dict(tenant_dsns)
        self.system_id = system_id
        self.digest_key = verifier_key
        self.recovery_proofs = _PostgresProofs(self, frozenset(allowed_origins))

    def __call__(self, method, path, headers, body=None):
        try:
            return super().__call__(method, path, headers, body)
        except psycopg.Error:
            failure = self._event(None, None, self.clock(), "user.recovery_failed",
                                  AuditOutcome.FAILED, reason="storage_unavailable")
            try:
                self._insert_unbound_audit(failure)
            except psycopg.Error:
                _LOGGER.warning("Recovery audit gap for event %s", failure.event_id)
            return _recovery_response(503)

    @contextmanager
    def _connect(self, dsn, login, *, autocommit=False):
        settings = conninfo_to_dict(dsn)
        port = settings.get("port", "")
        if (settings.get("host") != "127.0.0.1" or settings.get("dbname") != _DATABASE
                or settings.get("user") != login or not port.isdecimal() or int(port) == 5432
                or set(settings) - {"host", "port", "dbname", "user", "connect_timeout", "passfile"}):
            raise psycopg.DatabaseError("Invalid disposable recovery connection configuration")
        with psycopg.connect(dsn, hostaddr="127.0.0.1", row_factory=dict_row,
                             autocommit=autocommit) as connection:
            if not autocommit:
                connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            row = connection.execute("""
                SELECT current_database() AS db, current_setting('cluster_name') AS cluster,
                       host(inet_server_addr()) AS address, inet_server_port() AS port,
                       session_user AS login, current_user AS effective, system_id
                FROM auth.disposable_identity
            """).fetchone()
            if row != {"db": _DATABASE, "cluster": _CLUSTER, "address": "127.0.0.1",
                       "port": int(port), "login": login, "effective": login,
                       "system_id": self.system_id}:
                raise psycopg.DatabaseError("Unexpected disposable recovery connection identity")
            yield connection

    @contextmanager
    def _transaction(self):
        # The shared handler holds its lock until the connection context commits.
        with ExitStack() as stack:
            self._stack = stack
            self.connection = None
            self.tenant = None
            try:
                yield
            finally:
                self.connection = None
                self.tenant = None

    def _lock_tenant(self, tenant):
        if self.tenant == tenant:
            return
        if self.tenant is not None or tenant not in self.tenant_dsns:
            raise psycopg.DatabaseError("Unavailable recovery tenant connection")
        self.connection = self._stack.enter_context(self._connect(self.tenant_dsns[tenant], _tenant_login(tenant)))
        self.connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('qisha/recovery/' || %s, 0))",
            (tenant,),
        )
        self.tenant = tenant

    def _begin_redemption(self, tenant):
        if tenant not in self.tenant_dsns:
            return False
        return super()._begin_redemption(tenant)

    def _get_account(self, tenant, subject):
        self._lock_tenant(tenant)
        account = self.connection.execute("""
            SELECT scope_ref, account_version, auth_epoch, institutional_delivery_approved,
                   first_activation_ref, first_activation_version, first_activation_at,
                   never_activated_ref, never_activated_version, never_activated_at
            FROM core.user_account WHERE tenant_id = %s AND id = %s FOR UPDATE
        """, (tenant, subject)).fetchone()
        if account is not None:
            for lineage in ("first_activation", "never_activated"):
                reference = account.pop(f"{lineage}_ref")
                version = account.pop(f"{lineage}_version")
                occurred_at = account.pop(f"{lineage}_at")
                if reference is not None:
                    account[lineage] = {
                        "event_id": str(reference), "evidence_version": version, "occurred_at": occurred_at,
                    }
        return account

    def _load_request(self, row):
        if row is None:
            return None
        verifier = self.connection.execute("""
            SELECT keyed_verifier, issued_at, requester_epoch, consumed_at, revoked_at
            FROM auth.recovery_verifier
            WHERE tenant_id = %s AND recovery_request_id = %s FOR UPDATE
        """, (row["tenant_id"], row["id"])).fetchone()
        return _request(row, verifier)

    def _get_request(self, tenant, receipt):
        self._lock_tenant(tenant)
        return self._load_request(self.connection.execute("""
            SELECT * FROM auth.recovery_request WHERE tenant_id = %s AND id = %s FOR UPDATE
        """, (tenant, receipt)).fetchone())

    def _get_active(self, state, tenant, subject):
        self._lock_tenant(tenant)
        return self._load_request(self.connection.execute("""
            SELECT * FROM auth.recovery_request
            WHERE tenant_id = %s AND subject_ref = %s AND state = %s
            ORDER BY expires_at DESC, id LIMIT 1 FOR UPDATE
        """, (tenant, subject, state)).fetchone())

    def _save_request(self, request):
        binding = asdict(request.binding)
        binding["scope"] = dict(request.binding.scope)
        binding["lineage_time"] = request.binding.lineage_time.isoformat()
        request_write = self.connection.execute("""
            INSERT INTO auth.recovery_request
                (tenant_id, id, requester_ref, subject_ref, binding, expires_at, version_tag,
                 state, decision_reason, decided_by, decided_at, authority_ref, approver_epoch,
                 revocation_reason, audit_ref)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id, id) DO UPDATE SET
                version_tag = excluded.version_tag, state = excluded.state,
                decision_reason = excluded.decision_reason, decided_by = excluded.decided_by,
                decided_at = excluded.decided_at, authority_ref = excluded.authority_ref,
                approver_epoch = excluded.approver_epoch, revocation_reason = excluded.revocation_reason,
                audit_ref = excluded.audit_ref
        """, (
            request.tenant_id, request.receipt_id, request.requester_id, request.subject_id,
            Jsonb(binding), request.expires_at, request.version_tag, request.state,
            request.decision[0] if request.decision else None, request.decided_by, request.decided_at,
            request.authority_ref, request.approver_epoch,
            request.revocation[0] if request.revocation else None, request.audit_ref,
        ))
        _require_write(request_write)
        verifier = request.verifier
        if verifier is None:
            return
        if verifier.consumed_at is None and verifier.revoked_at is None:
            write = self.connection.execute("""
                INSERT INTO auth.recovery_verifier
                    (tenant_id, recovery_request_id, keyed_verifier, issued_at, requester_epoch)
                VALUES (%s, %s, %s, %s, %s)
            """, (request.tenant_id, request.receipt_id, verifier.digest,
                  verifier.issued_at, verifier.requester_epoch))
        else:
            write = self.connection.execute("""
                UPDATE auth.recovery_verifier SET consumed_at = %s, revoked_at = %s
                WHERE tenant_id = %s AND recovery_request_id = %s AND keyed_verifier = %s
                  AND issued_at = %s AND requester_epoch = %s AND consumed_at IS NULL AND revoked_at IS NULL
            """, (verifier.consumed_at, verifier.revoked_at, request.tenant_id,
                  request.receipt_id, verifier.digest, verifier.issued_at, verifier.requester_epoch))
        _require_write(write)

    def _get_replay(self, operation, tenant, actor, key_digest):
        row = self.connection.execute("""
            SELECT request_digest, receipt_ref, expires_at FROM auth.idempotency_receipt
            WHERE tenant_id = %s AND actor_ref = %s AND operation = %s AND key_digest = %s
        """, (tenant, actor, operation, key_digest)).fetchone()
        if row is not None:
            return Replay(row["request_digest"], str(row["receipt_ref"]), row["expires_at"])
        return None

    def _save_replay(self, operation, tenant, actor, key_digest, replay):
        write = self.connection.execute("""
            INSERT INTO auth.idempotency_receipt
                (tenant_id, actor_ref, operation, key_digest, request_digest, receipt_ref, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (tenant, actor, operation, key_digest, replay.request_digest, replay.receipt_id, replay.expires_at))
        _require_write(write)

    def _append(self, event):
        if event.outcome.value != "denied":
            self._insert_audit(self.connection, event)
            return True
        try:
            if self.connection is None:
                self._insert_unbound_audit(event)
            else:
                with self.connection.transaction():
                    self._insert_audit(self.connection, event)
                    # Run deferred audit checks inside the denial savepoint.
                    self.connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
        except psycopg.Error:
            # Keep tenant-blind denials uniform if the local audit sink fails.
            _LOGGER.warning("Recovery audit gap for event %s", event.event_id)
            return False
        return True

    def _insert_unbound_audit(self, event):
        with self._connect(self.discovery_dsn, _DISCOVERY) as connection:
            self._insert_audit(connection, event)

    @staticmethod
    def _insert_audit(connection, event):
        write = connection.execute("""
            INSERT INTO audit.event
                (id, tenant_id, occurred_at, event_type, outcome, resource_ref, actor_ref, actor_role,
                 resource_type, action, reason_code, policy_version, reference, before_reference,
                 after_reference, coi_result, versions)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            event.event_id, event.tenant_id, event.occurred_at, event.event_type, event.outcome.value,
            event.resource_id, event.actor_id, event.actor_role, event.resource_type, event.action,
            event.reason_code, event.policy_version, event.reference, event.before_reference,
            event.after_reference, event.coi_result, list(event.versions),
        ))
        _require_write(write)

    def _prepare_redemption(self, request):
        # Acquire session locks before the shared handler samples final validity.
        sessions = self.connection.execute("""
            SELECT id FROM core.session
            WHERE tenant_id = %s AND user_id = %s AND revoked_at IS NULL ORDER BY id FOR UPDATE
        """, (request.tenant_id, request.subject_id)).fetchall()
        return len(sessions)

    def _publish_redemption(self, redeemed, account, context, proof, event, now, publication):
        tenant, subject = redeemed.tenant_id, redeemed.subject_id
        password_hash = account["password_hash"]
        if not isinstance(password_hash, str) or "\x00" in password_hash:
            return _recovery_response(503)
        # All writes, including audit and consumption, are fenced by this transaction.
        self._append(event)
        self.recovery_proofs.consume(tenant, context, now, redeemed.audit_ref)
        write = self.connection.execute("""
            UPDATE core.user_account SET password_hash = %s, account_version = %s, auth_epoch = %s
            WHERE tenant_id = %s AND id = %s AND account_version = %s AND auth_epoch = %s
        """, (password_hash, account["account_version"], account["auth_epoch"], tenant, subject,
              redeemed.binding.account_version, redeemed.binding.auth_epoch))
        _require_write(write)
        write = self.connection.execute("""
            UPDATE core.session SET revoked_at = %s
            WHERE tenant_id = %s AND user_id = %s AND revoked_at IS NULL
        """, (now, tenant, subject))
        _require_write(write, publication)
        self._save_request(redeemed)
        return _json(200, {"state": "redeemed"})


class _PostgresProofs:
    def __init__(self, handler, allowed_origins):
        self.handler = handler
        self.allowed_origins = allowed_origins

    def _digest(self, material):
        return digest(self.handler.digest_key, material.encode("utf-8"), "sha256").hex()

    def resolve(self, headers, proof, now):
        context = recovery_context_cookie(headers.get("cookie"))
        try:
            proof.encode("utf-8")
        except UnicodeError:
            return None
        csrf = headers.get("x-csrf-token")
        origin = headers.get("origin")
        if (context is None or not csrf or not csrf.isascii() or not csrf.isprintable()
                or origin not in self.allowed_origins
                or headers.get("sec-fetch-site") not in (None, "same-origin")):
            return None
        context_digest = self._digest(f"A-22/context/{context}")
        if self.handler.connection is None:
            with self.handler._connect(self.handler.discovery_dsn, _DISCOVERY, autocommit=True) as connection:
                row = connection.execute(
                    "SELECT * FROM auth.discover_recovery_proof(%s, %s, %s)",
                    (context_digest, origin, now),
                ).fetchone()
        else:
            row = self.handler.connection.execute("""
                SELECT id, tenant_id, request_ref, subject_ref, scope_ref, keyed_verifier, csrf_digest,
                       purpose, authority_epoch, issued_at, expires_at
                FROM auth.recovery_proof
                WHERE tenant_id = %s AND context_digest = %s AND origin_binding = %s
                  AND proof_key_version = 1 AND consumed_at IS NULL AND revoked_at IS NULL
                  AND issued_at <= %s AND expires_at > %s FOR UPDATE
            """, (self.handler.tenant, context_digest, origin, now, now)).fetchone()
        if row is None or not row["issued_at"] <= self.handler.clock() < row["expires_at"]:
            return None
        tenant, receipt = str(row["tenant_id"]), str(row["request_ref"])
        if not (
            compare_digest(row["keyed_verifier"], self._digest(f"A-22/proof/{tenant}/{receipt}/{proof}"))
            and compare_digest(row["csrf_digest"], self._digest(f"A-22/csrf/{tenant}/{receipt}/{csrf}"))
        ):
            return None
        return row["id"], {
            "tenant_id": tenant, "receipt_id": receipt, "subject_id": str(row["subject_ref"]),
            "scope_ref": row["scope_ref"], "purpose": row["purpose"],
            "authority_epoch": row["authority_epoch"], "issued_at": row["issued_at"],
        }

    def consume(self, tenant, proof_id, now, audit_ref):
        result = self.handler.connection.execute("""
            UPDATE auth.recovery_proof SET consumed_at = %s, audit_ref = %s
            WHERE tenant_id = %s AND id = %s AND consumed_at IS NULL AND revoked_at IS NULL
              AND issued_at <= %s AND expires_at > %s
        """, (now, audit_ref, tenant, proof_id, now, now))
        _require_write(result)


def create_postgres_recovery_handler(*, discovery_dsn, tenant_dsns, system_id, allowed_origins,
                                     verifier_key, sessions, clock, current_authority,
                                     decision_reason_codes, request_ttl, hash_password, rate_limit=None):
    """Build the existing HTTP flow over a trusted L2 PostgreSQL broker.

    Hosts supply restricted DSNs, a disposable system identifier, the same 32-byte
    or longer secret across workers and restarts, and a text password hasher.
    The trusted fixture broker inserts proof facts with key version 1. Authority
    callbacks remain fixture inputs. Durable session consumers must check both
    revocation and account epoch against these same database records.
    """
    if not isinstance(verifier_key, bytes) or len(verifier_key) < 32:
        raise ValueError("Recovery verifier key must contain at least 32 bytes")
    if not isinstance(request_ttl, timedelta) or request_ttl <= timedelta(0):
        raise ValueError("Recovery request TTL must be positive")
    if not callable(hash_password):
        raise ValueError("A password hash callable is required")
    return _PostgresRecoveryHandler(
        discovery_dsn=discovery_dsn, tenant_dsns=tenant_dsns, system_id=system_id,
        allowed_origins=allowed_origins, verifier_key=verifier_key, sessions=sessions, clock=clock,
        current_authority=current_authority, decision_reason_codes=decision_reason_codes,
        request_ttl=request_ttl, hash_password=hash_password, rate_limit=rate_limit,
    )
