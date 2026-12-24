"""Shared role vocabulary and types for session request checks.

M01 owns identity and session state, so the role catalogue lives here and is
published here for allowed dependencies alongside the request proof and
session check result types.
"""

from dataclasses import dataclass, field
from enum import Enum
from re import compile as compile_pattern


_COOKIE_OCTETS = r'[!\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*'
_COOKIE_PAIR = compile_pattern(r"([!#$%&'*+\-.^_`|~0-9A-Za-z]+)=" + rf'("{_COOKIE_OCTETS}"|{_COOKIE_OCTETS})')


def recovery_context_cookie(header):
    """Read the sole recovery cookie after validating the complete header."""
    if not isinstance(header, str):
        return None
    context = None
    for part in header.split(";"):
        pair = _COOKIE_PAIR.fullmatch(part.strip(" \t"))
        if pair is None:
            return None
        if pair[1] == "__Host-Qisha-Recovery":
            if context is not None:
                return None
            context = pair[2].strip('"')
    return context or None


class Role(str, Enum):
    """The six approved W04-04 section 3 roles."""

    ORG_ADMIN = "OrgAdmin"
    TRAINING_MANAGER = "TrainingManager"
    TRAINER = "Trainer"
    ME_OFFICER = "MEOfficer"
    TRAINEE = "Trainee"
    EXPERT_APPROVER = "ExpertApprover"


# W04-04 section 3: sensitive roles require MFA. Trainer is explicitly
# recommended rather than required; Trainee is ordinary.
SENSITIVE_ROLES = frozenset({
    Role.ORG_ADMIN,
    Role.TRAINING_MANAGER,
    Role.ME_OFFICER,
    Role.EXPERT_APPROVER,
})


class SessionCheck(str, Enum):
    ALLOWED = "allowed"
    UNAUTHENTICATED = "unauthenticated"
    MFA_PENDING = "mfa_pending"
    CSRF_REJECTED = "csrf_rejected"


@dataclass(frozen=True)
class RequestProof:
    token: str | None = field(repr=False)
    origin: str | None
    referer: str | None = field(repr=False)
    fetch_site: str | None

@dataclass(frozen=True)
class TenantLabel:
    """W04 privacy classification for the session's own tenant."""

    privacy_level: str
    synthetic: bool
    display_name: str | None = None

    def __post_init__(self):
        if self.privacy_level not in ("L1", "L2", "L3") or type(self.synthetic) is not bool:
            raise ValueError("Invalid tenant privacy classification")
        if self.display_name is not None and not isinstance(self.display_name, str):
            raise ValueError("Invalid tenant display name")
