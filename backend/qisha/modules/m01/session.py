"""Local in-memory session contract. HTTP and database adapters are separate work.

The service models the approved server-side session direction: opaque rotating
identifiers, a synchronizer CSRF token, Origin and Fetch Metadata checks,
per-request identity revalidation, explicit revocation and step-up freshness.
It returns typed outcomes so a future API layer can map them without coupling
the domain contract to an HTTP framework.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from threading import RLock
from urllib.parse import urlsplit

from qisha.modules.m01.contracts import RequestProof, Role, SENSITIVE_ROLES, SessionCheck
from qisha.modules.m01.recovery_proof import LocalRecoveryProofs
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome


class MfaOption(Enum):
    """Approved MFA families. SMS and production method selection are excluded."""

    DISABLED = "disabled"
    TOTP = "totp"
    WEBAUTHN = "webauthn"


class SessionStatus(str, Enum):
    """Typed local outcome; external HTTP mapping stays in the future API layer.

    ACTIVE -> authenticated. UNAUTHENTICATED and MFA_PENDING -> uniform 401.
    CSRF_REJECTED -> 403 csrf_rejected. REAUTH_REQUIRED -> 403 reauth_required.
    """

    ACTIVE = "active"
    UNAUTHENTICATED = "unauthenticated"
    MFA_PENDING = "mfa_pending"
    CSRF_REJECTED = "csrf_rejected"
    REAUTH_REQUIRED = "reauth_required"


class AuthReasonCode(str, Enum):
    """Closed internal reason codes; external responses stay non-enumerating."""

    INVALID_CREDENTIALS = "invalid_credentials"
    PRE_SESSION_INVALID = "pre_session_invalid"
    CSRF_REJECTED = "csrf_rejected"
    MFA_REJECTED = "mfa_rejected"
    MFA_POLICY_DENIED = "mfa_policy_denied"
    REAUTH_REJECTED = "reauth_rejected"
    SESSION_EXPIRED = "session_expired"
    IDENTITY_CHANGED = "identity_changed"
    ROLE_INVALID = "role_invalid"
    SESSION_REVOKED = "session_revoked"
    AUDIT_UNAVAILABLE = "audit_unavailable"


class AuthEventType(str, Enum):
    SIGN_IN = "auth.sign_in"
    MFA = "auth.mfa"
    REAUTH = "auth.reauth"
    CSRF = "auth.csrf"
    SESSION = "auth.session"
    ROLE_SWITCHED = "auth.role_switched"


@dataclass(frozen=True, kw_only=True)
class SameSiteException:
    """A documented, specifically authorized Lax-flow exception under OD-18.

    Local code can verify that references are present, not that an institution
    granted them. Missing references fail closed; an empty exception is never
    created implicitly.
    """

    flow_reference: str
    authorization_reference: str
    independent_test_reference: str

    def __post_init__(self):
        for value in (self.flow_reference, self.authorization_reference,
                      self.independent_test_reference):
            if not _identified(value):
                raise ValueError("A SameSite exception requires documented references")


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _origin_of(url):
    if not _identified(url) or any(ord(char) < 32 for char in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None:
            return None
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            return None
        port = parts.port
    except ValueError:
        return None
    hostname = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"https://{hostname}:{port}" if port not in (None, 443) else f"https://{hostname}"


def _referer_origin(url):
    """Extract an origin from a full Referer URL for the documented fallback.

    Paths and queries are expected in a Referer. Credentials, fragments and
    non-HTTPS schemes are rejected so the fallback cannot be redirected.
    """
    if not _identified(url) or any(ord(char) < 32 for char in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None:
            return None
        if parts.fragment:
            return None
        port = parts.port
    except ValueError:
        return None
    hostname = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"https://{hostname}:{port}" if port not in (None, 443) else f"https://{hostname}"


@dataclass(frozen=True, kw_only=True)
class SessionPolicy:
    idle_lifetime: timedelta
    absolute_lifetime: timedelta
    pre_session_lifetime: timedelta
    reauthentication_window: timedelta
    mfa_option: MfaOption
    http_only: bool
    secure: bool
    same_site: str
    same_site_exception: SameSiteException | None
    allowed_origins: frozenset[str]
    allow_referer_fallback: bool
    referer_fallback_reference: str | None

    def __post_init__(self):
        lifetimes = (self.idle_lifetime, self.absolute_lifetime,
                     self.pre_session_lifetime, self.reauthentication_window)
        if any(not isinstance(value, timedelta) or value <= timedelta(0) for value in lifetimes):
            raise ValueError("Session lifetimes and reauthentication window must be positive")
        if self.absolute_lifetime < self.idle_lifetime:
            raise ValueError("Absolute lifetime cannot be shorter than idle lifetime")
        if not isinstance(self.mfa_option, MfaOption):
            raise ValueError("MFA option must be specified")
        if self.http_only is not True or self.secure is not True:
            raise ValueError("Session cookies require HttpOnly and Secure")
        if self.same_site not in ("Strict", "Lax"):
            raise ValueError("Only the approved SameSite policies are supported")
        if self.same_site == "Strict" and self.same_site_exception is not None:
            raise ValueError("A Strict policy must not carry a dormant Lax exception")
        if self.same_site == "Lax" and not isinstance(self.same_site_exception, SameSiteException):
            raise ValueError("Lax requires a documented, authorized exception")
        if type(self.allow_referer_fallback) is not bool:
            raise ValueError("Specify the Referer fallback policy")
        if self.allow_referer_fallback:
            if not _identified(self.referer_fallback_reference):
                raise ValueError("Referer fallback requires a documented authorization reference")
        elif self.referer_fallback_reference is not None:
            raise ValueError("A disabled fallback must not carry a reference")
        origins = frozenset(self.allowed_origins)
        if not origins or any(origin != _origin_of(origin) for origin in origins):
            raise ValueError("Specify canonical HTTPS origins")
        object.__setattr__(self, "allowed_origins", origins)


@dataclass(frozen=True)
class Identity:
    tenant_id: str
    user_id: str
    role: Role
    auth_epoch: int

    def __post_init__(self):
        if not _identified(self.tenant_id) or not _identified(self.user_id):
            raise ValueError("Identity requires printable tenant and user identifiers")
        if not isinstance(self.role, Role):
            raise ValueError("Identity requires an approved role")
        if type(self.auth_epoch) is not int or self.auth_epoch < 1:
            raise ValueError("Identity requires a current authentication epoch")


@dataclass(frozen=True)
class CookiePolicy:
    name: str
    path: str
    domain: None
    http_only: bool
    secure: bool
    same_site: str


@dataclass(frozen=True)
class IssuedSession:
    identifier: str = field(repr=False)
    csrf_token: str = field(repr=False)
    cookie: CookiePolicy


@dataclass(frozen=True)
class AuthenticationResult:
    """Typed result of sign-in, factor completion, re-authentication or switching."""

    status: SessionStatus
    reason_code: AuthReasonCode | None = None
    session: IssuedSession | None = None
    identity: Identity | None = None

    def __post_init__(self):
        if not isinstance(self.status, SessionStatus):
            raise ValueError("Authentication status must be typed")
        if self.status in (SessionStatus.ACTIVE, SessionStatus.MFA_PENDING):
            if self.session is None or self.identity is None:
                raise ValueError("A pending or active result requires a session and identity")
        elif self.session is not None or self.identity is not None:
            raise ValueError("A failed result must not expose a session or identity")


@dataclass(frozen=True)
class SessionResolution:
    status: SessionStatus
    identity: Identity | None = None

    def __post_init__(self):
        if not isinstance(self.status, SessionStatus):
            raise ValueError("Session status must be typed")
        if (self.status is SessionStatus.ACTIVE) != (self.identity is not None):
            raise ValueError("Only an active resolution carries an identity")


@dataclass(frozen=True)
class _Session:
    csrf_digest: bytes = field(repr=False)
    issued_at: datetime
    seen_at: datetime
    identity: Identity | None
    mfa_pending: bool
    reauthenticated_at: datetime | None
    flow_reference: str | None = None
    step_up_factor_verified: bool = False


def _digest(value):
    return sha256(value.encode("utf-8")).digest()


class SessionService:
    """Authenticate and revalidate using injected, current identity facts.

    The identity lookup returns None for an inactive account, tenant or role.
    This store is process-local. Its lock serializes token consumption and
    rotation within one instance, without providing a database transaction.
    Audit events are sanitized contracts; durable audit storage is not here.
    """

    def __init__(self, *, policy, clock, current_identity, authenticate,
                 reauthenticate_identity, verify_factor, record_event,
                 assigned_roles=None):
        if not isinstance(policy, SessionPolicy):
            raise ValueError("A complete session policy is required")
        if not callable(record_event):
            raise ValueError("An audit event recorder is required")
        self._policy = policy
        self._clock = clock
        self._current_identity = current_identity
        self._authenticate = authenticate
        self._reauthenticate_identity = reauthenticate_identity
        self._verify_factor = verify_factor
        self._record_event = record_event
        self._assigned_roles = assigned_roles
        self._pre_sessions = {}
        self._sessions = {}
        self._lock = RLock()

    def _issue(self, store, now, *, identity, mfa_pending, issued_at, reauthenticated_at,
               flow_reference=None, step_up_factor_verified=False):
        identifier = token_urlsafe(32)
        csrf_token = token_urlsafe(32)
        store[_digest(identifier)] = _Session(
            _digest(csrf_token), issued_at, now, identity, mfa_pending,
            reauthenticated_at, flow_reference, step_up_factor_verified,
        )
        prefix = "__Host-qisha_pre_session" if identity is None else "__Host-qisha_session"
        same_site = self._policy.same_site
        if identity is not None:
            # The documented Lax exception is scoped to the pre-session login
            # flow only. Authenticated session cookies always stay Strict.
            same_site = "Strict"
        cookie = CookiePolicy(prefix, "/", None, self._policy.http_only, self._policy.secure,
                              same_site)
        return IssuedSession(identifier, csrf_token, cookie)

    def _event(self, *, now, event_type, outcome, action, identity=None,
               reason_code=None, session_reference=None, before_reference=None,
               after_reference=None, coi_result=None):
        return AuditEvent(
            event_id=token_urlsafe(16),
            occurred_at=now,
            event_type=event_type.value,
            tenant_id=identity.tenant_id if identity else None,
            actor_id=identity.user_id if identity else None,
            actor_role=identity.role.value if identity else None,
            resource_type="session",
            resource_id=session_reference,
            action=action,
            outcome=outcome,
            reason_code=reason_code.value if reason_code else None,
            policy_version="session-contract-1.0.0",
            reference=None,
            before_reference=before_reference,
            after_reference=after_reference,
            coi_result=coi_result,
            versions=(),
        )

    def _emit(self, event):
        try:
            self._record_event(event)
            return True
        except Exception:
            return False

    @staticmethod
    def _reference(identifier):
        return sha256(identifier.encode("utf-8")).hexdigest()[:16] if isinstance(identifier, str) else None

    def issue_pre_session(self, *, flow_reference=None):
        with self._lock:
            now = self._clock()
            if self._policy.same_site == "Lax":
                exception = self._policy.same_site_exception
                if flow_reference != exception.flow_reference:
                    raise ValueError("The Lax exception is scoped to its documented flow")
            elif flow_reference is not None:
                raise ValueError("A Strict policy does not accept a Lax flow reference")
            return self._issue(self._pre_sessions, now, identity=None, mfa_pending=False,
                               issued_at=now, reauthenticated_at=None,
                               flow_reference=flow_reference)

    def _valid_proof(self, record, proof):
        if not isinstance(proof, RequestProof):
            return False
        if (record.identity is None and self._policy.same_site == "Lax"
                and record.flow_reference
                != self._policy.same_site_exception.flow_reference):
            return False
        origin = proof.origin
        if origin is None and self._policy.allow_referer_fallback:
            origin = _referer_origin(proof.referer)
        return (origin in self._policy.allowed_origins
                and proof.fetch_site in (None, "same-origin", "none")
                and _identified(proof.token)
                and compare_digest(record.csrf_digest, _digest(proof.token)))

    def _inspect_locked(self, identifier, now):
        if not _identified(identifier):
            return None, None, SessionStatus.UNAUTHENTICATED
        key = _digest(identifier)
        record = self._sessions.get(key)
        if record is None:
            return key, None, SessionStatus.UNAUTHENTICATED
        identity = record.identity
        if (now >= record.issued_at + self._policy.absolute_lifetime
                or now >= record.seen_at + self._policy.idle_lifetime):
            del self._sessions[key]
            self._emit(self._event(
                now=now, event_type=AuthEventType.SESSION, outcome=AuditOutcome.FAILED,
                action="session_check", identity=identity,
                reason_code=AuthReasonCode.SESSION_EXPIRED,
                session_reference=self._reference(identifier),
            ))
            return key, None, SessionStatus.UNAUTHENTICATED
        try:
            current = self._current_identity(identity.tenant_id, identity.user_id)
        except Exception:
            current = None
        account_current = (
            isinstance(current, Identity)
            and (current.tenant_id, current.user_id, current.auth_epoch)
            == (identity.tenant_id, identity.user_id, identity.auth_epoch)
        )
        if not account_current:
            del self._sessions[key]
            self._emit(self._event(
                now=now, event_type=AuthEventType.SESSION, outcome=AuditOutcome.FAILED,
                action="session_check", identity=identity,
                reason_code=AuthReasonCode.IDENTITY_CHANGED,
                session_reference=self._reference(identifier),
            ))
            return key, None, SessionStatus.UNAUTHENTICATED
        role_current = current.role == identity.role
        if callable(self._assigned_roles):
            try:
                roles = self._assigned_roles(identity)
                role_current = (role_current
                                and isinstance(roles, (frozenset, set, tuple, list))
                                and identity.role in roles)
            except Exception:
                role_current = False
        if not role_current:
            del self._sessions[key]
            self._emit(self._event(
                now=now, event_type=AuthEventType.SESSION, outcome=AuditOutcome.FAILED,
                action="session_check", identity=identity,
                reason_code=AuthReasonCode.ROLE_INVALID,
                session_reference=self._reference(identifier),
            ))
            return key, None, SessionStatus.UNAUTHENTICATED
        if record.mfa_pending:
            return key, record, SessionStatus.MFA_PENDING
        return key, record, SessionStatus.ACTIVE

    def sign_in(self, *, pre_session_id, handle, password, proof):
        with self._lock:
            now = self._clock()
            if not _identified(pre_session_id):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.SIGN_IN, outcome=AuditOutcome.FAILED,
                    action="sign_in", reason_code=AuthReasonCode.PRE_SESSION_INVALID,
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.PRE_SESSION_INVALID)
            key = _digest(pre_session_id)
            record = self._pre_sessions.get(key)
            if (record is None
                    or not now < record.issued_at + self._policy.pre_session_lifetime):
                self._pre_sessions.pop(key, None)
                self._emit(self._event(
                    now=now, event_type=AuthEventType.SIGN_IN, outcome=AuditOutcome.FAILED,
                    action="sign_in", reason_code=AuthReasonCode.PRE_SESSION_INVALID,
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.PRE_SESSION_INVALID)
            if not self._valid_proof(record, proof):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.CSRF, outcome=AuditOutcome.DENIED,
                    action="sign_in", reason_code=AuthReasonCode.CSRF_REJECTED,
                ))
                return AuthenticationResult(SessionStatus.CSRF_REJECTED,
                                            AuthReasonCode.CSRF_REJECTED)
            del self._pre_sessions[key]
            try:
                identity = self._authenticate(handle, password)
            except Exception:
                identity = None
            if (not isinstance(identity, Identity)
                    or self._current_identity(identity.tenant_id, identity.user_id) != identity):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.SIGN_IN, outcome=AuditOutcome.FAILED,
                    action="sign_in", reason_code=AuthReasonCode.INVALID_CREDENTIALS,
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.INVALID_CREDENTIALS)
            if identity.role in SENSITIVE_ROLES and self._policy.mfa_option is MfaOption.DISABLED:
                self._emit(self._event(
                    now=now, event_type=AuthEventType.SIGN_IN, outcome=AuditOutcome.FAILED,
                    action="sign_in", identity=identity,
                    reason_code=AuthReasonCode.MFA_POLICY_DENIED,
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.MFA_POLICY_DENIED)
            pending = identity.role in SENSITIVE_ROLES
            issued = self._issue(self._sessions, now, identity=identity, mfa_pending=pending,
                                 issued_at=now, reauthenticated_at=None)
            event = self._event(
                now=now, event_type=AuthEventType.SIGN_IN, outcome=AuditOutcome.SUCCEEDED,
                action="sign_in", identity=identity,
                session_reference=self._reference(issued.identifier),
            )
            if not self._emit(event):
                del self._sessions[_digest(issued.identifier)]
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.AUDIT_UNAVAILABLE)
            return AuthenticationResult(
                SessionStatus.MFA_PENDING if pending else SessionStatus.ACTIVE,
                session=issued, identity=identity,
            )

    def resolve(self, identifier):
        with self._lock:
            now = self._clock()
            key, record, status = self._inspect_locked(identifier, now)
            if status is not SessionStatus.ACTIVE:
                return SessionResolution(status)
            self._sessions[key] = replace(record, seen_at=now)
            return SessionResolution(SessionStatus.ACTIVE, record.identity)

    def current(self, identifier):
        """Convenience accessor; resolve() is the typed contract."""
        return self.resolve(identifier).identity

    @staticmethod
    def recovery_proof_store(records):
        """Bind server-owned L2 proof contexts to the protected M01 adapter."""
        return LocalRecoveryProofs(records)

    @contextmanager
    def credential_change(self):
        """Fence local sign-in and session checks across an account credential update."""
        with self._lock:
            yield

    def has_current_identity(self, tenant_id, user_id, role, auth_epoch):
        """Revalidate a previously bound actor without requiring their session."""
        with self._lock:
            try:
                identity = self._current_identity(tenant_id, user_id)
                return (
                    isinstance(identity, Identity)
                    and (identity.tenant_id, identity.user_id, identity.role, identity.auth_epoch)
                    == (tenant_id, user_id, role, auth_epoch)
                    and (not callable(self._assigned_roles)
                         or role in self._assigned_roles(identity))
                )
            except Exception:
                return False

    def check_unsafe(self, identifier, proof):
        with self._lock:
            now = self._clock()
            key, record, status = self._inspect_locked(identifier, now)
            if status is not SessionStatus.ACTIVE:
                return (SessionCheck.MFA_PENDING if status is SessionStatus.MFA_PENDING
                        else SessionCheck.UNAUTHENTICATED)
            if not self._valid_proof(record, proof):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.CSRF, outcome=AuditOutcome.DENIED,
                    action="unsafe_request", identity=record.identity,
                    reason_code=AuthReasonCode.CSRF_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return SessionCheck.CSRF_REJECTED
            self._sessions[key] = replace(record, seen_at=now)
            return SessionCheck.ALLOWED

    def complete_mfa(self, identifier, factor_proof, proof):
        with self._lock:
            now = self._clock()
            key, record, status = self._inspect_locked(identifier, now)
            if status is not SessionStatus.MFA_PENDING or record is None:
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.MFA_REJECTED)
            if not self._valid_proof(record, proof):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.CSRF, outcome=AuditOutcome.DENIED,
                    action="complete_mfa", identity=record.identity,
                    reason_code=AuthReasonCode.CSRF_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.CSRF_REJECTED,
                                            AuthReasonCode.CSRF_REJECTED)
            try:
                verified = self._verify_factor(record.identity, self._policy.mfa_option, factor_proof)
            except Exception:
                verified = False
            if not verified:
                self._emit(self._event(
                    now=now, event_type=AuthEventType.MFA, outcome=AuditOutcome.FAILED,
                    action="complete_mfa", identity=record.identity,
                    reason_code=AuthReasonCode.MFA_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.MFA_REJECTED)
            issued = self._issue(self._sessions, now, identity=record.identity, mfa_pending=False,
                                 issued_at=record.issued_at, reauthenticated_at=None)
            event = self._event(
                now=now, event_type=AuthEventType.MFA, outcome=AuditOutcome.SUCCEEDED,
                action="complete_mfa", identity=record.identity,
                session_reference=self._reference(issued.identifier),
            )
            if not self._emit(event):
                del self._sessions[_digest(issued.identifier)]
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.AUDIT_UNAVAILABLE)
            del self._sessions[key]
            return AuthenticationResult(SessionStatus.ACTIVE, session=issued,
                                        identity=record.identity)

    def reauthenticate(self, identifier, password, proof, *, factor_proof=None):
        """Rotate after a verifier confirms the same identity and configured factor."""
        with self._lock:
            now = self._clock()
            key, record, status = self._inspect_locked(identifier, now)
            if status is not SessionStatus.ACTIVE or record is None:
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.REAUTH_REJECTED)
            if not self._valid_proof(record, proof):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.CSRF, outcome=AuditOutcome.DENIED,
                    action="reauthenticate", identity=record.identity,
                    reason_code=AuthReasonCode.CSRF_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.CSRF_REJECTED,
                                            AuthReasonCode.CSRF_REJECTED)
            identity = record.identity
            factor_verified = False
            try:
                verified = self._reauthenticate_identity(identity, password)
                if (verified and self._policy.mfa_option is not MfaOption.DISABLED
                        and (identity.role in SENSITIVE_ROLES or factor_proof is not None)):
                    factor_verified = self._verify_factor(identity, self._policy.mfa_option, factor_proof) is True
                    verified = factor_verified
            except Exception:
                verified = False
            if not verified:
                self._emit(self._event(
                    now=now, event_type=AuthEventType.REAUTH, outcome=AuditOutcome.FAILED,
                    action="reauthenticate", identity=identity,
                    reason_code=AuthReasonCode.REAUTH_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.REAUTH_REJECTED)
            issued = self._issue(self._sessions, now, identity=identity, mfa_pending=False,
                                 issued_at=record.issued_at, reauthenticated_at=now,
                                 step_up_factor_verified=factor_verified)
            event = self._event(
                now=now, event_type=AuthEventType.REAUTH, outcome=AuditOutcome.SUCCEEDED,
                action="reauthenticate", identity=identity,
                session_reference=self._reference(issued.identifier),
            )
            if not self._emit(event):
                del self._sessions[_digest(issued.identifier)]
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.AUDIT_UNAVAILABLE)
            del self._sessions[key]
            return AuthenticationResult(SessionStatus.ACTIVE, session=issued, identity=identity)

    def switch_role(self, identifier, target_role, proof, *, factor_proof=None):
        """Explicit role switch: validate current assignment, rotate and audit.

        SoD is evaluated on the person elsewhere; this method never changes the
        user identifier or authentication epoch. A sensitive target requires a
        fresh step-up with an explicitly verified factor. The factor may be
        verified at reauthentication or provided during this switch. The caller supplies current
        role assignments, re-read from authoritative state for every switch.
        """
        with self._lock:
            now = self._clock()
            key, record, status = self._inspect_locked(identifier, now)
            if status is not SessionStatus.ACTIVE or record is None:
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.ROLE_INVALID)
            if not self._valid_proof(record, proof):
                self._emit(self._event(
                    now=now, event_type=AuthEventType.CSRF, outcome=AuditOutcome.DENIED,
                    action="role_switch", identity=record.identity,
                    reason_code=AuthReasonCode.CSRF_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.CSRF_REJECTED,
                                            AuthReasonCode.CSRF_REJECTED)
            target = target_role if isinstance(target_role, Role) else None
            try:
                roles = self._assigned_roles(record.identity) if callable(self._assigned_roles) else None
                roles = frozenset(roles) if roles is not None else frozenset()
            except Exception:
                roles = frozenset()
            if target is None or target not in roles:
                self._emit(self._event(
                    now=now, event_type=AuthEventType.ROLE_SWITCHED, outcome=AuditOutcome.FAILED,
                    action="role_switch", identity=record.identity,
                    reason_code=AuthReasonCode.ROLE_INVALID,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.ROLE_INVALID)
            if target in SENSITIVE_ROLES and self._policy.mfa_option is MfaOption.DISABLED:
                self._emit(self._event(
                    now=now, event_type=AuthEventType.ROLE_SWITCHED, outcome=AuditOutcome.FAILED,
                    action="role_switch", identity=record.identity,
                    reason_code=AuthReasonCode.MFA_POLICY_DENIED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.MFA_POLICY_DENIED)
            fresh = (record.reauthenticated_at is not None
                     and now < record.reauthenticated_at + self._policy.reauthentication_window)
            if target in SENSITIVE_ROLES and not fresh:
                self._emit(self._event(
                    now=now, event_type=AuthEventType.ROLE_SWITCHED, outcome=AuditOutcome.FAILED,
                    action="role_switch", identity=record.identity,
                    reason_code=AuthReasonCode.REAUTH_REJECTED,
                    session_reference=self._reference(identifier),
                ))
                return AuthenticationResult(SessionStatus.REAUTH_REQUIRED,
                                            AuthReasonCode.REAUTH_REJECTED)
            if target in SENSITIVE_ROLES:
                factor_verified = factor_proof is None and record.step_up_factor_verified
                if factor_proof is not None:
                    try:
                        factor_verified = self._verify_factor(
                            record.identity, self._policy.mfa_option, factor_proof
                        ) is True
                    except Exception:
                        factor_verified = False
                if not factor_verified:
                    self._emit(self._event(
                        now=now, event_type=AuthEventType.ROLE_SWITCHED,
                        outcome=AuditOutcome.FAILED, action="role_switch",
                        identity=record.identity,
                        reason_code=AuthReasonCode.MFA_REJECTED,
                        session_reference=self._reference(identifier),
                    ))
                    return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                                AuthReasonCode.MFA_REJECTED)
            switched = replace(record.identity, role=target)
            issued = self._issue(self._sessions, now, identity=switched, mfa_pending=False,
                                 issued_at=record.issued_at,
                                 reauthenticated_at=record.reauthenticated_at)
            event = self._event(
                now=now, event_type=AuthEventType.ROLE_SWITCHED, outcome=AuditOutcome.SUCCEEDED,
                action="role_switch", identity=switched,
                session_reference=self._reference(issued.identifier),
                before_reference=f"role:{record.identity.role.value}",
                after_reference=f"role:{target.value}",
            )
            if not self._emit(event):
                del self._sessions[_digest(issued.identifier)]
                return AuthenticationResult(SessionStatus.UNAUTHENTICATED,
                                            AuthReasonCode.AUDIT_UNAVAILABLE)
            del self._sessions[key]
            return AuthenticationResult(SessionStatus.ACTIVE, session=issued, identity=switched)

    def has_fresh_step_up(self, identifier):
        with self._lock:
            now = self._clock()
            _, record, status = self._inspect_locked(identifier, now)
            return bool(status is SessionStatus.ACTIVE and record is not None
                        and record.reauthenticated_at is not None
                        and now < record.reauthenticated_at + self._policy.reauthentication_window)

    def revoke_session(self, identifier, *, actor=None):
        if actor is not None and not isinstance(actor, Identity):
            raise ValueError("A revocation actor must be a current identity")
        with self._lock:
            if not _identified(identifier):
                return False
            key = _digest(identifier)
            record = self._sessions.get(key)
            if record is None:
                return False
            if (actor is not None and record.identity is not None
                    and actor.tenant_id != record.identity.tenant_id):
                raise ValueError("A revocation actor must belong to the session tenant")
            del self._sessions[key]
            self._emit(self._event(
                now=self._clock(), event_type=AuthEventType.SESSION,
                outcome=AuditOutcome.SUCCEEDED, action="revoke_session",
                identity=actor, reason_code=AuthReasonCode.SESSION_REVOKED,
                session_reference=self._reference(identifier),
            ))
            return True

    def revoke_account(self, tenant_id, user_id, *, actor=None):
        return self._revoke_identity_sessions(tenant_id, user_id, actor, "revoke_account")

    def revoke_role(self, tenant_id, user_id, role, *, actor=None):
        """Revoke sessions bound to one role on one tenant account."""
        if not isinstance(role, Role):
            raise ValueError("A role revocation requires a known role")
        return self._revoke_identity_sessions(tenant_id, user_id, actor, "revoke_role", role=role)

    def _revoke_identity_sessions(self, tenant_id, user_id, actor, action, *, role=None):
        if actor is not None and not isinstance(actor, Identity):
            raise ValueError("A revocation actor must be a current identity")
        if actor is not None and actor.tenant_id != tenant_id:
            raise ValueError("A revocation actor must belong to the account tenant")
        with self._lock:
            now = self._clock()
            keys = [key for key, record in self._sessions.items()
                    if record.identity is not None
                    and (record.identity.tenant_id, record.identity.user_id) == (tenant_id, user_id)
                    and (role is None or record.identity.role is role)]
            for key in keys:
                self._sessions.pop(key)
                self._emit(self._event(
                    now=now, event_type=AuthEventType.SESSION,
                    outcome=AuditOutcome.SUCCEEDED, action=action, identity=actor,
                    reason_code=AuthReasonCode.SESSION_REVOKED,
                    session_reference=key.hex()[:16],
                ))
            return len(keys)

    def revoke_tenant(self, tenant_id, *, actor=None):
        if actor is not None and not isinstance(actor, Identity):
            raise ValueError("A revocation actor must be a current identity")
        if actor is not None and actor.tenant_id != tenant_id:
            raise ValueError("A revocation actor must belong to the tenant")
        with self._lock:
            now = self._clock()
            keys = [key for key, record in self._sessions.items()
                    if record.identity is not None and record.identity.tenant_id == tenant_id]
            for key in keys:
                self._sessions.pop(key)
                self._emit(self._event(
                    now=now, event_type=AuthEventType.SESSION, outcome=AuditOutcome.SUCCEEDED,
                    action="revoke_tenant", identity=actor,
                    reason_code=AuthReasonCode.SESSION_REVOKED,
                    session_reference=key.hex()[:16],
                ))
            return len(keys)
