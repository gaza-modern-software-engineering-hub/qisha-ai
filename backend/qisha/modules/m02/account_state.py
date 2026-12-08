"""Local M02 checks for scoped assignments and independent account suspension.

OD-06, OD-17 and OD-19 are represented explicitly: OrgAdmin may request a
suspension only; an independently delegated, scoped, current Expert decides it
with a fresh step-up. The decision function is a guard in front of a future
transactional effect boundary. It performs no persistence itself.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from secrets import token_urlsafe

from qisha.modules.m01.contracts import Role
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .authority import IndependentAuthority, authority_failure
from .ports import StaffAssignmentReader


ACCOUNT_STATE_POLICY_VERSION = "qisha-account-state-1.0.0"


class SuspensionReason(str, Enum):
    ACTION_NOT_SUPPORTED = "action_not_supported"
    REQUEST_NOT_PENDING = "request_not_pending"
    REQUEST_EXPIRED = "request_expired"
    INVALID_REQUEST = "invalid_request"
    INVALID_ACTOR = "invalid_actor"
    AUTHORITY_INVALID = "authority_invalid"
    SCOPE_MISMATCH = "scope_mismatch"
    INDEPENDENCE_VIOLATION = "independence_violation"
    STEP_UP_REQUIRED = "step_up_required"
    VERSION_CONFLICT = "version_conflict"
    COMMIT_CONFLICT = "commit_conflict"
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"
    AUDIT_UNAVAILABLE = "audit_unavailable"


@dataclass(frozen=True, kw_only=True)
class AccountStateRequest:
    request_id: str
    tenant_id: str
    subject_id: str
    requester_id: str
    requester_role: Role
    scope_ref: str
    version: int
    account_version: int
    action: str
    state: str
    expires_at: datetime


@dataclass(frozen=True, kw_only=True)
class DecisionActor:
    tenant_id: str
    user_id: str
    role: Role
    auth_epoch: int
    session_id: str


@dataclass(frozen=True)
class SuspensionDecision:
    permitted: bool
    reason: SuspensionReason | None
    policy_version: str = ACCOUNT_STATE_POLICY_VERSION
    authority_reference: str | None = None

    def __post_init__(self):
        if self.permitted != (self.reason is None):
            raise ValueError("A permitted decision has no failure reason")


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _positive_int(value):
    return type(value) is int and value > 0


def _valid_request(request, as_of):
    return (
        isinstance(request, AccountStateRequest)
        and all(_identified(value) for value in (
            request.request_id, request.tenant_id, request.subject_id,
            request.requester_id, request.scope_ref, request.state,
        ))
        and request.requester_role is Role.ORG_ADMIN
        and request.requester_id != request.subject_id
        and _positive_int(request.version)
        and _positive_int(request.account_version)
        and isinstance(as_of, datetime)
        and as_of.tzinfo is not None and as_of.utcoffset() is not None
        and isinstance(request.expires_at, datetime)
        and request.expires_at.tzinfo is not None
        and request.expires_at.utcoffset() is not None
    )


def _denial_event(*, request, actor, reason, as_of):
    valid_actor = (isinstance(actor, DecisionActor) and _identified(actor.user_id)
                   and isinstance(actor.role, Role))
    return AuditEvent(
        event_id=token_urlsafe(16),
        occurred_at=as_of,
        event_type="account_state.decision",
        tenant_id=request.tenant_id if _identified(request.tenant_id) else None,
        actor_id=actor.user_id if valid_actor else None,
        actor_role=actor.role.value if valid_actor else None,
        resource_type="R02",
        resource_id=request.request_id if _identified(request.request_id) else None,
        action="account_state_decision",
        outcome=AuditOutcome.DENIED,
        reason_code=reason.value,
        policy_version=ACCOUNT_STATE_POLICY_VERSION,
        reference=None,
        before_reference=None,
        after_reference=None,
        coi_result="independent_review_required",
        versions=(),
    )


def _permit_event(*, request, actor, as_of, authority):
    return AuditEvent(
        event_id=token_urlsafe(16),
        occurred_at=as_of,
        event_type="account_state.decision",
        tenant_id=request.tenant_id,
        actor_id=actor.user_id,
        actor_role=actor.role.value,
        resource_type="R02",
        resource_id=request.request_id,
        action="account_state_decision",
        outcome=AuditOutcome.PERMITTED,
        reason_code=None,
        policy_version=ACCOUNT_STATE_POLICY_VERSION,
        reference=authority.approval_reference,
        before_reference=None,
        after_reference=None,
        coi_result="independent",
        versions=(),
    )


def _deny(*, request, actor, reason, as_of, record_audit, authority_reference=None):
    if isinstance(request, AccountStateRequest) and isinstance(as_of, datetime):
        try:
            record_audit(_denial_event(request=request, actor=actor, reason=reason, as_of=as_of))
        except Exception:
            pass
    return SuspensionDecision(False, reason, authority_reference=authority_reference)


def decide_suspension(*, request, actor, authority, if_match, account_version, as_of,
                      fresh_step_up, commit_suspension, record_audit):
    """Check a suspension decision and call the guarded effect only on success.

    Required current facts:
    - request created by OrgAdmin and still pending/unexpired;
    - authenticated Expert actor with current scoped delegation;
    - actor is not requester or subject (person-based independence);
    - a fresh step-up bound to the actor's authenticated session;
    - optimistic versions match the current request and account version.

    ``commit_suspension(request, actor, authority)`` is the future transaction
    boundary. It must recheck current authority, versions and the auth epoch,
    then persist state transition, epoch advance, session revocation and the
    success audit atomically. A False or raised result means no committed
    effect. A denial audit is written through a separate path and never claims
    that a change occurred.
    """
    if not _valid_request(request, as_of):
        return _deny(request=request, actor=actor, reason=SuspensionReason.INVALID_REQUEST,
                     as_of=as_of, record_audit=record_audit)
    if request.action != "suspend":
        return _deny(request=request, actor=actor,
                     reason=SuspensionReason.ACTION_NOT_SUPPORTED,
                     as_of=as_of, record_audit=record_audit)
    if request.state != "pending":
        return _deny(request=request, actor=actor,
                     reason=SuspensionReason.REQUEST_NOT_PENDING,
                     as_of=as_of, record_audit=record_audit)
    if not as_of < request.expires_at:
        return _deny(request=request, actor=actor, reason=SuspensionReason.REQUEST_EXPIRED,
                     as_of=as_of, record_audit=record_audit)
    if not isinstance(actor, DecisionActor) or actor.role is not Role.EXPERT_APPROVER:
        return _deny(request=request, actor=actor, reason=SuspensionReason.INVALID_ACTOR,
                     as_of=as_of, record_audit=record_audit)
    if actor.tenant_id != request.tenant_id or actor.user_id in (
            request.requester_id, request.subject_id):
        return _deny(request=request, actor=actor,
                     reason=SuspensionReason.INDEPENDENCE_VIOLATION,
                     as_of=as_of, record_audit=record_audit)
    if if_match != request.version or account_version != request.account_version:
        return _deny(request=request, actor=actor, reason=SuspensionReason.VERSION_CONFLICT,
                     as_of=as_of, record_audit=record_audit)
    failure = authority_failure(
        authority=authority, tenant_id=request.tenant_id, user_id=actor.user_id,
        role=Role.EXPERT_APPROVER, scope_ref=request.scope_ref,
        auth_epoch=actor.auth_epoch, as_of=as_of,
    )
    if failure is not None:
        reason = (SuspensionReason.SCOPE_MISMATCH if failure == "scope_mismatch"
                  else SuspensionReason.INDEPENDENCE_VIOLATION
                  if failure == "independence_violation"
                  else SuspensionReason.AUTHORITY_INVALID)
        return _deny(request=request, actor=actor, reason=reason, as_of=as_of,
                     record_audit=record_audit)
    try:
        stepped_up = fresh_step_up(actor) is True
    except Exception:
        stepped_up = False
    if not stepped_up:
        return _deny(request=request, actor=actor, reason=SuspensionReason.STEP_UP_REQUIRED,
                     as_of=as_of, record_audit=record_audit)
    try:
        record_audit(_permit_event(request=request, actor=actor, as_of=as_of,
                                   authority=authority))
    except Exception:
        return _deny(request=request, actor=actor, reason=SuspensionReason.AUDIT_UNAVAILABLE,
                     as_of=as_of, record_audit=record_audit)
    try:
        committed = commit_suspension(request, actor, authority) is True
    except Exception:
        committed = False
    if not committed:
        return _deny(request=request, actor=actor, reason=SuspensionReason.COMMIT_CONFLICT,
                     as_of=as_of, record_audit=record_audit)
    return SuspensionDecision(True, None, authority_reference=authority.approval_reference)


def require_staff_assignment(*, reader: StaffAssignmentReader, tenant_id, user_id,
                             program_id, cohort_id, duty, as_of, record_denial):
    """Read assignment facts again for each decision, with no cached result.

    A null cohort is not a wildcard. Reader failures, malformed facts and
    expired or revoked rows fail closed and are recorded as a denial.
    """
    try:
        if not all(_identified(value) for value in (tenant_id, user_id, program_id, duty)):
            raise ValueError("assignment identifiers are required")
        if cohort_id is not None and not _identified(cohort_id):
            raise ValueError("a supplied cohort must be an identifier")
        rows = reader.assignments(tenant_id=tenant_id, user_id=user_id, as_of=as_of)
        for row in rows:
            if ((row.tenant_id, row.user_id, row.program_id, row.cohort_id, row.duty)
                    == (tenant_id, user_id, program_id, cohort_id, duty)
                    and row.valid_from <= as_of
                    and (row.valid_until is None or as_of < row.valid_until)
                    and (row.revoked_at is None or as_of < row.revoked_at)):
                return True
    except Exception:
        pass
    try:
        record_denial("staff_assignment_denied")
    except Exception:
        pass
    return False
