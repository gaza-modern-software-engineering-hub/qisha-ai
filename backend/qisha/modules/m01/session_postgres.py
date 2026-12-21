"""M01's session lifecycle for the INT-001 PostgreSQL profile."""

from concurrent.futures import CancelledError
from secrets import token_urlsafe

import psycopg
from psycopg.rows import tuple_row

from .authority_postgres import lock_current_session, trusted_csrf_proof
from .contracts import RequestProof, Role, SENSITIVE_ROLES, SessionCheck, TenantLabel
from .session import (
    AuthenticationResult, AuthReasonCode, CookiePolicy, Identity, IssuedSession,
    MfaOption, SessionDescription, SessionPolicy, SessionResolution, SessionStatus,
    _digest, _identified,
)


def _query(sql, statement, parameters):
    with sql.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute(statement, parameters).fetchone()


def _failure(reason, status=SessionStatus.UNAUTHENTICATED):
    return AuthenticationResult(status, reason)


def _verified(check, *args):
    try:
        return check(*args) is True
    except CancelledError:
        raise
    except Exception:
        return False


class PostgresSessionService:
    """Keep pre-sessions, active sessions, and invalidations in PostgreSQL.

    The application and credential transaction factories use separate logins.
    Both must bind the tenant through the existing trusted proof mechanism and
    commit upon normal context exit. Only the credential factory may assert a
    verified identity or factor. It also serves the approved account-state
    effect seam. The reference SessionService is not used in this profile.
    """

    scoped_roles_enabled = True

    def __init__(self, *, policy, open_application, open_credential, authenticate,
                 reauthenticate_identity, verify_factor):
        if not isinstance(policy, SessionPolicy):
            raise ValueError("A complete session policy is required")
        if not all(map(callable, (open_application, open_credential, authenticate, reauthenticate_identity, verify_factor))):
            raise ValueError("Expected trusted M01 transaction and credential ports")
        self.policy = policy
        self.open_application = open_application
        self.open_credential = open_credential
        self.authenticate = authenticate
        self.reauthenticate_identity = reauthenticate_identity
        self.verify_factor = verify_factor

    def _new_session(self, *, pre=False):
        name = "__Host-qisha_pre_session" if pre else "__Host-qisha_session"
        return IssuedSession(token_urlsafe(32), token_urlsafe(32),
                             CookiePolicy(name, "/", None, True, True, self.policy.same_site if pre else "Strict"))

    def _csrf(self, proof):
        if not isinstance(proof, RequestProof):
            return None
        token = trusted_csrf_proof({"origin": proof.origin, "referer": proof.referer,
                                    "sec-fetch-site": proof.fetch_site, "x-csrf-token": proof.token}, self.policy)
        return token if _identified(token) and len(token) <= 256 else None

    def issue_pre_session(self, *, flow_reference=None):
        expected = self.policy.same_site_exception.flow_reference if self.policy.same_site == "Lax" else None
        if flow_reference != expected:
            raise ValueError("The pre-session must use the approved SameSite flow")
        issued = self._new_session(pre=True)
        with self.open_credential() as sql:
            accepted, = _query(sql, "SELECT app.int001_m01_prepare(%s,%s,%s)",
                                (_digest(issued.identifier), _digest(issued.csrf_token), self.policy.pre_session_lifetime))
            if not accepted:
                raise OSError("Pre-session issuance unavailable")
        return issued

    def _record_failed_attempt(self, event_type, reason, status=SessionStatus.UNAUTHENTICATED, *, subject=None):
        try:
            with self.open_credential() as sql:
                recorded, = _query(sql, "SELECT app.int001_m01_record_auth_failure(%s,%s,%s)",
                                   (event_type, reason.value, subject))
            if not recorded:
                return _failure(AuthReasonCode.AUDIT_UNAVAILABLE)
        except (psycopg.Error, OSError):
            return _failure(AuthReasonCode.AUDIT_UNAVAILABLE)
        return _failure(reason, status)

    def sign_in(self, *, pre_session_id, handle, password, proof):
        if not _identified(pre_session_id) or len(pre_session_id) > 256:
            return self._record_failed_attempt("auth.login.failed", AuthReasonCode.PRE_SESSION_INVALID)
        token = self._csrf(proof)
        if token is None:
            return self._record_failed_attempt("auth.login.failed", AuthReasonCode.CSRF_REJECTED, SessionStatus.CSRF_REJECTED)
        try:
            with self.open_credential() as sql:
                consumed, = _query(sql, "SELECT app.int001_m01_consume_pre_session(%s,%s)",
                                    (_digest(pre_session_id), _digest(token)))
            if consumed == "csrf_rejected":
                return self._record_failed_attempt("auth.login.failed", AuthReasonCode.CSRF_REJECTED, SessionStatus.CSRF_REJECTED)
            if consumed != "consumed":
                return self._record_failed_attempt("auth.login.failed", AuthReasonCode.PRE_SESSION_INVALID)
            try:
                identity = self.authenticate(handle, password)
            except CancelledError:
                raise
            except Exception:
                return self._record_failed_attempt("auth.login.failed", AuthReasonCode.INVALID_CREDENTIALS)
            if not isinstance(identity, Identity):
                return self._record_failed_attempt("auth.login.failed", AuthReasonCode.INVALID_CREDENTIALS)
            pending = identity.role in SENSITIVE_ROLES
            if pending and self.policy.mfa_option is MfaOption.DISABLED:
                return self._record_failed_attempt("auth.login.failed", AuthReasonCode.MFA_POLICY_DENIED)
            issued = self._new_session()
            with self.open_credential() as sql:
                db_id, = _query(sql, "SELECT app.int001_m01_issue(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                                (identity.tenant_id, identity.user_id, identity.auth_epoch, identity.role.value,
                                 _digest(issued.identifier), _digest(issued.csrf_token), self.policy.idle_lifetime,
                                 self.policy.absolute_lifetime, pending))
            if db_id is None:
                return self._record_failed_attempt("auth.login.failed", AuthReasonCode.INVALID_CREDENTIALS)
            return AuthenticationResult(SessionStatus.MFA_PENDING if pending else SessionStatus.ACTIVE,
                                        session=issued, identity=identity)
        except (psycopg.Error, OSError):
            return _failure(AuthReasonCode.AUDIT_UNAVAILABLE)

    def _transition(self, identifier, proof, *, pending, password=None, factor_proof=None):
        event_type = "auth.mfa.failed" if pending else "auth.reauth.failed"
        token = self._csrf(proof)
        if token is None:
            return self._record_failed_attempt(event_type, AuthReasonCode.CSRF_REJECTED, SessionStatus.CSRF_REJECTED)
        if not _identified(identifier) or len(identifier) > 256:
            return self._record_failed_attempt(event_type, AuthReasonCode.ROLE_INVALID)
        proof_digests = _digest(identifier), _digest(token)
        try:
            with self.open_credential() as sql:
                row = _query(sql, "SELECT * FROM app.int001_m01_verify_target(%s,%s,%s)", (*proof_digests, pending))
            if row is None:
                return self._record_failed_attempt(event_type, AuthReasonCode.ROLE_INVALID)
            tenant, session, subject, epoch, role = row
            identity = Identity(str(tenant), str(subject), Role(role), epoch)
            if not pending and not _verified(self.reauthenticate_identity, identity, password):
                return self._record_failed_attempt(event_type, AuthReasonCode.REAUTH_REJECTED,
                                                   SessionStatus.REAUTH_REQUIRED, subject=subject)
            needs_factor = pending or identity.role in SENSITIVE_ROLES
            can_verify_factor = self.policy.mfa_option is not MfaOption.DISABLED and factor_proof is not None
            verified_factor = can_verify_factor and _verified(self.verify_factor, identity, self.policy.mfa_option, factor_proof)
            if needs_factor and not verified_factor:
                return self._record_failed_attempt(event_type, AuthReasonCode.MFA_REJECTED, subject=subject)
            issued = self._new_session()
            with self.open_credential() as sql:
                rotated, = _query(sql, "SELECT app.int001_m01_rotate(%s,%s,%s,%s,%s,%s,%s,%s)",
                                  (*proof_digests, session, _digest(issued.identifier), _digest(issued.csrf_token),
                                   pending, None if pending else self.policy.reauthentication_window, verified_factor))
            if not rotated:
                return self._record_failed_attempt(event_type, AuthReasonCode.ROLE_INVALID, subject=subject)
            return AuthenticationResult(SessionStatus.ACTIVE, session=issued, identity=identity)
        except (psycopg.Error, OSError):
            return _failure(AuthReasonCode.AUDIT_UNAVAILABLE)

    def complete_mfa(self, identifier, factor_proof, proof):
        return self._transition(identifier, proof, pending=True, factor_proof=factor_proof)

    def reauthenticate(self, identifier, password, proof, *, factor_proof=None):
        return self._transition(identifier, proof, pending=False, password=password, factor_proof=factor_proof)

    def switch_role(self, identifier, target_role, proof, *, factor_proof=None):
        if not isinstance(target_role, Role) or not _identified(identifier):
            return _failure(AuthReasonCode.ROLE_INVALID)
        if target_role in SENSITIVE_ROLES and self.policy.mfa_option is MfaOption.DISABLED:
            return _failure(AuthReasonCode.MFA_POLICY_DENIED)
        token = self._csrf(proof)
        if token is None:
            return _failure(AuthReasonCode.CSRF_REJECTED, SessionStatus.CSRF_REJECTED)
        if target_role in SENSITIVE_ROLES and factor_proof is not None:
            identity = self.current(identifier, allow_scoped=True)
            if identity is None or not _verified(self.verify_factor, identity, self.policy.mfa_option, factor_proof):
                return _failure(AuthReasonCode.MFA_REJECTED)
        issued = self._new_session()
        try:
            with self.open_application(identifier) as sql:
                status, = _query(sql, "SELECT app.int001_switch_role(%s,%s,%s,%s,%s)",
                                 (identifier, token, target_role.value, _digest(issued.identifier), _digest(issued.csrf_token)))
                if status == "active":
                    actor = lock_current_session(sql, issued.identifier)
                    if actor is None:
                        # A role can expire while rotating. Abort the write.
                        raise OSError("The rotated session is no longer current")
            if status == "active":
                return AuthenticationResult(SessionStatus.ACTIVE, session=issued, identity=self._identity(actor))
            if status == "reauth_required":
                return _failure(AuthReasonCode.REAUTH_REJECTED, SessionStatus.REAUTH_REQUIRED)
            if status == "csrf_rejected":
                return _failure(AuthReasonCode.CSRF_REJECTED, SessionStatus.CSRF_REJECTED)
            return _failure(AuthReasonCode.ROLE_INVALID)
        except (psycopg.Error, OSError):
            return _failure(AuthReasonCode.AUDIT_UNAVAILABLE)

    @staticmethod
    def _identity(actor):
        return Identity(actor.tenant_id, actor.user_id, actor.role, actor.auth_epoch)

    def resolve(self, identifier, *, allow_scoped=False):
        if _identified(identifier) and len(identifier) <= 256:
            with self.open_application(identifier) as sql:
                # Refreshing idle expiry is a writer. Take the exclusive fence
                # before the read so there is no shared-to-exclusive upgrade.
                _query(sql, "SELECT app.int001_touch_session(%s)", (identifier,))
                actor = lock_current_session(sql, identifier)
                if actor is not None and (allow_scoped or actor.covers((None, None, None))):
                    return SessionResolution(SessionStatus.ACTIVE, self._identity(actor))
        return SessionResolution(SessionStatus.UNAUTHENTICATED)

    def current(self, identifier, *, allow_scoped=False):
        return self.resolve(identifier, allow_scoped=allow_scoped).identity

    def describe(self, identifier, csrf_token):
        """Return the current session projection from the canonical authority."""
        if not _identified(identifier) or len(identifier) > 256:
            return None
        if not _identified(csrf_token) or len(csrf_token) > 256:
            csrf_token = None
        with self.open_application(identifier) as sql:
            row = _query(sql, "SELECT * FROM app.int001_describe_session(%s,%s)",
                         (identifier, csrf_token))
        if row is None:
            return None
        tenant, user, epoch, role, available, label, csrf_valid = row
        return SessionDescription(
            identity=Identity(str(tenant), str(user), Role(role), epoch),
            available_roles=tuple(Role(value) for value in available),
            tenant_label=TenantLabel(privacy_level="L2", synthetic=True, display_name=label),
            csrf_token=csrf_token if csrf_valid else None,
        )

    def check_unsafe(self, identifier, proof, *, allow_scoped=False):
        if not _identified(identifier) or len(identifier) > 256:
            return SessionCheck.UNAUTHENTICATED
        with self.open_application(identifier) as sql:
            actor = lock_current_session(sql, identifier)
            if actor is None or (not allow_scoped and not actor.covers((None, None, None))):
                return SessionCheck.UNAUTHENTICATED
            valid, = _query(sql, "SELECT app.int001_csrf_valid(%s,%s)", (identifier, self._csrf(proof)))
            return SessionCheck.ALLOWED if valid else SessionCheck.CSRF_REJECTED

    def logout(self, identifier, proof):
        """Invalidate the current browser session in the authority transaction."""
        if not _identified(identifier) or len(identifier) > 256:
            return "unauthenticated"
        with self.open_application(identifier) as sql:
            status, = _query(sql, "SELECT app.int001_logout(%s,%s)", (identifier, self._csrf(proof)))
        return status

    def revoke_others(self, identifier, proof=None):
        """S-08 on PostgreSQL: keep current, revoke others, step-up gated."""
        if not _identified(identifier) or len(identifier) > 256:
            return None
        with self.open_application(identifier) as sql:
            revoked, = _query(
                sql, "SELECT app.int001_revoke_others(%s,%s)",
                (identifier, self._csrf(proof)))
        return revoked

    def role_covers(self, actor, scope=None):
        identifier = getattr(actor, "session_id", None)
        if not _identified(identifier):
            return False
        with self.open_application(identifier) as sql:
            current = lock_current_session(sql, identifier)
            return (current is not None
                    and (current.tenant_id, current.user_id, current.role, current.auth_epoch)
                    == (actor.tenant_id, actor.user_id, actor.active_role, actor.auth_epoch)
                    and current.covers(scope or (None, None, None)))

    def invalidate_account(self, *, tenant_id, user_id, expected_epoch, remains_active, decision_reference):
        """Apply the approved security-state effect through the credential login."""
        with self.open_credential() as sql:
            changed, = _query(sql, "SELECT app.int001_m01_invalidate_account(%s,%s,%s,%s,%s)",
                              (tenant_id, user_id, expected_epoch, remains_active, decision_reference))
        return changed
