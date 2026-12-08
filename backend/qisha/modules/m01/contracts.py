"""Shared role vocabulary from the approved W04-04 access matrix.

M01 owns identity and session state, so the role catalogue lives here and is
published as a contract for modules that are allowed to depend on M01. It
contains identifiers only, never a policy decision or institutional value.
"""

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
