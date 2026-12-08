"""Local policy decision contract for a trusted, externally supplied rule bundle."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Mapping

from .account_state import require_staff_assignment
from .ports import StaffAssignmentReader


_ROLES = frozenset({"OrgAdmin", "TrainingManager", "Trainer", "MEOfficer",
                    "Trainee", "ExpertApprover"})
_RESOURCE_TYPES = frozenset(f"R{number:02d}" for number in range(1, 26))
_ACTIONS = frozenset("CRUAXD")


class Decision(Enum):
    PERMIT = "permit"
    DENY = "deny"
    NOT_FOUND = "not_found"
    REAUTH_REQUIRED = "reauth_required"
    PENDING_REVIEWER = "pending_reviewer"


class Scope(Enum):
    OWN = "own"
    ASSIGNED = "assigned"
    TENANT = "tenant"


@dataclass(frozen=True)
class Principal:
    """Identity facts from a current authenticated session at the request boundary."""

    tenant_id: str
    user_id: str
    role: str


@dataclass(frozen=True)
class Resource:
    tenant_id: str
    resource_type: str
    program_id: str | None
    cohort_id: str | None
    owner_id: str | None
    state: str
    privacy_level: str


@dataclass(frozen=True)
class Rule:
    scope: Scope
    states: frozenset[str]
    projection: str
    suppress_aggregates: bool
    grant_kind: str | None
    independent: bool
    step_up: bool


@dataclass(frozen=True)
class Grant:
    tenant_id: str
    grantee_id: str
    requester_id: str
    approved_by: str
    grantee_role: str
    kind: str
    purpose: str
    resource_type: str
    action: str
    program_id: str
    cohort_id: str
    valid_from: datetime
    valid_until: datetime
    revoked_at: datetime | None
    audit_reference: str
    reason: str
    status: str


@dataclass(frozen=True)
class ConfigRevision:
    expected_version: int
    new_version: int
    threshold: int
    nlp_enabled: bool
    l3_enabled: bool
    audit_reference: str


@dataclass(frozen=True)
class PolicyResult:
    decision: Decision
    scope: Scope | None = None
    projection: str | None = None
    suppress_aggregates: bool = False


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _valid_grant(grant, as_of, audit_exists):
    if grant is None:
        return False
    identifiers = (grant.tenant_id, grant.grantee_id, grant.requester_id,
                   grant.approved_by, grant.kind, grant.purpose, grant.program_id,
                   grant.cohort_id, grant.audit_reference, grant.reason)
    return (
        all(_identified(value) for value in identifiers)
        and grant.approved_by not in (grant.requester_id, grant.grantee_id)
        and grant.grantee_role in _ROLES
        and grant.resource_type in _RESOURCE_TYPES
        and grant.action in _ACTIONS
        and grant.valid_from <= as_of < grant.valid_until
        and (grant.revoked_at is None or as_of < grant.revoked_at)
        and audit_exists(grant.tenant_id, grant.audit_reference) is True
    )


def review_grant(*, grant, actor, as_of, current_authority, audit_exists, record_denial):
    """Check a proposed grant with an independent, currently authorized reviewer.

    The caller owns request-state transitions and must fence authority and scope
    again at the transactional effect boundary.
    """
    if (actor is not None and actor.role == "ExpertApprover"
            and _valid_grant(grant, as_of, audit_exists)
            and (actor.tenant_id, actor.user_id) == (grant.tenant_id, grant.approved_by)
            and current_authority(actor, grant) is True):
        return True
    record_denial("grant_review_denied")
    return False


def _grant_covers(grant, principal, resource, kind, action, purpose, as_of, audit_exists):
    return (
        _valid_grant(grant, as_of, audit_exists)
        and grant.status == "active"
        and (grant.tenant_id, grant.grantee_id, grant.grantee_role, grant.kind,
             grant.purpose, grant.resource_type, grant.action, grant.program_id, grant.cohort_id)
        == (principal.tenant_id, principal.user_id, principal.role, kind,
            purpose, resource.resource_type, action, resource.program_id, resource.cohort_id)
    )


def _within_scope(rule, principal, resource, assignments, assignment_duty, as_of):
    if rule.scope is Scope.TENANT:
        return True
    if rule.scope is Scope.OWN:
        return resource.owner_id == principal.user_id
    if rule.scope is Scope.ASSIGNED:
        return require_staff_assignment(
            reader=assignments, tenant_id=principal.tenant_id, user_id=principal.user_id,
            program_id=resource.program_id, cohort_id=resource.cohort_id,
            duty=assignment_duty, as_of=as_of, record_denial=lambda reason: None,
        )
    return False


def authorize(*, principal, resource, action, purpose,
              rules: Mapping[tuple[str, str, str], Rule], as_of,
              assignments: StaffAssignmentReader, assignment_duty,
              grant, audit_exists, conflicting_people, fresh_step_up,
              exports_enabled, record_denial):
    """Evaluate current facts using the release bundle and return obligations.

    The trusted caller resolves session, ownership, assignment duty, conflicts
    and release policy. It enforces the returned projection and suppression.
    """
    def reject(reason, decision=Decision.DENY):
        record_denial(reason)
        return PolicyResult(decision)

    if principal is None or not (_identified(principal.tenant_id) and _identified(principal.user_id)):
        return reject("unauthenticated")
    if resource.tenant_id != principal.tenant_id:
        return reject("scope_denied", Decision.NOT_FOUND)
    if resource.privacy_level != "L2":
        return reject("privacy_denied")
    if action == "X" and (exports_enabled is not True or resource.resource_type != "R23"):
        return reject("feature_disabled")
    if principal.role == "OrgAdmin" and resource.resource_type in {"R12", "R20"}:
        return reject("no_rule")
    if (principal.role not in _ROLES or resource.resource_type not in _RESOURCE_TYPES
            or action not in _ACTIONS):
        return reject("no_rule")
    rule = rules.get((principal.role, resource.resource_type, action))
    if rule is None or not _identified(rule.projection):
        return reject("no_rule")
    if not _within_scope(rule, principal, resource, assignments, assignment_duty, as_of):
        return reject("scope_denied", Decision.NOT_FOUND if action == "R" else Decision.DENY)
    if rule.grant_kind is not None and not _grant_covers(
        grant, principal, resource, rule.grant_kind, action, purpose, as_of, audit_exists
    ):
        return reject("grant_denied")
    if resource.state not in rule.states:
        return reject("state_denied")
    if (action == "A" or rule.independent) and principal.user_id in conflicting_people:
        return reject("conflict_denied")
    if rule.step_up and fresh_step_up is not True:
        return reject("step_up_required", Decision.REAUTH_REQUIRED)
    return PolicyResult(Decision.PERMIT, rule.scope, rule.projection, rule.suppress_aggregates)


def filter_visible(*, resources, **authorization):
    """Filter already tenant-bound candidates through the direct-read decision."""
    if authorization.get("action") != "R":
        raise ValueError("Visibility filtering requires read authorization")
    return tuple(resource for resource in resources
                 if authorize(resource=resource, **authorization).decision is Decision.PERMIT)


def review_config_revision(*, revision, tenant_id, current_version, threshold_floor,
                           independent_approval, risk_review_recorded,
                           institutional_authorization_recorded, audit_exists):
    """Classify a proposed revision. The caller owns persistence and evidence."""
    if (
        independent_approval is not True or not _identified(tenant_id)
        or revision.expected_version != current_version
        or revision.new_version <= current_version
        or type(threshold_floor) is not int or threshold_floor < 5
        or type(revision.threshold) is not int or revision.threshold < threshold_floor
        or revision.nlp_enabled is not False or revision.l3_enabled is not False
        or not _identified(revision.audit_reference)
        or audit_exists(tenant_id, revision.audit_reference) is not True
    ):
        return PolicyResult(Decision.DENY)
    if risk_review_recorded is not True or institutional_authorization_recorded is not True:
        return PolicyResult(Decision.PENDING_REVIEWER)
    return PolicyResult(Decision.PERMIT)
