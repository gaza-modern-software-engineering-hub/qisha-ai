"""PostgreSQL storage for the S1-BL-022 L2 recovery handler."""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from hmac import compare_digest, digest
from http.cookies import CookieError, SimpleCookie

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .recovery_http import (
    AccountBinding, RecoveryRequest, RecoveryVerifier, Replay, _RecoveryHandler,
    _SCOPE_FIELDS, _json, _recovery_response,
)


_REQUEST_ROWS = """
    SELECT r.*, v.keyed_verifier, v.issued_at, v.requester_epoch, v.consumed_at, v.revoked_at
    FROM auth.recovery_request AS r
    LEFT JOIN auth.recovery_verifier AS v
        ON v.tenant_id = r.tenant_id AND v.recovery_request_id = r.id
"""


def _request(row):
    if row is None:
        return None
    binding = row["binding"]
    scope = binding["scope"]
    binding["scope"] = tuple((field, scope[field]) for field in _SCOPE_FIELDS if field in scope)
    binding["lineage_time"] = datetime.fromisoformat(binding["lineage_time"])
    verifier = None
    if row["keyed_verifier"] is not None:
        verifier = RecoveryVerifier(
            row["keyed_verifier"], row["issued_at"], row["requester_epoch"],
            row["consumed_at"], row["revoked_at"],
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
    def __init__(self, *, dsn, verifier_key, **kwargs):
        super().__init__(accounts=None, record_audit=None, recovery_proofs=None, **kwargs)
        self.dsn = dsn
        self.digest_key = verifier_key
        self.recovery_proofs = _PostgresProofs(self)

    def __call__(self, method, path, headers, body=None):
        try:
            return super().__call__(method, path, headers, body)
        except psycopg.Error:
            # Connection, statement and commit failures all leave the response
            # secret-free. The connection context rolls back statement failures.
            return _recovery_response(503)

    @contextmanager
    def _transaction(self):
        with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
            self.connection = connection
            self.tenant = None
            try:
                connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                connection.execute("SET LOCAL ROLE qisha_batch3_recovery")
                yield
            finally:
                self.connection = None

    def _lock_tenant(self, tenant):
        if self.tenant is None:
            # Each worker serializes its tenant's requests, including absent
            # rows (creation and first use of an idempotency key).
            self.connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('qisha/recovery/' || %s, 0))",
                (tenant,),
            )
            self.tenant = tenant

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

    def _get_request(self, tenant, receipt):
        self._lock_tenant(tenant)
        return _request(self.connection.execute(
            _REQUEST_ROWS + "WHERE r.tenant_id = %s AND r.id = %s FOR UPDATE OF r",
            (tenant, receipt),
        ).fetchone())

    def _get_active(self, state, tenant, subject):
        self._lock_tenant(tenant)
        return _request(self.connection.execute(
            _REQUEST_ROWS + """
            WHERE r.tenant_id = %s AND r.subject_ref = %s AND r.state = %s
            ORDER BY r.expires_at DESC LIMIT 1 FOR UPDATE OF r
            """, (tenant, subject, state),
        ).fetchone())

    def _save_request(self, request):
        binding = asdict(request.binding)
        binding["scope"] = dict(request.binding.scope)
        binding["lineage_time"] = request.binding.lineage_time.isoformat()
        self.connection.execute("""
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
        verifier = request.verifier
        if verifier is not None:
            changed = self.connection.execute("""
                INSERT INTO auth.recovery_verifier
                    (tenant_id, recovery_request_id, keyed_verifier, issued_at, requester_epoch,
                     consumed_at, revoked_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, recovery_request_id) DO UPDATE SET
                    consumed_at = excluded.consumed_at, revoked_at = excluded.revoked_at
                WHERE recovery_verifier.consumed_at IS NULL AND recovery_verifier.revoked_at IS NULL
            """, (
                request.tenant_id, request.receipt_id, verifier.digest, verifier.issued_at,
                verifier.requester_epoch, verifier.consumed_at, verifier.revoked_at,
            ))
            if changed.rowcount != 1:
                raise psycopg.DatabaseError("Recovery verifier changed during publication")

    def _get_replay(self, operation, tenant, actor, key_digest):
        row = self.connection.execute("""
            SELECT request_digest, receipt_ref, expires_at FROM auth.idempotency_receipt
            WHERE tenant_id = %s AND actor_ref = %s AND operation = %s AND key_digest = %s
        """, (tenant, actor, operation, key_digest)).fetchone()
        if row is not None:
            return Replay(row["request_digest"], str(row["receipt_ref"]), row["expires_at"])
        return None

    def _save_replay(self, operation, tenant, actor, key_digest, replay):
        self.connection.execute("""
            INSERT INTO auth.idempotency_receipt
                (tenant_id, actor_ref, operation, key_digest, request_digest, receipt_ref, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (tenant, actor, operation, key_digest, replay.request_digest, replay.receipt_id, replay.expires_at))

    def _append(self, event):
        self.connection.execute("""
            INSERT INTO audit.event
                (id, tenant_id, occurred_at, event_type, outcome, resource_ref, actor_ref, actor_role,
                 resource_type, action, reason_code, policy_version, after_reference)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            event.event_id, event.tenant_id, event.occurred_at, event.event_type, event.outcome.value,
            event.resource_id, event.actor_id, event.actor_role, event.resource_type, event.action,
            event.reason_code, event.policy_version, event.after_reference,
        ))
        return True

    def _publish_redemption(self, redeemed, account, context, proof, event, now):
        tenant, subject = redeemed.tenant_id, redeemed.subject_id
        password_hash = account["password_hash"]
        if not isinstance(password_hash, str) or "\x00" in password_hash:
            return _recovery_response(503)
        if not self.recovery_proofs.consume(tenant, context, now, redeemed.audit_ref):
            return self._redeem_denied(now)
        self.connection.execute("""
            UPDATE core.user_account SET password_hash = %s, account_version = %s, auth_epoch = %s
            WHERE tenant_id = %s AND id = %s
        """, (password_hash, account["account_version"], account["auth_epoch"], tenant, subject))
        self.connection.execute("""
            UPDATE core.session SET revoked_at = %s
            WHERE tenant_id = %s AND user_id = %s AND revoked_at IS NULL
        """, (now, tenant, subject))
        self._save_request(redeemed)
        self._append(event)
        return _json(200, {"state": "redeemed"})


class _PostgresProofs:
    def __init__(self, handler):
        self.handler = handler

    def _digest(self, material):
        return digest(self.handler.digest_key, material.encode("utf-8", "surrogatepass"), "sha256").hex()

    def resolve(self, headers, proof, now):
        cookie = SimpleCookie()
        try:
            cookie.load(headers.get("cookie", ""))
        except CookieError:
            return None
        context = cookie.get("__Host-Qisha-Recovery")
        csrf = headers.get("x-csrf-token")
        if context is None or not context.value or not csrf or headers.get("sec-fetch-site") not in (None, "same-origin"):
            return None
        row = self.handler.connection.execute("""
            SELECT id, tenant_id, request_ref, subject_ref, scope_ref, keyed_verifier, csrf_digest,
                   origin_binding, purpose, authority_epoch, issued_at
            FROM auth.recovery_proof
            WHERE context_digest = %s AND proof_key_version = 1
              AND consumed_at IS NULL AND revoked_at IS NULL AND issued_at <= %s AND expires_at > %s
        """, (self._digest(f"A-22/context/{context.value}"), now, now)).fetchone()
        if row is None or row["origin_binding"] != headers.get("origin"):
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
        return result.rowcount == 1


def create_postgres_recovery_handler(*, dsn, verifier_key, sessions, clock, current_authority,
                                     decision_reason_codes, request_ttl, hash_password, rate_limit=None):
    """Build the existing HTTP flow over a trusted L2 PostgreSQL broker.

    Hosts supply the same 32-byte or longer secret to each worker and a password
    hasher that returns an encoded text hash. The trusted fixture broker inserts
    proof facts with key version 1. Durable session consumers must check session
    revocation and account epoch against these same database records.
    """
    if not isinstance(verifier_key, bytes) or len(verifier_key) < 32:
        raise ValueError("Recovery verifier key must contain at least 32 bytes")
    if not isinstance(request_ttl, timedelta) or request_ttl <= timedelta(0):
        raise ValueError("Recovery request TTL must be positive")
    if not callable(hash_password):
        raise ValueError("A password hash callable is required")
    return _PostgresRecoveryHandler(
        dsn=dsn, verifier_key=verifier_key, sessions=sessions, clock=clock,
        current_authority=current_authority, decision_reason_codes=decision_reason_codes,
        request_ttl=request_ttl, hash_password=hash_password, rate_limit=rate_limit,
    )
