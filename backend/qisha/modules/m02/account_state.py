"""Local M02 checks for scoped assignments and independent suspension."""

from dataclasses import dataclass
from datetime import datetime

from .ports import StaffAssignmentReader


@dataclass(frozen=True)
class AccountStateRequest:
    request_id: str
    tenant_id: str
    subject_id: str
    requester_id: str
    scope_ref: str
    version: int
    account_version: int
    action: str
    state: str
    expires_at: datetime


@dataclass(frozen=True)
class DecisionActor:
    tenant_id: str
    user_id: str


def decide_suspension(*, request, actor, if_match, account_version, as_of,
                      current_authority, fresh_step_up, commit_suspension, record_denial):
    """Check the decision and call the guarded effect only on success.

    The caller supplies authenticated actor facts and current account state.
    The effect adapter must recheck authority and versions at commit and
    persist the state, epoch advance, session revocation and success audit
    together. A False result denotes a conflict with no committed effect.
    """
    eligible = (
        request.action == "suspend" and request.state == "pending"
        and as_of < request.expires_at and actor.tenant_id == request.tenant_id
        and actor.user_id not in (request.requester_id, request.subject_id)
        and if_match == request.version and account_version == request.account_version
        and fresh_step_up(actor) and current_authority(actor, request)
    )
    if eligible and commit_suspension(request, actor):
        return True
    record_denial("account_state_denied")
    return False


def require_staff_assignment(*, reader: StaffAssignmentReader, tenant_id, user_id,
                             program_id, cohort_id, duty, as_of, record_denial):
    """Read assignment facts again for each decision, with no cached result."""
    if cohort_id is not None:
        rows = reader.assignments(tenant_id=tenant_id, user_id=user_id, as_of=as_of)
        for row in rows:
            if ((row.tenant_id, row.user_id, row.program_id, row.cohort_id, row.duty)
                    == (tenant_id, user_id, program_id, cohort_id, duty)
                    and row.valid_from <= as_of
                    and (row.valid_until is None or as_of < row.valid_until)
                    and (row.revoked_at is None or as_of < row.revoked_at)):
                return True
    record_denial("staff_assignment_denied")
    return False
