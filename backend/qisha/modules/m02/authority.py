"""Current, scoped, independent authority evidence for M02 decisions.

OD-06, OD-17 and OD-19 keep account state and sensitive grants request-only
for OrgAdmin and independently decidable only by a currently delegated,
scoped and time-bound Expert. This contract represents that evidence. It does
not create a grant, persist an assignment or infer institutional authority.
"""

from dataclasses import dataclass
from datetime import datetime

from qisha.modules.m01.contracts import Role


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _token(value):
    """An audit-style reference token, not free text."""
    return (_identified(value) and len(value) <= 256 and value.isascii()
            and not any(char.isspace() for char in value)
            and any(char.isalnum() for char in value))


def _aware(value):
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True, kw_only=True)
class AuthorityScope:
    """Trusted scope facts, re-read from current assignments before a decision."""

    institution_wide: bool
    scope_refs: frozenset[str]

    def __post_init__(self):
        if type(self.institution_wide) is not bool:
            raise ValueError("Specify the institution-wide flag")
        refs = frozenset(self.scope_refs)
        if any(not _identified(ref) for ref in refs):
            raise ValueError("Authority scope references must be printable identifiers")
        if not self.institution_wide and not refs:
            raise ValueError("A bounded authority requires at least one scope reference")
        object.__setattr__(self, "scope_refs", refs)

    def covers(self, scope_ref):
        return self.institution_wide or scope_ref in self.scope_refs


@dataclass(frozen=True, kw_only=True)
class IndependentAuthority:
    """Institutional delegation to one identified Expert for one bounded scope."""

    tenant_id: str
    user_id: str
    role: Role
    scope: AuthorityScope
    valid_from: datetime
    valid_until: datetime
    revoked_at: datetime | None
    delegated_by: str
    approval_reference: str
    independent: bool
    auth_epoch: int


def authority_failure(*, authority, tenant_id, user_id, role, scope_ref, auth_epoch,
                      as_of, forbidden_persons=frozenset()):
    """Return a sanitized failure code, or None when every fact is established.

    ``forbidden_persons`` carries the requester and subject identifiers. The
    delegator must not be the actor, the requester or the subject, so role
    separation cannot hide a person-level conflict.
    """
    try:
        if not isinstance(authority, IndependentAuthority):
            return "invalid_authority"
        if not all(_identified(value) for value in (tenant_id, user_id, scope_ref)):
            return "invalid_actor"
        if (not isinstance(forbidden_persons, frozenset)
                or any(not _identified(value) for value in forbidden_persons)):
            return "invalid_authority"
        if not isinstance(role, Role) or authority.role is not role:
            return "role_mismatch"
        if type(auth_epoch) is not int or auth_epoch < 1 or authority.auth_epoch != auth_epoch:
            return "stale_authentication"
        if (authority.tenant_id, authority.user_id) != (tenant_id, user_id):
            return "actor_mismatch"
        if not authority.scope.covers(scope_ref):
            return "scope_mismatch"
        if not _aware(as_of) or not _aware(authority.valid_from) or not _aware(authority.valid_until):
            return "invalid_authority"
        if not authority.valid_from < authority.valid_until:
            return "invalid_authority"
        if as_of < authority.valid_from:
            return "authority_not_yet_valid"
        if as_of >= authority.valid_until:
            return "authority_expired"
        if authority.revoked_at is not None:
            if not _aware(authority.revoked_at) or as_of >= authority.revoked_at:
                return "authority_revoked"
        if authority.independent is not True:
            return "independence_violation"
        if not _identified(authority.delegated_by) or authority.delegated_by == authority.user_id:
            return "independence_violation"
        if authority.delegated_by in forbidden_persons:
            return "independence_violation"
        if not _token(authority.approval_reference):
            return "approval_reference_missing"
        return None
    except (AttributeError, TypeError, ValueError):
        return "invalid_authority"


def authority_is_current(*, authority, tenant_id, user_id, role, scope_ref, auth_epoch,
                         as_of, forbidden_persons=frozenset()):
    """Fail closed unless every current authority fact is established.

    The caller must obtain these facts from current authoritative state at the
    decision boundary and again at the guarded effect boundary. A cached value
    is not evidence. A delegated Expert never approves their own delegation.
    """
    return authority_failure(
        authority=authority, tenant_id=tenant_id, user_id=user_id, role=role,
        scope_ref=scope_ref, auth_epoch=auth_epoch, as_of=as_of,
        forbidden_persons=forbidden_persons,
    ) is None
