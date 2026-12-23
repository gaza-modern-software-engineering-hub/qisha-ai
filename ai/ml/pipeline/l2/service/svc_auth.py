"""Bearer-token validation. The service issues no production tokens and manages no users: an identity provider signs them.
Required claims: iss, aud, sub, iat, exp, the tenant claim and the roles claim. Roles come only from the signed token."""
import json
import threading
import time
from dataclasses import dataclass

import jwt

import svc_paths  # noqa: F401
import svc_obs as obs
import q21_base as bs


class Unauthenticated(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    tenant: str
    subject: str
    roles: tuple


class Verifier:
    """JWKS keys come from a file the operator maintains (no network fetch, so there is no remote call to time out). A token whose key id is unknown triggers at most ONE re-read of that
    file per `jwks_min_refresh_seconds`, so a key rotation needs no restart and a flood of unknown key ids cannot make the service re-read the file on every request.
    A file that is missing, unreadable, malformed or empty on re-read is ignored: the keys already in memory stay in force (secure failure, never an open door)."""

    def __init__(self, settings, clock=time.monotonic):
        self.s, self._clock = settings, clock
        self._keys, self._lock, self._last_refresh, self._loaded_at = None, threading.Lock(), None, clock()
        if settings.jwks_file:
            self._keys = self._read()  # the first read must succeed: refuse to start with a broken key file

    def _read(self):
        with open(self.s.jwks_file, encoding="utf-8") as f:
            keys = {k["kid"]: jwt.PyJWK.from_dict(k).key for k in json.load(f)["keys"]}
        if not keys:
            raise ValueError("empty_jwks")
        return keys

    def _refresh(self, unknown_key):
        """Re-read the file when a key id is unknown, or when the loaded keys are older than `jwks_max_age_seconds`; never more than once per `jwks_min_refresh_seconds`."""
        now = self._clock()
        with self._lock:
            if self._last_refresh is not None and now - self._last_refresh < self.s.jwks_min_refresh_seconds:
                return
            if not unknown_key and now - self._loaded_at < self.s.jwks_max_age_seconds:
                return
            self._last_refresh = now
            try:
                self._keys = self._read()
                self._loaded_at = now
            except (OSError, ValueError, KeyError, TypeError, jwt.PyJWTError) as err:
                obs.event("jwks_refresh_failed", exception_type=type(err).__name__)  # the keys already in memory stay in force

    def _key(self, token):
        if self.s.auth_mode == "dev":
            return self.s.dev_secret
        if self._keys is None:
            return self.s.public_key
        self._refresh(False)  # a key that was removed from the file stops being trusted after at most jwks_max_age_seconds of use
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in self._keys:
            self._refresh(True)
        if kid not in self._keys:
            raise Unauthenticated("unknown_signing_key")
        return self._keys[kid]

    def verify(self, authorization):
        if not authorization or not authorization.startswith("Bearer "):
            raise Unauthenticated("bearer_token_required")
        token = authorization[7:].strip()
        if len(token) > 8192:
            raise Unauthenticated("token_too_large")
        try:
            claims = jwt.decode(token, self._key(token), algorithms=list(self.s.algorithms), audience=self.s.audience, issuer=self.s.issuer, leeway=30,
                                options={"require": ["iss", "aud", "sub", "iat", "exp"]})
        except Unauthenticated:
            raise
        except jwt.ExpiredSignatureError:
            raise Unauthenticated("token_expired") from None
        except jwt.PyJWTError:
            raise Unauthenticated("token_invalid") from None
        if not isinstance(claims.get("exp"), (int, float)) or not isinstance(claims.get("iat"), (int, float)) or claims["exp"] - claims["iat"] > self.s.max_token_seconds:
            raise Unauthenticated("token_lifetime_too_long")
        tenant, sub, roles = claims.get(self.s.tenant_claim), claims.get("sub"), claims.get(self.s.roles_claim)
        if not isinstance(tenant, str) or not bs.SAFE.match(tenant) or not isinstance(sub, str) or not bs.SAFE.match(sub):
            raise Unauthenticated("token_identity_invalid")
        if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
            raise Unauthenticated("token_roles_invalid")
        known = tuple(sorted(set(roles) & set(bs.ROLES)))
        if not known:
            raise bs.Denied("no_permitted_role")
        return Identity(tenant, sub, known)
