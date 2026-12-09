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


@dataclass(frozen=True, kw_only=True)
class SuspensionTransition:
    """Committed evidence returned by the guarded effect boundary.

    The boundary persists this evidence, the account mutation, the auth epoch,
    session revocation and the success audit together. The local simulation
    keeps ``database_transaction`` false and claims no durable transaction.
    """

    request_id: str
    account_reference: str
    before_state: str
    after_state: str
    before_version: int
    after_version: int
    before_auth_epoch: int
    after_auth_epoch: int
    revoked_sessions: int
    audit_reference: str
    policy_version: str = ACCOUNT_STATE_POLICY_VERSION
    database_transaction: bool = False

    def __post_init__(self):
        if not all(_identified(value) for value in (
                self.request_id, self.account_reference, self.before_state,
                self.after_state, self.audit_reference, self.policy_version)):
            raise ValueError("A transition requires printable evidence references")
        if not all(_positive_int(value) for value in (
                self.before_version, self.after_version,
                self.before_auth_epoch, self.after_auth_epoch)):
            raise ValueError("A transition requires positive versions and epochs")
        if self.after_version <= self.before_version:
            raise ValueError("A transition must advance the account version")
        if self.after_auth_epoch <= self.before_auth_epoch:
            raise ValueError("A transition must advance the authentication epoch")
        if type(self.revoked_sessions) is not int or self.revoked_sessions < 0:
            raise ValueError("A transition requires a non-negative session count")
        if type(self.database_transaction) is not bool or self.database_transaction:
            raise ValueError("The local transition evidence is not a database claim")


@dataclass(frozen=True)
class SuspensionDecision:
    permitted: bool
    reason: SuspensionReason | None
    policy_version: str = ACCOUNT_STATE_POLICY_VERSION
    authority_reference: str | None = None
    transition: SuspensionTransition | None = None

    def __post_init__(self):
        if self.permitted != (self.reason is None):
            raise ValueError("A permitted decision has no failure reason")
        if self.permitted and not isinstance(self.transition, SuspensionTransition):
            raise ValueError("A permitted decision requires committed transition evidence")
        if not self.permitted and self.transition is not None:
            raise ValueError("A denied decision must not claim a transition")


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _token(value):
    """A reference token, not free text: printable ASCII with no whitespace."""
    return (_identified(value) and len(value) <= 256 and value.isascii()
            and not any(char.isspace() for char in value)
            and any(char.isalnum() for char in value))


def _positive_int(value):
    return type(value) is int and value > 0


def _valid_request(request, as_of):
    return (
        isinstance(request, AccountStateRequest)
        and all(_token(value) for value in (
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


def _transition_event(*, request, actor, as_of, authority):
    """Build the success event that the effect boundary must persist atomically.

    The value is never recorded by this guard. If the boundary cannot persist
    it with the state change, the transition is denied and a separate denial
    event records the failure.
    """
    return AuditEvent(
        event_id=token_urlsafe(16),
        occurred_at=as_of,
        event_type="account_state.transition",
        tenant_id=request.tenant_id,
        actor_id=actor.user_id,
        actor_role=actor.role.value,
        resource_type="R02",
        resource_id=request.request_id,
        action="suspend",
        outcome=AuditOutcome.SUCCEEDED,
        reason_code="account_suspended",
        policy_version=ACCOUNT_STATE_POLICY_VERSION,
        reference=authority.approval_reference,
        before_reference=f"account_version:{request.account_version}",
        after_reference=f"account_version:{request.account_version + 1}",
        coi_result="independent",
        versions=(),
    )


def _transition_matches(transition, request, success_event):
    return (
        transition.request_id == request.request_id
        and transition.account_reference == request.subject_id
        and transition.audit_reference == success_event.event_id
        and transition.policy_version == ACCOUNT_STATE_POLICY_VERSION
        and transition.before_state == "active"
        and transition.after_state == "suspended"
        and transition.before_version == request.account_version
        and transition.after_version == request.account_version + 1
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
    - actor is not requester or subject (person-based independence), and the
      delegator is not the requester or subject either;
    - a fresh step-up bound to the actor's authenticated session;
    - strictly typed optimistic versions match the current request and account.

    ``commit_suspension(request, actor, authority, success_event)`` is the
    future transaction boundary. It must recheck current authority, versions and
    the auth epoch, then persist the state transition, epoch advance, session
    revocation, transition evidence and the supplied success audit atomically.
    It returns a :class:`SuspensionTransition` or a false result; a false, raised
    or mismatched result means the decision must not claim an effect. Denial
    audits use a separate path and never claim that a change occurred.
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
    if (not isinstance(actor, DecisionActor)
            or actor.role is not Role.EXPERT_APPROVER
            or not all(_token(value) for value in (
                actor.tenant_id, actor.user_id, actor.session_id))
            or not _positive_int(actor.auth_epoch)):
        return _deny(request=request, actor=actor, reason=SuspensionReason.INVALID_ACTOR,
                     as_of=as_of, record_audit=record_audit)
    if actor.tenant_id != request.tenant_id or actor.user_id in (
            request.requester_id, request.subject_id):
        return _deny(request=request, actor=actor,
                     reason=SuspensionReason.INDEPENDENCE_VIOLATION,
                     as_of=as_of, record_audit=record_audit)
    if (type(if_match) is not int or if_match < 1
            or type(account_version) is not int or account_version < 1):
        return _deny(request=request, actor=actor, reason=SuspensionReason.INVALID_REQUEST,
                     as_of=as_of, record_audit=record_audit)
    if if_match != request.version or account_version != request.account_version:
        return _deny(request=request, actor=actor, reason=SuspensionReason.VERSION_CONFLICT,
                     as_of=as_of, record_audit=record_audit)
    failure = authority_failure(
        authority=authority, tenant_id=request.tenant_id, user_id=actor.user_id,
        role=Role.EXPERT_APPROVER, scope_ref=request.scope_ref,
        auth_epoch=actor.auth_epoch, as_of=as_of,
        forbidden_persons=frozenset({request.requester_id, request.subject_id}),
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
        success_event = _transition_event(request=request, actor=actor, as_of=as_of,
                                          authority=authority)
    except Exception:
        return _deny(request=request, actor=actor,
                     reason=SuspensionReason.AUDIT_UNAVAILABLE,
                     as_of=as_of, record_audit=record_audit)
    try:
        transition = commit_suspension(request, actor, authority, success_event)
    except Exception:
        transition = None
    if not isinstance(transition, SuspensionTransition):
        return _deny(request=request, actor=actor, reason=SuspensionReason.COMMIT_CONFLICT,
                     as_of=as_of, record_audit=record_audit)
    if not _transition_matches(transition, request, success_event):
        return _deny(request=request, actor=actor, reason=SuspensionReason.EVIDENCE_UNAVAILABLE,
                     as_of=as_of, record_audit=record_audit)
    return SuspensionDecision(
        True, None, authority_reference=authority.approval_reference,
        transition=transition,
    )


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
