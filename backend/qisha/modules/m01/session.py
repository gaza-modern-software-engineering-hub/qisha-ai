"""Local in-memory session spike. HTTP and database adapters are separate work."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from threading import RLock
from urllib.parse import urlsplit


class MfaOption(Enum):
    DISABLED = "disabled"
    TOTP = "totp"
    WEBAUTHN = "webauthn"


def _origin_of(url):
    if not url or any(char.isspace() or ord(char) < 32 for char in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None:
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
    allowed_origins: frozenset[str]
    allow_referer_fallback: bool

    def __post_init__(self):
        lifetimes = (self.idle_lifetime, self.absolute_lifetime,
                     self.pre_session_lifetime, self.reauthentication_window)
        if any(value <= timedelta(0) for value in lifetimes):
            raise ValueError("Session lifetimes and reauthentication window must be positive")
        if not isinstance(self.mfa_option, MfaOption):
            raise ValueError("MFA option must be specified")
        if self.http_only is not True or self.secure is not True:
            raise ValueError("Session cookies require HttpOnly and Secure")
        if self.same_site not in ("Strict", "Lax"):
            raise ValueError("Specify a supported SameSite policy")
        if type(self.allow_referer_fallback) is not bool:
            raise ValueError("Specify the Referer fallback policy")
        origins = frozenset(self.allowed_origins)
        if not origins or any(origin != _origin_of(origin) for origin in origins):
            raise ValueError("Specify canonical HTTPS origins")
        object.__setattr__(self, "allowed_origins", origins)


@dataclass(frozen=True)
class Identity:
    tenant_id: str
    user_id: str
    role: str
    auth_epoch: int


@dataclass(frozen=True)
class RequestProof:
    token: str | None = field(repr=False)
    origin: str | None
    referer: str | None = field(repr=False)
    fetch_site: str | None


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
class _Session:
    csrf_digest: bytes = field(repr=False)
    issued_at: datetime
    seen_at: datetime
    identity: Identity | None
    mfa_pending: bool
    reauthenticated_at: datetime | None


def _digest(value):
    return sha256(value.encode("utf-8")).digest()


class SessionService:
    """Authenticate and revalidate using injected, current identity facts.

    The identity lookup returns None for an inactive account, tenant or role.
    This store is process-local. Its lock serializes token consumption and
    rotation within one instance, without providing a database transaction.
    """

    def __init__(self, *, policy, clock, current_identity, authenticate,
                 reauthenticate_identity, verify_factor, record_denial):
        self._policy = policy
        self._clock = clock
        self._current_identity = current_identity
        self._authenticate = authenticate
        self._reauthenticate_identity = reauthenticate_identity
        self._verify_factor = verify_factor
        self._record_denial = record_denial
        self._pre_sessions = {}
        self._sessions = {}
        self._lock = RLock()

    def _issue(self, store, now, *, identity, mfa_pending, issued_at, reauthenticated_at):
        identifier = token_urlsafe(32)
        csrf_token = token_urlsafe(32)
        store[_digest(identifier)] = _Session(
            _digest(csrf_token), issued_at, now, identity, mfa_pending, reauthenticated_at
        )
        prefix = "__Host-qisha_pre_session" if identity is None else "__Host-qisha_session"
        cookie = CookiePolicy(prefix, "/", None, self._policy.http_only, self._policy.secure,
                              self._policy.same_site)
        return IssuedSession(identifier, csrf_token, cookie)

    def issue_pre_session(self):
        with self._lock:
            now = self._clock()
            return self._issue(self._pre_sessions, now, identity=None, mfa_pending=False,
                               issued_at=now, reauthenticated_at=None)

    def _valid_proof(self, record, proof):
        origin = proof.origin
        if origin is None and self._policy.allow_referer_fallback:
            origin = _origin_of(proof.referer)
        return (origin in self._policy.allowed_origins
                and proof.fetch_site in (None, "same-origin", "none")
                and bool(proof.token)
                and compare_digest(record.csrf_digest, _digest(proof.token)))

    def sign_in(self, *, pre_session_id, handle, password, proof):
        with self._lock:
            now = self._clock()
            key = _digest(pre_session_id) if pre_session_id else None
            record = self._pre_sessions.get(key)
            if (record is None or not now < record.issued_at + self._policy.pre_session_lifetime
                    or not self._valid_proof(record, proof)):
                self._record_denial("csrf_denied")
                return None
            del self._pre_sessions[key]
            identity = self._authenticate(handle, password)
            if identity is None or self._current_identity(identity.tenant_id, identity.user_id) != identity:
                self._record_denial("sign_in_denied")
                return None
            return self._issue(self._sessions, now, identity=identity,
                               mfa_pending=self._policy.mfa_option is not MfaOption.DISABLED,
                               issued_at=now, reauthenticated_at=None)

    def _lookup(self, identifier, now):
        key = _digest(identifier) if identifier else None
        record = self._sessions.get(key)
        if record is None:
            return key, None
        identity = record.identity
        if (now >= record.issued_at + self._policy.absolute_lifetime
                or now >= record.seen_at + self._policy.idle_lifetime
                or self._current_identity(identity.tenant_id, identity.user_id) != identity):
            del self._sessions[key]
            return key, None
        return key, record

    def current(self, identifier):
        with self._lock:
            now = self._clock()
            key, record = self._lookup(identifier, now)
            if record is None or record.mfa_pending:
                return None
            self._sessions[key] = replace(record, seen_at=now)
            return record.identity

    def check_unsafe(self, identifier, proof):
        with self._lock:
            _, record = self._lookup(identifier, self._clock())
            if record is None or record.mfa_pending:
                return False
            if not self._valid_proof(record, proof):
                self._record_denial("csrf_denied")
                return False
            return True

    def _rotation_record(self, identifier, proof, now, *, mfa_pending):
        key, record = self._lookup(identifier, now)
        if record is None or record.mfa_pending is not mfa_pending:
            return key, None
        if not self._valid_proof(record, proof):
            self._record_denial("csrf_denied")
            return key, None
        return key, record

    def complete_mfa(self, identifier, factor_proof, proof):
        with self._lock:
            now = self._clock()
            key, record = self._rotation_record(identifier, proof, now, mfa_pending=True)
            if record is None:
                return None
            if not self._verify_factor(record.identity, self._policy.mfa_option, factor_proof):
                self._record_denial("mfa_denied")
                return None
            del self._sessions[key]
            return self._issue(self._sessions, now, identity=record.identity, mfa_pending=False,
                               issued_at=record.issued_at, reauthenticated_at=None)

    def reauthenticate(self, identifier, password, proof, *, factor_proof=None):
        """Rotate after a verifier confirms the same identity and configured factor."""
        with self._lock:
            now = self._clock()
            key, record = self._rotation_record(identifier, proof, now, mfa_pending=False)
            if record is None:
                return None
            identity = record.identity
            if (not self._reauthenticate_identity(identity, password)
                    or (self._policy.mfa_option is not MfaOption.DISABLED
                        and not self._verify_factor(identity, self._policy.mfa_option, factor_proof))):
                self._record_denial("reauthentication_denied")
                return None
            del self._sessions[key]
            return self._issue(self._sessions, now, identity=identity, mfa_pending=False,
                               issued_at=record.issued_at, reauthenticated_at=now)

    def has_fresh_step_up(self, identifier):
        with self._lock:
            now = self._clock()
            _, record = self._lookup(identifier, now)
            return bool(record and not record.mfa_pending and record.reauthenticated_at is not None
                        and now < record.reauthenticated_at + self._policy.reauthentication_window)

    def revoke_account(self, tenant_id, user_id):
        with self._lock:
            keys = [key for key, record in self._sessions.items()
                    if (record.identity.tenant_id, record.identity.user_id) == (tenant_id, user_id)]
            for key in keys:
                del self._sessions[key]
