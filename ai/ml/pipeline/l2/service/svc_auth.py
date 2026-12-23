"""Bearer-token validation. The service issues no production tokens and manages no users: an identity provider signs them.
Required claims: iss, aud, sub, iat, exp, the tenant claim and the roles claim. Roles come only from the signed token."""
import json
from dataclasses import dataclass

import jwt

import svc_paths  # noqa: F401
import q21_base as bs


class Unauthenticated(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    tenant: str
    subject: str
    roles: tuple


class Verifier:
    def __init__(self, settings):
        self.s = settings
        self._keys = None
        if settings.jwks_file:
            with open(settings.jwks_file, encoding="utf-8") as f:
                self._keys = {k["kid"]: jwt.PyJWK.from_dict(k).key for k in json.load(f)["keys"]}

    def _key(self, token):
        if self.s.auth_mode == "dev":
            return self.s.dev_secret
        if self._keys is None:
            return self.s.public_key
        kid = jwt.get_unverified_header(token).get("kid")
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
        tenant, sub, roles = claims.get(self.s.tenant_claim), claims.get("sub"), claims.get(self.s.roles_claim)
        if not isinstance(tenant, str) or not bs.SAFE.match(tenant) or not isinstance(sub, str) or not bs.SAFE.match(sub):
            raise Unauthenticated("token_identity_invalid")
        if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
            raise Unauthenticated("token_roles_invalid")
        known = tuple(sorted(set(roles) & set(bs.ROLES)))
        if not known:
            raise bs.Denied("no_permitted_role")
        return Identity(tenant, sub, known)
