"""Shared role vocabulary and types for session request checks.

M01 owns identity and session state, so the role catalogue lives here and is
published here for allowed dependencies alongside the request proof and
session check result types.
"""

from dataclasses import dataclass, field
from enum import Enum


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
