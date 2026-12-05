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
    """Minimum tenant-scoped assignment facts used by the policy layer."""

    tenant_id: str
    user_id: str
    program_id: str
    cohort_id: Optional[str]
    duty: str
    valid_from: datetime
    valid_until: Optional[datetime]
    revoked_at: Optional[datetime]


class StaffAssignmentReader(Protocol):
    """Port owned by M02 and implemented by an M03-facing adapter."""

    def assignments(
        self, *, tenant_id: str, user_id: str, as_of: datetime
    ) -> Sequence[StaffAssignmentView]:
        """Read assignment facts for M02 to validate; never grant access."""
        ...