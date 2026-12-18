"""F05-01: M02's read-only contract for staff assignments owned by M03.

This is an interface, not an authorization engine or database model.
The M03 adapter is supplied through dependency injection; M02 does not
import M03. M02 remains responsible for current scope, validity, and
revocation checks before making an access decision.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Protocol, Sequence


@dataclass(frozen=True)
class StaffAssignmentView:
    """Minimum tenant-scoped assignment facts used by the policy layer.

    A null cohort identifies a fact without a cohort binding. It is neither
    a wildcard nor evidence of program-level permission.
    """

    tenant_id: str
    user_id: str
    program_id: str
    cohort_id: Optional[str]
    duty: str
    valid_from: datetime
    valid_until: Optional[datetime]
    revoked_at: Optional[datetime]
    group_id: Optional[str] = None


class StaffAssignmentReader(Protocol):
    """Port owned by M02 and implemented by an M03-facing adapter."""

    def assignments(
        self, *, tenant_id: str, user_id: str, as_of: datetime
    ) -> Sequence[StaffAssignmentView]:
        """Return facts for the requested tenant and user, never a grant.

        M02 supplies trusted time and validates tenant, user, requested scope
        (including program and cohort), validity interval and revocation
        against current authority before reaching a decision.
        """
        ...


def create_skill_definition_access(*, sessions, assignments, record_event):
    """Construct the M01/M02 R07 policy adapter for M04 skill definitions."""
    from .skill_definition_access import SkillDefinitionAccess

    return SkillDefinitionAccess(
        sessions=sessions, assignments=assignments, record_event=record_event,
    )
