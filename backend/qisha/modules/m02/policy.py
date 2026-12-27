"""Canonical, versioned W04-04 access policy and deny-by-default PDP contracts.

This module is a local design-scope implementation. It owns the normalized
R01-R25 matrix as code, not as caller-supplied rules or tenant configuration.
No database, HTTP endpoint or institutional setting is added.

Evaluation follows W04-04 section 5.2 (E1-E11), fails closed on every missing
or exceptional evidence fact, and emits sanitized audit contracts whose reason
codes and policy version are recorded on every decision.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from secrets import token_urlsafe

from qisha.modules.m01.contracts import Role, SENSITIVE_ROLES
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome


POLICY_VERSION = "qisha-access-matrix-1.0.0"
THRESHOLD_FLOOR = 5
R15_AGGREGATE_PURPOSE = "API-F-04"
R16_FEEDBACK_PURPOSE = "API-C-04"
R16_REVIEWER_ASSIGNMENT_PURPOSE = "API-C-05"
R16_ESCALATION_PURPOSE = "API-C-07"
R18_ACTION_LIST_PURPOSE = "API-C-12"
R18_ACTION_DETAIL_PURPOSE = "API-C-13"
RETENTION_PROPOSE_PURPOSE = "retention_propose"
_R18_READ_PURPOSES = (R18_ACTION_LIST_PURPOSE, R18_ACTION_DETAIL_PURPOSE)
R19_FOLLOW_UP_DETAIL_PURPOSE = "API-C-18"
RESOURCE_TYPES = frozenset(f"R{number:02d}" for number in range(1, 26))


class Action(str, Enum):
    CREATE = "C"
    READ = "R"
    UPDATE = "U"
    APPROVE = "A"
    EXPORT = "X"
    DELETE = "D"


class Scope(str, Enum):
    OWN = "own"
    ASSIGNED = "assigned"
    TENANT = "tenant"


class Decision(str, Enum):
    PERMIT = "permit"
    DENY = "deny"
    NOT_FOUND = "not_found"
    PENDING_REVIEWER = "pending_reviewer"
    REAUTH_REQUIRED = "reauth_required"


class ReasonCode(str, Enum):
    PERMITTED = "permitted"
    UNAUTHENTICATED = "unauthenticated"
    TENANT_SCOPE = "tenant_scope"
    PRIVACY_LEVEL = "privacy_level"
    FEATURE_DISABLED = "feature_disabled"
    NO_RULE = "no_rule"
    SCOPE_DENIED = "scope_denied"
    GRANT_MISSING = "grant_missing"
    GRANT_INVALID = "grant_invalid"
    STATE_DENIED = "state_denied"
    COI = "coi"
    REVIEWER_INELIGIBLE = "reviewer_ineligible"
    STEP_UP_REQUIRED = "step_up_required"
    OD05_BLOCKED = "od05_blocked"
    THRESHOLD_FLOOR = "threshold_floor"
    VERSION_CONFLICT = "version_conflict"
    POLICY_VERSION_MISMATCH = "policy_version_mismatch"
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"
    AUDIT_UNAVAILABLE = "audit_unavailable"
    INVALID_REQUEST = "invalid_request"
    PENDING_REVIEWER = "pending_reviewer"
    ROLE_INVALID = "role_invalid"


class GrantType(str, Enum):
    TEACH = "teaching_minimal"
    QUALITY = "individual_quality"
    REVIEW = "approval_review"
    TM_INDIVIDUAL = "tm_individual_exception"
    DELEGATED_REVIEW = "delegated_review"
    EXPORT = "aggregate_export"
    SENSITIVE_ROLE = "sensitive_role"


class GrantStatus(str, Enum):
    REQUESTED = "requested"
    PENDING_APPROVER = "pending_approver"
    AWAITING_DECISION = "awaiting_decision"
    ACTIVE = "active"
    REJECTED = "rejected"
    EXPIRED = "expired"
    REVOKED = "revoked"


@dataclass(frozen=True)
class Principal:
    """Current authenticated principal; the active role is the only role used."""

    tenant_id: str
    user_id: str
    active_role: Role
    session_id: str
    auth_epoch: int

    @property
    def role(self):
        return self.active_role


@dataclass(frozen=True)
class Resource:
    tenant_id: str
    resource_type: str
    resource_id: str | None
    program_id: str | None
    cohort_id: str | None
    owner_id: str | None
    state: str
    privacy_level: str
    parties: frozenset[str] = frozenset()
    group_id: str | None = None
    redaction_status: str | None = None
    subject_id: str | None = None
    created_by: str | None = None


@dataclass(frozen=True)
class FeatureFlags:
    """Hard platform flags. NLP and L3 are permanently off in this phase."""

    nlp_enabled: bool
    l3_enabled: bool
    export_enabled: bool


@dataclass(frozen=True)
class ScopePredicate:
    """Query-level scope, applied by the storage layer before execution."""

    kind: Scope
    tenant_id: str
    user_id: str
    program_ids: frozenset[str]
    cohort_ids: frozenset[str]
    duty: str | None
    group_ids: frozenset[str] = frozenset()
    allow_ungrouped_group: bool = False
    allowed_states: frozenset[str] | None = None
    redaction_status: str | None = None


@dataclass(frozen=True)
class Obligations:
    projection_profile: str | None
    suppress_required: bool
    audit_required: bool
    synthetic_label_required: bool
    request_only: bool
    scope_predicate: ScopePredicate
    suppression_floor: int = THRESHOLD_FLOOR
    complementary_suppression: bool = True
    rotate_session_required: bool = False


@dataclass(frozen=True)
class PolicyResult:
    decision: Decision
    reason_code: ReasonCode
    policy_version: str
    matched_rule_id: str | None = None
    grant_id: str | None = None
    obligations: Obligations | None = None

    def __post_init__(self):
        if not isinstance(self.decision, Decision):
            raise ValueError("A decision must be typed")
        if not isinstance(self.reason_code, ReasonCode):
            raise ValueError("A reason code must be typed")
        if not _identified(self.policy_version):
            raise ValueError("A decision requires a policy version")
        if self.decision is Decision.PERMIT:
            if self.reason_code is not ReasonCode.PERMITTED:
                raise ValueError("A permit requires the permitted reason")
            if self.obligations is None:
                raise ValueError("A permit requires obligations")
        elif self.reason_code is ReasonCode.PERMITTED:
            raise ValueError("A non-permit cannot claim the permitted reason")


@dataclass(frozen=True)
class Cell:
    role: Role
    resource_type: str
    action: Action
    scope: Scope
    projection: str
    suppress: bool
    grant_type: GrantType | None
    grant_only_if_individual: bool
    purpose_code: str | None
    step_up: bool
    sod: bool
    request_only: bool
    sensitive_config: bool
    authority_required: bool
    allowed_states: frozenset[str] | None
    requires_redacted: bool = False

    @property
    def rule_id(self):
        return f"{self.resource_type}:{self.role.value}:{self.action.value}"


@dataclass(frozen=True)
class PolicyBundle:
    """Immutable, code-owned policy. A version change is a platform release."""

    version: str
    cells: tuple[Cell, ...]
    threshold_floor: int = THRESHOLD_FLOOR

    def __post_init__(self):
        if not _identified(self.version):
            raise ValueError("A policy bundle requires a printable version")
        if type(self.threshold_floor) is not int or self.threshold_floor < THRESHOLD_FLOOR:
            raise ValueError("The suppression threshold floor is immutable at five")
        if not self.cells:
            raise ValueError("A policy bundle cannot be empty")
        seen = {}
        for cell in self.cells:
            if not isinstance(cell, Cell):
                raise ValueError("Cells must be typed")
            if (cell.role, cell.resource_type, cell.action) in seen:
                raise ValueError("Duplicate canonical cell")
            seen[(cell.role, cell.resource_type, cell.action)] = cell
        object.__setattr__(self, "_index", seen)

    def cell(self, role, resource_type, action):
        return self._index.get((role, resource_type, action))


@dataclass(frozen=True)
class GrantScope:
    program_ids: frozenset[str]
    cohort_ids: frozenset[str]
    group_ids: frozenset[str] = frozenset()

    def __post_init__(self):
        programs = frozenset(self.program_ids)
        cohorts = frozenset(self.cohort_ids)
        groups = frozenset(self.group_ids)
        if any(not _identified(value) for value in programs | cohorts | groups):
            raise ValueError("Grant scopes use printable identifiers")
        object.__setattr__(self, "program_ids", programs)
        object.__setattr__(self, "cohort_ids", cohorts)
        object.__setattr__(self, "group_ids", groups)


@dataclass(frozen=True)
class Grant:
    grant_id: str
    tenant_id: str
    grant_type: GrantType
    grantee_user_id: str
    grantee_role: Role
    requested_by: str
    requester_role: Role
    approved_by: str
    scope: GrantScope
    purpose_code: str
    evidence_ref: str
    valid_from: datetime
    valid_to: datetime
    status: GrantStatus
    audit_ref: str
    revoked_by: str | None = None
    revoked_at: datetime | None = None
    revoke_reason_code: str | None = None


@dataclass(frozen=True)
class GrantCapability:
    grantee_roles: frozenset[Role]
    resource_types: frozenset[str]
    actions: frozenset[Action]
    purpose_code: str


@dataclass(frozen=True)
class ConfigRevision:
    expected_version: int
    new_version: int
    threshold: int
    nlp_enabled: bool
    l3_enabled: bool
    audit_reference: str


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _aware(value):
    return (isinstance(value, datetime) and value.tzinfo is not None
            and value.utcoffset() is not None)


GRANT_CAPABILITIES = {
    GrantType.TEACH: GrantCapability(
        frozenset({Role.TRAINER}), frozenset({"R12", "R20"}),
        frozenset({Action.READ}), "TEACHING_SUPPORT"),
    GrantType.QUALITY: GrantCapability(
        frozenset({Role.ME_OFFICER}), frozenset({"R12", "R20"}),
        frozenset({Action.READ}), "QUALITY_ASSURANCE"),
    GrantType.REVIEW: GrantCapability(
        frozenset({Role.EXPERT_APPROVER}), frozenset({"R12", "R20"}),
        frozenset({Action.READ}), "REVIEW_DECISION"),
    GrantType.TM_INDIVIDUAL: GrantCapability(
        frozenset({Role.TRAINING_MANAGER}), frozenset({"R12", "R20"}),
        frozenset({Action.READ}), "PROGRAM_MANAGEMENT"),
    GrantType.DELEGATED_REVIEW: GrantCapability(
        frozenset({Role.TRAINING_MANAGER, Role.ME_OFFICER}), frozenset({"R17"}),
        frozenset({Action.APPROVE}), "REVIEW_DECISION"),
    GrantType.EXPORT: GrantCapability(
        frozenset({Role.ME_OFFICER}), frozenset({"R23"}),
        frozenset({Action.EXPORT}), "AGGREGATE_EXPORT"),
    GrantType.SENSITIVE_ROLE: GrantCapability(
        frozenset(Role), frozenset({"R02"}),
        frozenset({Action.APPROVE}), "ROLE_ADMIN"),
}

# Normalized R01-R25 x role x action table from W04-04 section 4. Conditions
# that are not expressed here are enforced by the evaluation steps below.
_O, _S, _I = Scope.OWN, Scope.ASSIGNED, Scope.TENANT
MATRIX = {
    "R01": {
        Role.ORG_ADMIN: ((Action.READ, _I), (Action.UPDATE, _I)),
        Role.TRAINING_MANAGER: ((Action.READ, _I),),
        Role.ME_OFFICER: ((Action.READ, _I),),
        Role.EXPERT_APPROVER: ((Action.READ, _I),),
    },
    "R02": {
        Role.ORG_ADMIN: ((Action.CREATE, _I), (Action.READ, _I),
                         (Action.UPDATE, _I), (Action.DELETE, _I)),
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _O),),
        Role.ME_OFFICER: ((Action.READ, _O),),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _S),),
    },
    "R03": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.TRAINING_MANAGER: ((Action.CREATE, _I), (Action.READ, _S),
                                (Action.UPDATE, _S), (Action.DELETE, _S)),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R04": {
        Role.ORG_ADMIN: ((Action.CREATE, _I), (Action.UPDATE, _I),
                         (Action.DELETE, _I)),
        Role.TRAINING_MANAGER: ((Action.CREATE, _S), (Action.UPDATE, _S)),
        Role.TRAINER: ((Action.READ, _O),),
        Role.ME_OFFICER: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.READ, _O),),
    },
    "R05": {
        Role.TRAINING_MANAGER: ((Action.CREATE, _S), (Action.UPDATE, _S),
                                (Action.READ, _S), (Action.APPROVE, _S)),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.CREATE, _S), (Action.READ, _S)),
        Role.TRAINEE: ((Action.READ, _O),),
    },
    "R06": {
        Role.TRAINING_MANAGER: ((Action.CREATE, _S),),
        Role.ME_OFFICER: ((Action.APPROVE, _S),),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _S),),
    },
    "R07": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.CREATE, _S), (Action.UPDATE, _S), (Action.READ, _S)),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.READ, _S), (Action.APPROVE, _S)),
    },
    "R08": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.CREATE, _S), (Action.UPDATE, _S)),
        Role.ME_OFFICER: ((Action.READ, _S), (Action.UPDATE, _S)),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _S),),
    },
    "R09": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.CREATE, _I), (Action.UPDATE, _I)),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _I),),
    },
    "R10": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.CREATE, _S), (Action.READ, _S)),
    },
    "R11": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.CREATE, _S),),
        Role.ME_OFFICER: ((Action.READ, _S), (Action.UPDATE, _S),
                          (Action.CREATE, _S), (Action.APPROVE, _S)),
        Role.TRAINEE: ((Action.CREATE, _O),),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _S),),
    },
    "R12": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R13": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R14": {
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.TRAINEE: ((Action.CREATE, _O), (Action.READ, _O)),
    },
    "R15": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.CREATE, _S), (Action.UPDATE, _S), (Action.READ, _S)),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R16": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R17": {
        Role.ORG_ADMIN: ((Action.APPROVE, _I),),
        Role.TRAINING_MANAGER: ((Action.APPROVE, _S),),
        Role.ME_OFFICER: ((Action.APPROVE, _S),),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _S),),
    },
    "R18": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.TRAINING_MANAGER: ((Action.CREATE, _S), (Action.UPDATE, _S),
                                (Action.DELETE, _S)),
        Role.TRAINER: ((Action.READ, _S), (Action.UPDATE, _O)),
        Role.ME_OFFICER: ((Action.READ, _S), (Action.UPDATE, _O)),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R19": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.CREATE, _S), (Action.UPDATE, _S)),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R20": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.READ, _S), (Action.APPROVE, _S)),
    },
    "R21": {
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S), (Action.APPROVE, _S)),
        Role.TRAINEE: ((Action.CREATE, _O), (Action.READ, _O)),
        Role.EXPERT_APPROVER: ((Action.APPROVE, _S),),
    },
    "R22": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.TRAINING_MANAGER: ((Action.CREATE, _S), (Action.READ, _S)),
        Role.TRAINER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.CREATE, _S), (Action.READ, _S)),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R23": {
        Role.ME_OFFICER: ((Action.EXPORT, _S),),
    },
    "R24": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.TRAINING_MANAGER: ((Action.READ, _S),),
        Role.ME_OFFICER: ((Action.READ, _S),),
        Role.TRAINEE: ((Action.READ, _O),),
        Role.EXPERT_APPROVER: ((Action.READ, _S),),
    },
    "R25": {
        Role.ORG_ADMIN: ((Action.READ, _I),),
        Role.ME_OFFICER: ((Action.CREATE, _S), (Action.UPDATE, _S),
                          (Action.READ, _S)),
        Role.EXPERT_APPROVER: ((Action.READ, _S), (Action.APPROVE, _S)),
    },
}

_PROJECTIONS = {
    "R01": "P-META", "R02": "P-META", "R03": "P-META", "R04": "P-META",
    "R06": "P-META",
}
_SUPPRESS = frozenset({"R13", "R15", "R22", "R23"})
_GRANTS = {
    ("R12", Role.TRAINER): GrantType.TEACH,
    ("R12", Role.ME_OFFICER): GrantType.QUALITY,
    ("R12", Role.EXPERT_APPROVER): GrantType.REVIEW,
    ("R12", Role.TRAINING_MANAGER): GrantType.TM_INDIVIDUAL,
    ("R20", Role.TRAINER): GrantType.TEACH,
    ("R20", Role.ME_OFFICER): GrantType.QUALITY,
    ("R20", Role.EXPERT_APPROVER): GrantType.REVIEW,
    ("R20", Role.TRAINING_MANAGER): GrantType.TM_INDIVIDUAL,
    ("R17", Role.TRAINING_MANAGER): GrantType.DELEGATED_REVIEW,
    ("R17", Role.ME_OFFICER): GrantType.DELEGATED_REVIEW,
    ("R02", Role.EXPERT_APPROVER): GrantType.SENSITIVE_ROLE,
    ("R23", Role.ME_OFFICER): GrantType.EXPORT,
}
_STEP_UP = frozenset({
    ("R01", Role.ORG_ADMIN, Action.UPDATE),
    ("R02", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R05", Role.TRAINING_MANAGER, Action.APPROVE),
    ("R06", Role.ME_OFFICER, Action.APPROVE),
    ("R06", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R07", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R08", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R09", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R10", Role.ME_OFFICER, Action.CREATE),
    ("R11", Role.ME_OFFICER, Action.APPROVE),
    ("R11", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R17", Role.ORG_ADMIN, Action.APPROVE),
    ("R17", Role.TRAINING_MANAGER, Action.APPROVE),
    ("R17", Role.ME_OFFICER, Action.APPROVE),
    ("R17", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R18", Role.TRAINING_MANAGER, Action.UPDATE),
    ("R18", Role.TRAINING_MANAGER, Action.DELETE),
    ("R20", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R21", Role.ME_OFFICER, Action.APPROVE),
    ("R21", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R23", Role.ME_OFFICER, Action.EXPORT),
    ("R25", Role.EXPERT_APPROVER, Action.APPROVE),
})
_SOD = frozenset({
    ("R02", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R06", Role.ME_OFFICER, Action.APPROVE),
    ("R06", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R07", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R08", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R09", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R11", Role.ME_OFFICER, Action.APPROVE),
    ("R11", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R17", Role.ORG_ADMIN, Action.APPROVE),
    ("R17", Role.TRAINING_MANAGER, Action.APPROVE),
    ("R17", Role.ME_OFFICER, Action.APPROVE),
    ("R17", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R20", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R21", Role.ME_OFFICER, Action.APPROVE),
    ("R21", Role.EXPERT_APPROVER, Action.APPROVE),
    ("R25", Role.EXPERT_APPROVER, Action.APPROVE),
})


def _projection(resource_type, role):
    if resource_type in _PROJECTIONS:
        return _PROJECTIONS[resource_type]
    if resource_type in {"R13", "R15", "R22", "R23"}:
        return "P-AGG"
    if resource_type in {"R12", "R20"}:
        return {Role.TRAINING_MANAGER: "P-TM-SUMMARY",
                Role.TRAINER: "P-TEACH-MIN",
                Role.ME_OFFICER: "P-QUALITY",
                Role.TRAINEE: "P-OWN",
                Role.EXPERT_APPROVER: "P-REVIEW"}.get(role, "P-META")
    if role is Role.TRAINEE:
        return "P-OWN"
    if role is Role.TRAINER:
        return "P-TEACH-MIN"
    if role is Role.ME_OFFICER:
        return "P-QUALITY"
    if role is Role.EXPERT_APPROVER:
        return "P-REVIEW"
    if role is Role.TRAINING_MANAGER:
        return "P-TM-SUMMARY"
    return "P-META"


def _build_cells():
    cells = []
    for resource_type, roles in MATRIX.items():
        for role, entries in roles.items():
            for action, scope in entries:
                grant_type = _GRANTS.get((resource_type, role))
                if resource_type in {"R07", "R08"} and role is Role.TRAINER:
                    allowed_states = ({"draft"} if action in (Action.CREATE, Action.UPDATE)
                                      else None)
                elif resource_type in {"R09", "R25"} and role is Role.ME_OFFICER:
                    allowed_states = ({"draft"} if action in (Action.CREATE, Action.UPDATE)
                                      else None)
                elif resource_type == "R18" and role is Role.TRAINING_MANAGER:
                    allowed_states = ({"accepted", "modified"}
                                      if action in (Action.CREATE, Action.UPDATE,
                                                    Action.DELETE)
                                      else None)
                elif resource_type == "R18" and role in (
                        Role.TRAINER, Role.ME_OFFICER) and action is Action.UPDATE:
                    allowed_states = {"accepted", "modified"}
                else:
                    allowed_states = None
                cells.append(Cell(
                    role=role,
                    resource_type=resource_type,
                    action=action,
                    scope=scope,
                    projection=_projection(resource_type, role),
                    suppress=resource_type in _SUPPRESS,
                    grant_type=grant_type,
                    grant_only_if_individual=(grant_type is GrantType.TM_INDIVIDUAL),
                    purpose_code=(GRANT_CAPABILITIES[grant_type].purpose_code
                                  if grant_type else None),
                    step_up=(resource_type, role, action) in _STEP_UP,
                    sod=(resource_type, role, action) in _SOD,
                    request_only=((resource_type == "R02" and role is Role.ORG_ADMIN
                                   and action in (Action.CREATE, Action.UPDATE,
                                                  Action.DELETE))
                                  or (resource_type == "R06" and role is Role.TRAINING_MANAGER
                                      and action is Action.CREATE)
                                  or (resource_type == "R11" and action is Action.CREATE
                                      and role in (Role.TRAINER, Role.ME_OFFICER,
                                                   Role.TRAINEE))),
                    sensitive_config=(resource_type == "R01"
                                      and role is Role.ORG_ADMIN
                                      and action is Action.UPDATE),
                    authority_required=(
                        (resource_type == "R02" and role is Role.EXPERT_APPROVER)
                        or (resource_type == "R15" and role is Role.ME_OFFICER
                            and action is Action.READ)
                    ),
                    allowed_states=allowed_states,
                    requires_redacted=(resource_type == "R14"
                                       and role is Role.ME_OFFICER
                                       and action is Action.READ),
                ))
    return tuple(cells)


CANONICAL_BUNDLE = PolicyBundle(version=POLICY_VERSION, cells=_build_cells())


def effective_grant_status(grant, as_of):
    """Return the status observable at the decision boundary, never cached."""
    if not isinstance(grant, Grant) or not _aware(as_of):
        return None
    if grant.revoked_at is not None and _aware(grant.revoked_at) and as_of >= grant.revoked_at:
        return GrantStatus.REVOKED
    if not _aware(grant.valid_to) or as_of >= grant.valid_to:
        return GrantStatus.EXPIRED
    return grant.status


def _principal_valid(principal):
    try:
        return (isinstance(principal, Principal)
                and all(_identified(value) for value in (
                    principal.tenant_id, principal.user_id, principal.session_id))
                and isinstance(principal.active_role, Role)
                and type(principal.auth_epoch) is int and principal.auth_epoch > 0)
    except (AttributeError, TypeError, ValueError):
        return False


def _resource_valid(resource):
    try:
        return (isinstance(resource, Resource)
                and _identified(resource.tenant_id)
                and resource.resource_type in RESOURCE_TYPES
                and isinstance(resource.privacy_level, str)
                and isinstance(resource.state, str)
                and (resource.resource_id is None or _identified(resource.resource_id))
                and (resource.program_id is None or _identified(resource.program_id))
                and (resource.cohort_id is None or _identified(resource.cohort_id))
                and (resource.owner_id is None or _identified(resource.owner_id))
                and (resource.group_id is None or _identified(resource.group_id))
                and (resource.redaction_status is None
                     or _identified(resource.redaction_status))
                and (resource.subject_id is None or _identified(resource.subject_id))
                and (resource.created_by is None or _identified(resource.created_by))
                and isinstance(resource.parties, frozenset)
                and all(_identified(value) for value in resource.parties))
    except (AttributeError, TypeError, ValueError):
        return False


def _grant_identifiers_valid(grant):
    return (
        isinstance(grant, Grant)
        and isinstance(grant.grant_type, GrantType)
        and isinstance(grant.grantee_role, Role)
        and isinstance(grant.requester_role, Role)
        and isinstance(grant.status, GrantStatus)
        and isinstance(grant.scope, GrantScope)
        and all(_identified(value) for value in (
            grant.grant_id, grant.tenant_id, grant.grantee_user_id,
            grant.requested_by, grant.approved_by, grant.purpose_code,
            grant.evidence_ref, grant.audit_ref,
        ))
        and _aware(grant.valid_from) and _aware(grant.valid_to)
        and grant.valid_from < grant.valid_to
        and (grant.revoked_at is None or _aware(grant.revoked_at))
        and (grant.revoked_by is None or _identified(grant.revoked_by))
        and (grant.revoke_reason_code is None or _identified(grant.revoke_reason_code))
        and ((grant.revoked_at is None and grant.revoked_by is None
              and grant.revoke_reason_code is None)
             or (grant.revoked_at is not None and grant.revoked_by is not None
                 and grant.revoke_reason_code is not None))
    )


def _resolve_audit(resolver, tenant_id, reference, grant_id):
    if not callable(resolver):
        return False
    try:
        return resolver(tenant_id, reference, grant_id) is True
    except Exception:
        return False


def _grant_usable(grant, principal, resource, action, purpose, as_of,
                  resolver):
    """Fail closed unless the active, type-bound grant covers this request."""
    try:
        if not _grant_identifiers_valid(grant):
            return False
        capability = GRANT_CAPABILITIES.get(grant.grant_type)
        if capability is None:
            return False
        if grant.requester_role is not Role.ORG_ADMIN:
            return False
        if grant.status is not GrantStatus.ACTIVE:
            return False
        if effective_grant_status(grant, as_of) is not GrantStatus.ACTIVE:
            return False
        if not (grant.valid_from <= as_of < grant.valid_to):
            return False
        if (grant.tenant_id, grant.grantee_user_id, grant.grantee_role) != (
                principal.tenant_id, principal.user_id, principal.active_role):
            return False
        if grant.grantee_role not in capability.grantee_roles:
            return False
        if resource.resource_type not in capability.resource_types:
            return False
        if action not in capability.actions:
            return False
        if not (_identified(purpose) and purpose == grant.purpose_code
                == capability.purpose_code):
            return False
        if grant.approved_by in (grant.requested_by, grant.grantee_user_id):
            return False
        if grant.grant_type is not GrantType.SENSITIVE_ROLE:
            if not grant.scope.program_ids:
                return False
        if grant.scope.program_ids:
            if (resource.program_id is None
                    or resource.program_id not in grant.scope.program_ids):
                return False
        if grant.scope.cohort_ids:
            if (resource.cohort_id is None
                    or resource.cohort_id not in grant.scope.cohort_ids):
                return False
        if grant.scope.group_ids:
            if (resource.group_id is None
                    or resource.group_id not in grant.scope.group_ids):
                return False
        if grant.grant_type is GrantType.SENSITIVE_ROLE:
            if grant.grantee_role not in SENSITIVE_ROLES:
                return False
        return _resolve_audit(resolver, grant.tenant_id, grant.audit_ref, grant.grant_id)
    except (AttributeError, TypeError, ValueError):
        return False


def _event(*, now, bundle, principal, resource, action, outcome, reason,
           matched_rule_id=None, grant_id=None, coi_result=None):
    """Build a sanitized decision event; no resource values or credentials."""
    valid_principal = _principal_valid(principal)
    valid_resource = _resource_valid(resource)
    return AuditEvent(
        event_id=token_urlsafe(16),
        occurred_at=now,
        event_type="access.decision",
        tenant_id=principal.tenant_id if valid_principal else None,
        actor_id=principal.user_id if valid_principal else None,
        actor_role=(principal.active_role.value if valid_principal else None),
        resource_type=resource.resource_type if valid_resource else None,
        resource_id=(resource.resource_id if valid_resource else None),
        action=(action.value if isinstance(action, Action) else "invalid"),
        outcome=outcome,
        reason_code=(reason.value if isinstance(reason, ReasonCode)
                     and reason is not ReasonCode.PERMITTED else None),
        policy_version=(bundle.version if isinstance(bundle, PolicyBundle)
                        else POLICY_VERSION),
        reference=grant_id,
        before_reference=matched_rule_id,
        after_reference=None,
        coi_result=coi_result,
        versions=(),
    )


def _record(recorder, event):
    if not callable(recorder):
        return False
    try:
        return recorder(event) is not False
    except Exception:
        return False


def _result(decision, reason, bundle, *, matched_rule_id=None, grant_id=None,
            obligations=None):
    version = bundle.version if isinstance(bundle, PolicyBundle) else POLICY_VERSION
    return PolicyResult(decision, reason, version, matched_rule_id, grant_id, obligations)


def _deny(*, now, bundle, principal, resource, action, decision, reason,
          recorder, matched_rule_id=None, grant_id=None, coi_result=None):
    event = _event(now=now, bundle=bundle, principal=principal, resource=resource,
                   action=action, outcome=AuditOutcome.DENIED, reason=reason,
                   matched_rule_id=matched_rule_id, grant_id=grant_id,
                   coi_result=coi_result)
    if not _record(recorder, event):
        return _result(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE, bundle,
                       matched_rule_id=matched_rule_id)
    return _result(decision, reason, bundle, matched_rule_id=matched_rule_id,
                   grant_id=grant_id)


def _predicate(kind, principal, *, program_ids=(), cohort_ids=(), group_ids=(),
               allow_ungrouped_group=False, duty=None, allowed_states=None,
               redaction_status=None):
    return ScopePredicate(
        kind=kind, tenant_id=principal.tenant_id, user_id=principal.user_id,
        program_ids=frozenset(program_ids), cohort_ids=frozenset(cohort_ids),
        duty=duty, group_ids=frozenset(group_ids),
        allow_ungrouped_group=(allow_ungrouped_group is True),
        allowed_states=(None if allowed_states is None
                        else frozenset(allowed_states)),
        redaction_status=redaction_status,
    )


def _assignment_facts(reader, principal, duty, as_of):
    """Read current assignment rows and return their program/cohort/group facts.

    ``None`` means the evidence could not be read; an empty frozenset means no
    current assignment covers the requested duty. Both fail closed at the call
    site. A null cohort or group is retained as a fact and is never a wildcard.
    """
    if not callable(getattr(reader, "assignments", None)):
        return None
    try:
        facts = set()
        for row in reader.assignments(
                tenant_id=principal.tenant_id, user_id=principal.user_id, as_of=as_of):
            if not all(_identified(getattr(row, name, None)) for name in (
                    "tenant_id", "user_id", "program_id", "duty")):
                continue
            if (row.tenant_id, row.user_id, row.duty) != (
                    principal.tenant_id, principal.user_id, duty):
                continue
            cohort_id = getattr(row, "cohort_id", None)
            group_id = getattr(row, "group_id", None)
            if cohort_id is not None and not _identified(cohort_id):
                continue
            if group_id is not None and not _identified(group_id):
                continue
            if row.valid_from > as_of:
                continue
            if row.valid_until is not None and as_of >= row.valid_until:
                continue
            if row.revoked_at is not None and as_of >= row.revoked_at:
                continue
            facts.add((row.program_id, cohort_id, group_id))
        return frozenset(facts)
    except Exception:
        return None


def _within_scope(*, reader, principal, resource, duty, as_of):
    """Read current assignment facts; a missing or exceptional fact is false."""
    if not isinstance(resource, Resource):
        return False
    if resource.tenant_id != principal.tenant_id:
        return False
    try:
        if resource.program_id is None:
            return False
        if duty is not None and not _identified(duty):
            return False
        rows = reader.assignments(
            tenant_id=principal.tenant_id, user_id=principal.user_id, as_of=as_of)
        for row in rows:
            if ((row.tenant_id, row.user_id, row.program_id, row.cohort_id,
                 row.duty)
                    == (principal.tenant_id, principal.user_id,
                        resource.program_id, resource.cohort_id, duty)
                    and row.valid_from <= as_of
                    and (row.valid_until is None or as_of < row.valid_until)
                    and (row.revoked_at is None or as_of < row.revoked_at)
                    and getattr(row, "group_id", None) == resource.group_id):
                return True
    except Exception:
        return False
    return False


def _scope_predicate_for(resource, cell, principal, duty):
    groups = () if resource.group_id is None else (resource.group_id,)
    redaction = "redacted" if cell.requires_redacted else None
    allow_ungrouped = cell.scope is Scope.ASSIGNED and resource.group_id is None
    if cell.scope is Scope.TENANT:
        return _predicate(Scope.TENANT, principal,
                          program_ids=() if resource.program_id is None else (resource.program_id,),
                          cohort_ids=() if resource.cohort_id is None else (resource.cohort_id,),
                          group_ids=groups, allowed_states=cell.allowed_states,
                          redaction_status=redaction)
    if cell.scope is Scope.OWN:
        return _predicate(Scope.OWN, principal,
                          program_ids=() if resource.program_id is None else (resource.program_id,),
                          cohort_ids=() if resource.cohort_id is None else (resource.cohort_id,),
                          group_ids=groups, duty=duty,
                          allowed_states=cell.allowed_states,
                          redaction_status=redaction)
    return _predicate(Scope.ASSIGNED, principal,
                      program_ids=() if resource.program_id is None else (resource.program_id,),
                      cohort_ids=() if resource.cohort_id is None else (resource.cohort_id,),
                      group_ids=groups, duty=duty,
                      allow_ungrouped_group=allow_ungrouped,
                      allowed_states=cell.allowed_states,
                      redaction_status=redaction)


def authorize(*, principal, resource, action, purpose, as_of, features,
              assignments, assignment_duty, grant, resolve_audit_reference,
              fresh_step_up, authority_current, artifact_parties,
              eligible_reviewers, record_event, individual=False,
              policy_version=None):
    """Evaluate one request in W04-04 E1-E11 order and return obligations.

    The caller derives ``purpose`` from the endpoint and enforces the returned
    projection, suppression, synthetic label and scope predicate. Any missing,
    malformed or exceptional evidence is a denial. The bundle is code-owned;
    it is not accepted from a request, tenant or caller-supplied rule table.
    """
    bundle = CANONICAL_BUNDLE
    try:
        return _authorize(
            principal=principal, resource=resource, action=action, purpose=purpose,
            as_of=as_of, features=features, assignments=assignments,
            assignment_duty=assignment_duty, grant=grant,
            resolve_audit_reference=resolve_audit_reference,
            fresh_step_up=fresh_step_up, authority_current=authority_current,
            artifact_parties=artifact_parties, eligible_reviewers=eligible_reviewers,
            record_event=record_event, individual=individual, bundle=bundle,
            policy_version=policy_version,
        )
    except Exception:
        try:
            return _deny(
                now=as_of, bundle=bundle, principal=principal, resource=resource,
                action=action, decision=Decision.DENY,
                reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
            )
        except Exception:
            return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                POLICY_VERSION)


def _endpoint_cell(bundle, principal, resource, action, purpose):
    """Apply purpose-bound W04-03 endpoint cells to individual operations."""
    role = principal.active_role
    cell = bundle.cell(role, resource.resource_type, action)
    # PR42-PO-functional-approval: C-12/C-13 only, with a protected projection.
    if (resource.resource_type == "R18" and role is Role.TRAINING_MANAGER
            and purpose in _R18_READ_PURPOSES):
        if action is not Action.READ:
            return None
        return Cell(
            role=role, resource_type="R18", action=Action.READ, scope=Scope.ASSIGNED,
            projection=_projection("R18", role), suppress=True, grant_type=None,
            grant_only_if_individual=False, purpose_code=purpose, step_up=False,
            sod=False, request_only=False, sensitive_config=False, authority_required=True,
            allowed_states=None,
        )
    # PR43-PO-functional-approval: endpoint-specific MEOfficer follow-up READ.
    if (resource.resource_type, role, purpose) == (
            "R19", Role.ME_OFFICER, R19_FOLLOW_UP_DETAIL_PURPOSE):
        if action is not Action.READ:
            return None
        return Cell(
            role=role, resource_type="R19", action=Action.READ, scope=Scope.ASSIGNED,
            projection=_projection("R19", role), suppress=True, grant_type=None,
            grant_only_if_individual=False, purpose_code=purpose, step_up=False,
            sod=False, request_only=False, sensitive_config=False, authority_required=True,
            allowed_states=None,
        )
    if (resource.resource_type, role, action, purpose) == (
            "R16", Role.ME_OFFICER, Action.CREATE, R16_FEEDBACK_PURPOSE):
        return replace(
            bundle.cell(role, "R16", Action.READ), action=Action.CREATE,
            authority_required=True, suppress=True, allowed_states=frozenset({"draft"}),
            purpose_code=R16_FEEDBACK_PURPOSE,
        )
    # PR40-PO-functional-approval: scoped TrainingManager commands only.
    if resource.resource_type == "R16" and role is Role.TRAINING_MANAGER and (
            (action, purpose) in (
                (Action.UPDATE, R16_REVIEWER_ASSIGNMENT_PURPOSE),
                (Action.CREATE, R16_ESCALATION_PURPOSE),
            )):
        return replace(
            bundle.cell(role, "R16", Action.READ), action=action,
            authority_required=True, suppress=True, purpose_code=purpose,
            allowed_states=frozenset({"draft", "pending_review", "pending_reviewer"}),
        )
    # W04-04 section 4.1: an OrgAdmin may propose a retention schedule version. OD-05
    # blocks disclosure configuration, so every other R01 update keeps the sensitive cell.
    if ((resource.resource_type, role, action, purpose) == (
            "R01", Role.ORG_ADMIN, Action.UPDATE, RETENTION_PROPOSE_PURPOSE)
            and resource.state == "proposed"
            and (resource.resource_id, resource.program_id, resource.cohort_id,
                 resource.group_id) == (None, None, None, None)):
        return replace(cell, sensitive_config=False, purpose_code=purpose)
    # D-02 assigns attempt policy drafting to ME; W04-03 section 6.2 does the same for
    # assessment occurrences. Preserve R08 assigned scope.
    if resource.resource_type == "R08" and purpose in ("attempt-policies", "assessment-occurrences"):
        if role is Role.ME_OFFICER and action is Action.CREATE:
            update = bundle.cell(role, "R08", Action.UPDATE)
            return replace(update, action=action, allowed_states=frozenset({"draft"})) if update else None
    if (purpose, resource.resource_type, action) == ("import_discard", "R10", Action.CREATE):
        return replace(cell, step_up=False) if cell is not None else None
    if (purpose, resource.resource_type, action) == ("P-10", "R03", Action.READ):
        return cell if cell is not None and cell.scope is Scope.ASSIGNED else None
    if (purpose, resource.resource_type, action) == ("P-11", "R03", Action.CREATE):
        return replace(cell, scope=Scope.ASSIGNED) if cell is not None else None
    if (purpose, resource.resource_type, action) == ("P-12", "R04", Action.READ):
        if role in (Role.ORG_ADMIN, Role.TRAINING_MANAGER):
            return replace(bundle.cell(role, "R04", Action.CREATE), action=Action.READ)
    return cell


def _current_authority(check, principal, resource, as_of):
    try:
        return callable(check) and check(principal, resource, as_of) is True
    except Exception:
        return False


def _r18_read_scope(resource, assignment_duty, individual):
    return (assignment_duty == "manager" and individual is False
            and _identified(resource.program_id) and _identified(resource.cohort_id))


def _authorize(*, principal, resource, action, purpose, as_of, features,
               assignments, assignment_duty, grant, resolve_audit_reference,
               fresh_step_up, authority_current, artifact_parties,
               eligible_reviewers, record_event, individual, bundle,
               policy_version):
    try:
        action = action if isinstance(action, Action) else Action(action)
    except (TypeError, ValueError):
        action = None
    if (not _principal_valid(principal) or not _resource_valid(resource)
            or action is None or not _aware(as_of)):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.UNAUTHENTICATED if not _principal_valid(principal)
                     else ReasonCode.INVALID_REQUEST, recorder=record_event)
    if policy_version is not None and policy_version != bundle.version:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.POLICY_VERSION_MISMATCH, recorder=record_event)
    if not isinstance(features, FeatureFlags) or not all(
            type(value) is bool for value in (features.nlp_enabled,
                                              features.l3_enabled,
                                              features.export_enabled)):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.INVALID_REQUEST, recorder=record_event)
    if resource.tenant_id != principal.tenant_id:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.NOT_FOUND,
                     reason=ReasonCode.TENANT_SCOPE, recorder=record_event)
    if resource.privacy_level != "L2":
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.PRIVACY_LEVEL, recorder=record_event)
    if features.nlp_enabled or features.l3_enabled:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.FEATURE_DISABLED, recorder=record_event)
    if action is Action.EXPORT and features.export_enabled is not True:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.FEATURE_DISABLED, recorder=record_event)
    cell = _endpoint_cell(bundle, principal, resource, action, purpose)
    if cell is None:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.NO_RULE, recorder=record_event)
    if (cell.resource_type, cell.role, cell.action) == ("R15", Role.ME_OFFICER, Action.READ):
        if (purpose != R15_AGGREGATE_PURPOSE or assignment_duty != "me"
                or individual is not False or resource.program_id is None
                or resource.cohort_id is None or resource.group_id is not None):
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.DENY,
                         reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                         matched_rule_id=cell.rule_id)
    if cell.purpose_code in _R18_READ_PURPOSES and (
            not _r18_read_scope(resource, assignment_duty, individual)
            or not _identified(resource.resource_id)):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.NOT_FOUND,
                     reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.purpose_code == R19_FOLLOW_UP_DETAIL_PURPOSE and (
            assignment_duty != "me" or individual is not False
            # Every follow-up belongs to a grouped action (migrations 023 and 024).
            or not all(_identified(value) for value in (
                resource.resource_id, resource.program_id, resource.cohort_id, resource.group_id))):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.NOT_FOUND,
                     reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    r16_command_duty = {
        R16_FEEDBACK_PURPOSE: "me",
        R16_REVIEWER_ASSIGNMENT_PURPOSE: "manager",
        R16_ESCALATION_PURPOSE: "manager",
    }.get(cell.purpose_code)
    if r16_command_duty is not None and (
            assignment_duty != r16_command_duty or individual is not False
            or not all(_identified(value) for value in (
                resource.resource_id, resource.program_id, resource.cohort_id))
            or resource.group_id is not None):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.sensitive_config:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.OD05_BLOCKED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if not _identified(purpose):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.INVALID_REQUEST, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if purpose in ("skill_definition_group_review", "skill_definition_group_retire", "attempt_policy_review"):
        attempt_policy = purpose == "attempt_policy_review"
        retire = purpose == "skill_definition_group_retire"
        if not (
            resource.tenant_id == principal.tenant_id
            and resource.resource_type == ("R08" if attempt_policy else "R07")
            and action in ((Action.APPROVE,) if attempt_policy or retire else (Action.READ, Action.APPROVE))
            and principal.active_role is Role.EXPERT_APPROVER
            and cell.scope is Scope.ASSIGNED
            and resource.state == ("approved" if retire else "submitted")
            and all(_identified(value) for value in (
                resource.resource_id, resource.program_id, resource.cohort_id, resource.created_by,
            ))
            and (_identified(resource.group_id) or (attempt_policy and resource.group_id is None))
            and resource.created_by != principal.user_id
            and callable(authority_current)
            and authority_current(principal, resource, as_of) is True
        ):
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.NOT_FOUND,
                         reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                         matched_rule_id=cell.rule_id)
    elif cell.scope is Scope.TENANT:
        if resource.tenant_id != principal.tenant_id:
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.NOT_FOUND,
                         reason=ReasonCode.TENANT_SCOPE, recorder=record_event,
                         matched_rule_id=cell.rule_id)
    elif cell.scope is Scope.OWN:
        if not any(_identified(value) and value == principal.user_id
                   for value in (resource.owner_id, resource.subject_id,
                                 resource.created_by)):
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.NOT_FOUND,
                         reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                         matched_rule_id=cell.rule_id)
    elif not _within_scope(reader=assignments, principal=principal, resource=resource,
                           duty=assignment_duty, as_of=as_of):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action,
                     decision=(Decision.NOT_FOUND if action is Action.READ
                               else Decision.DENY),
                     reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    grant_required = cell.grant_type is not None and (
        not cell.grant_only_if_individual or individual is True)
    if grant_required and not _grant_usable(
            grant, principal, resource, action, purpose, as_of,
            resolve_audit_reference):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.GRANT_MISSING if grant is None
                     else ReasonCode.GRANT_INVALID, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.allowed_states is not None and resource.state not in cell.allowed_states:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.STATE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.requires_redacted and resource.redaction_status != "redacted":
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.STATE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.sod:
        if not isinstance(artifact_parties, frozenset) or not all(
                _identified(value) for value in artifact_parties):
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.DENY,
                         reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
                         matched_rule_id=cell.rule_id)
        if principal.user_id in artifact_parties:
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.DENY,
                         reason=ReasonCode.COI, recorder=record_event,
                         matched_rule_id=cell.rule_id, coi_result="party")
        if not isinstance(eligible_reviewers, frozenset) or not all(
                _identified(value) for value in eligible_reviewers):
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.PENDING_REVIEWER,
                         reason=ReasonCode.PENDING_REVIEWER, recorder=record_event,
                         matched_rule_id=cell.rule_id)
        if not (eligible_reviewers - artifact_parties):
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.PENDING_REVIEWER,
                         reason=ReasonCode.PENDING_REVIEWER, recorder=record_event,
                         matched_rule_id=cell.rule_id, coi_result="no_alternative")
        if principal.user_id not in eligible_reviewers:
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.DENY,
                         reason=ReasonCode.REVIEWER_INELIGIBLE, recorder=record_event,
                         matched_rule_id=cell.rule_id)
    if cell.authority_required and not _current_authority(
            authority_current, principal, resource, as_of):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.step_up:
        if fresh_step_up is not True:
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=resource,
                         action=action, decision=Decision.REAUTH_REQUIRED,
                         reason=ReasonCode.STEP_UP_REQUIRED, recorder=record_event,
                         matched_rule_id=cell.rule_id)
    obligations = Obligations(
        projection_profile=cell.projection,
        suppress_required=cell.suppress,
        audit_required=True,
        synthetic_label_required=True,
        request_only=cell.request_only,
        scope_predicate=_scope_predicate_for(resource, cell, principal, assignment_duty),
        suppression_floor=THRESHOLD_FLOOR,
        complementary_suppression=cell.suppress,
        rotate_session_required=False,
    )
    permit_event = _event(
        now=as_of, bundle=bundle, principal=principal, resource=resource,
        action=action, outcome=AuditOutcome.PERMITTED, reason=ReasonCode.PERMITTED,
        matched_rule_id=cell.rule_id,
        grant_id=grant.grant_id if grant_required and isinstance(grant, Grant) else None,
    )
    if not _record(record_event, permit_event):
        return _result(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE, bundle,
                       matched_rule_id=cell.rule_id)
    return _result(Decision.PERMIT, ReasonCode.PERMITTED, bundle,
                   matched_rule_id=cell.rule_id,
                   grant_id=grant.grant_id if grant_required and isinstance(grant, Grant) else None,
                   obligations=obligations)


def _grant_usable_list(grant, principal, resource_type, action, purpose,
                       program_id, cohort_id, group_id, as_of, resolver):
    try:
        if not _grant_identifiers_valid(grant):
            return False
        capability = GRANT_CAPABILITIES.get(grant.grant_type)
        if capability is None or grant.requester_role is not Role.ORG_ADMIN:
            return False
        if grant.status is not GrantStatus.ACTIVE:
            return False
        if effective_grant_status(grant, as_of) is not GrantStatus.ACTIVE:
            return False
        if not (grant.valid_from <= as_of < grant.valid_to):
            return False
        if (grant.tenant_id, grant.grantee_user_id, grant.grantee_role) != (
                principal.tenant_id, principal.user_id, principal.active_role):
            return False
        if grant.grantee_role not in capability.grantee_roles:
            return False
        if resource_type not in capability.resource_types or action not in capability.actions:
            return False
        if not (_identified(purpose) and purpose == grant.purpose_code
                == capability.purpose_code):
            return False
        if grant.approved_by in (grant.requested_by, grant.grantee_user_id):
            return False
        if grant.grant_type is not GrantType.SENSITIVE_ROLE and not grant.scope.program_ids:
            return False
        if program_id is not None and grant.scope.program_ids:
            if program_id not in grant.scope.program_ids:
                return False
        if cohort_id is not None and grant.scope.cohort_ids:
            if cohort_id not in grant.scope.cohort_ids:
                return False
        if group_id is not None and grant.scope.group_ids:
            if group_id not in grant.scope.group_ids:
                return False
        return _resolve_audit(resolver, grant.tenant_id, grant.audit_ref, grant.grant_id)
    except (AttributeError, TypeError, ValueError):
        return False


def authorize_list(*, principal, resource_type, purpose, as_of, features,
                   assignments, assignment_duty, grant, resolve_audit_reference,
                   fresh_step_up, artifact_parties, record_event,
                   program_id=None, cohort_id=None, group_id=None,
                   individual=False, privacy_level="L2", action=Action.READ,
                   policy_version=None, authority_current=None):
    """Authorize a query and return a scope predicate, never filtered rows.

    The storage layer must apply the predicate before counting, paging or
    aggregating. This function does not load a resource and therefore cannot
    leak a row that the predicate would exclude. For C-12, the caller
    supplies one trusted program/cohort and current session authority, then
    authorizes each returned record before release with certified disclosure.
    """
    bundle = CANONICAL_BUNDLE
    try:
        return _authorize_list(
            principal=principal, resource_type=resource_type, purpose=purpose,
            as_of=as_of, features=features, assignments=assignments,
            assignment_duty=assignment_duty, grant=grant,
            resolve_audit_reference=resolve_audit_reference,
            fresh_step_up=fresh_step_up, artifact_parties=artifact_parties,
            record_event=record_event, program_id=program_id, cohort_id=cohort_id,
            group_id=group_id, individual=individual, privacy_level=privacy_level,
            action=action, bundle=bundle, policy_version=policy_version,
            authority_current=authority_current,
        )
    except Exception:
        return PolicyResult(Decision.DENY, ReasonCode.EVIDENCE_UNAVAILABLE, POLICY_VERSION)


def _authorize_list(*, principal, resource_type, purpose, as_of, features,
                    assignments, assignment_duty, grant,
                    resolve_audit_reference, fresh_step_up, artifact_parties,
                    record_event, program_id, cohort_id, group_id, individual,
                    privacy_level, action, bundle, policy_version, authority_current):
    try:
        action = action if isinstance(action, Action) else Action(action)
    except (TypeError, ValueError):
        action = None
    probe = Resource(
        tenant_id=principal.tenant_id if _principal_valid(principal) else "",
        resource_type=resource_type,
        resource_id=None, program_id=program_id, cohort_id=cohort_id,
        owner_id=None, state="ready", privacy_level=privacy_level,
        group_id=group_id,
    )
    if (not _principal_valid(principal) or action is not Action.READ
            or resource_type not in RESOURCE_TYPES or not _aware(as_of)
            or not _resource_valid(probe)):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.INVALID_REQUEST, recorder=record_event)
    if policy_version is not None and policy_version != bundle.version:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.POLICY_VERSION_MISMATCH, recorder=record_event)
    if not isinstance(features, FeatureFlags) or features.nlp_enabled or features.l3_enabled:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.FEATURE_DISABLED, recorder=record_event)
    if privacy_level != "L2":
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.PRIVACY_LEVEL, recorder=record_event)
    if purpose == R18_ACTION_LIST_PURPOSE and resource_type == "R18":
        cell = _endpoint_cell(bundle, principal, probe, action, purpose)
    else:
        cell = bundle.cell(principal.active_role, resource_type, action)
    # API-F-04 authorizes one concrete cohort through authorize().
    if cell is None or (resource_type == "R15" and principal.active_role is Role.ME_OFFICER):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.NO_RULE, recorder=record_event)
    if not _identified(purpose):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.INVALID_REQUEST, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    r18_manager_list = cell.purpose_code == R18_ACTION_LIST_PURPOSE
    if r18_manager_list and not _r18_read_scope(probe, assignment_duty, individual):
        # Keep grouped facts paired to one program/cohort before flattening the predicate.
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.NOT_FOUND,
                     reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.scope is Scope.ASSIGNED and not _identified(assignment_duty):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.INVALID_REQUEST, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if not callable(getattr(assignments, "assignments", None)) and cell.scope is Scope.ASSIGNED:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    grant_required = cell.grant_type is not None and (
        not cell.grant_only_if_individual or individual is True)
    if grant_required and not _grant_usable_list(
            grant, principal, resource_type, action, purpose, program_id,
            cohort_id, group_id, as_of, resolve_audit_reference):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.GRANT_MISSING if grant is None
                     else ReasonCode.GRANT_INVALID, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.step_up and fresh_step_up is not True:
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.REAUTH_REQUIRED,
                     reason=ReasonCode.STEP_UP_REQUIRED, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    if cell.scope is Scope.ASSIGNED:
        facts = _assignment_facts(assignments, principal, assignment_duty, as_of)
        if not facts:
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                         action=action,
                         decision=(Decision.DENY if facts is None
                                   else Decision.NOT_FOUND),
                         reason=(ReasonCode.EVIDENCE_UNAVAILABLE if facts is None
                                 else ReasonCode.SCOPE_DENIED),
                         recorder=record_event, matched_rule_id=cell.rule_id)
        selected = facts
        if program_id is not None:
            selected = frozenset(fact for fact in selected
                                 if fact[0] == program_id)
        if cohort_id is not None:
            selected = frozenset(fact for fact in selected
                                 if fact[1] == cohort_id)
        if group_id is not None:
            selected = frozenset(fact for fact in selected
                                 if fact[2] == group_id)
        if grant_required and isinstance(grant, Grant):
            if grant.scope.program_ids:
                selected = frozenset(fact for fact in selected
                                     if fact[0] in grant.scope.program_ids)
            if grant.scope.cohort_ids:
                selected = frozenset(fact for fact in selected
                                     if fact[1] in grant.scope.cohort_ids)
            if grant.scope.group_ids:
                selected = frozenset(fact for fact in selected
                                     if fact[2] in grant.scope.group_ids)
        if not selected:
            return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                         action=action, decision=Decision.NOT_FOUND,
                         reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                         matched_rule_id=cell.rule_id)
        programs = frozenset(fact[0] for fact in selected)
        cohorts = frozenset(fact[1] for fact in selected if fact[1] is not None)
        groups = frozenset(fact[2] for fact in selected if fact[2] is not None)
        allow_ungrouped = any(fact[2] is None for fact in selected)
    else:
        programs = frozenset({program_id}) if program_id is not None else frozenset()
        cohorts = frozenset({cohort_id}) if cohort_id is not None else frozenset()
        groups = frozenset({group_id}) if group_id is not None else frozenset()
        allow_ungrouped = False
        if grant_required and isinstance(grant, Grant):
            if grant.scope.program_ids:
                programs = programs & grant.scope.program_ids
            if grant.scope.cohort_ids:
                cohorts = cohorts & grant.scope.cohort_ids
            if grant.scope.group_ids:
                groups = groups & grant.scope.group_ids
                allow_ungrouped = False
            if ((grant.scope.program_ids and not programs)
                    or (grant.scope.cohort_ids and not cohorts)
                    or (grant.scope.group_ids and not groups)):
                return _deny(now=as_of, bundle=bundle, principal=principal,
                             resource=probe, action=action, decision=Decision.NOT_FOUND,
                             reason=ReasonCode.SCOPE_DENIED, recorder=record_event,
                             matched_rule_id=cell.rule_id)
    if r18_manager_list and not _current_authority(
            authority_current, principal, probe, as_of):
        return _deny(now=as_of, bundle=bundle, principal=principal, resource=probe,
                     action=action, decision=Decision.DENY,
                     reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
                     matched_rule_id=cell.rule_id)
    predicate = _predicate(
        cell.scope, principal, program_ids=programs, cohort_ids=cohorts,
        group_ids=groups, allow_ungrouped_group=allow_ungrouped,
        duty=assignment_duty, allowed_states=cell.allowed_states,
        redaction_status=("redacted" if cell.requires_redacted else None),
    )
    obligations = Obligations(
        projection_profile=cell.projection,
        suppress_required=cell.suppress,
        audit_required=True,
        synthetic_label_required=True,
        request_only=False,
        scope_predicate=predicate,
        suppression_floor=THRESHOLD_FLOOR,
        complementary_suppression=cell.suppress,
        rotate_session_required=False,
    )
    permit_event = _event(
        now=as_of, bundle=bundle, principal=principal, resource=probe,
        action=action, outcome=AuditOutcome.PERMITTED, reason=ReasonCode.PERMITTED,
        matched_rule_id=cell.rule_id,
        grant_id=grant.grant_id if grant_required and isinstance(grant, Grant) else None,
    )
    if not _record(record_event, permit_event):
        return _result(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE, bundle,
                       matched_rule_id=cell.rule_id)
    return _result(Decision.PERMIT, ReasonCode.PERMITTED, bundle,
                   matched_rule_id=cell.rule_id,
                   grant_id=grant.grant_id if grant_required and isinstance(grant, Grant) else None,
                   obligations=obligations)


def _grant_probe(grant):
    tenant = grant.tenant_id if isinstance(grant, Grant) and _identified(grant.tenant_id) else ""
    return Resource(tenant, "R02", grant.grant_id if isinstance(grant, Grant) else None,
                    None, None, None, "pending", "L2")


def review_grant(*, grant, actor, as_of, authority_current,
                 resolve_audit_reference, fresh_step_up, record_event,
                 policy_version=None):
    """Approve a pending grant only with an independent, scoped, current Expert.

    The caller persists the AWAITING_DECISION -> ACTIVE transition atomically
    with the success audit. This function never activates a grant or infers a
    self-approval.
    """
    bundle = CANONICAL_BUNDLE
    probe = _grant_probe(grant)
    try:
        if not _principal_valid(actor) or not _aware(as_of):
            return PolicyResult(Decision.DENY, ReasonCode.INVALID_REQUEST,
                                bundle.version)
        if policy_version is not None and policy_version != bundle.version:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.POLICY_VERSION_MISMATCH,
                         recorder=record_event)
        if not _grant_identifiers_valid(grant):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=(grant.grant_id if isinstance(grant, Grant) else None))
        if (actor.active_role is not Role.EXPERT_APPROVER
                or actor.user_id != grant.approved_by
                or actor.tenant_id != grant.tenant_id):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.REVIEWER_INELIGIBLE, recorder=record_event,
                         grant_id=grant.grant_id)
        if grant.requester_role is not Role.ORG_ADMIN:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=grant.grant_id)
        if grant.approved_by in (grant.requested_by, grant.grantee_user_id):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.COI, recorder=record_event,
                         grant_id=grant.grant_id, coi_result="party")
        capability = GRANT_CAPABILITIES.get(grant.grant_type)
        if (capability is None or grant.grantee_role not in capability.grantee_roles
                or (grant.grant_type is not GrantType.SENSITIVE_ROLE
                    and not grant.scope.program_ids)):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=grant.grant_id)
        if (grant.grant_type is GrantType.SENSITIVE_ROLE
                and grant.grantee_role not in SENSITIVE_ROLES):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=grant.grant_id)
        if grant.status is not GrantStatus.AWAITING_DECISION:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=grant.grant_id)
        if not (grant.valid_from <= as_of < grant.valid_to):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=grant.grant_id)
        if grant.revoked_at is not None and as_of >= grant.revoked_at:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.GRANT_INVALID, recorder=record_event,
                         grant_id=grant.grant_id)
        if not _resolve_audit(resolve_audit_reference, grant.tenant_id,
                              grant.audit_ref, grant.grant_id):
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
                         grant_id=grant.grant_id)
        try:
            authorized = (callable(authority_current)
                          and authority_current(actor, grant, as_of) is True)
        except Exception:
            authorized = False
        if not authorized:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event,
                         grant_id=grant.grant_id)
        if fresh_step_up is not True:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.REAUTH_REQUIRED,
                         reason=ReasonCode.STEP_UP_REQUIRED, recorder=record_event,
                         grant_id=grant.grant_id)
        event = _event(
            now=as_of, bundle=bundle, principal=actor, resource=probe,
            action=Action.APPROVE, outcome=AuditOutcome.PERMITTED,
            reason=ReasonCode.PERMITTED, matched_rule_id=f"grant:{grant.grant_type.value}",
            grant_id=grant.grant_id,
        )
        if not _record(record_event, event):
            return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                bundle.version, grant_id=grant.grant_id)
        return PolicyResult(
            Decision.PERMIT, ReasonCode.PERMITTED, bundle.version,
            matched_rule_id=f"grant:{grant.grant_type.value}",
            grant_id=grant.grant_id,
            obligations=Obligations(
                None, False, True, True, False,
                _predicate(Scope.TENANT, actor),
                suppression_floor=THRESHOLD_FLOOR,
                complementary_suppression=False,
                rotate_session_required=False,
            ),
        )
    except Exception:
        try:
            return _deny(now=as_of, bundle=bundle, principal=actor, resource=probe,
                         action=Action.APPROVE, decision=Decision.DENY,
                         reason=ReasonCode.EVIDENCE_UNAVAILABLE, recorder=record_event)
        except Exception:
            return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                POLICY_VERSION)


def _config_event(*, now, principal, revision, current_version, reason, bundle):
    valid_principal = _principal_valid(principal)
    before_reference = (f"config_version:{current_version}"
                        if type(current_version) is int and current_version > 0
                        else None)
    after_reference = (f"config_version:{revision.new_version}"
                       if isinstance(revision, ConfigRevision)
                       and type(revision.new_version) is int
                       and revision.new_version > 0 else None)
    versions = ()
    if (type(current_version) is int and current_version > 0
            and isinstance(revision, ConfigRevision)
            and type(revision.new_version) is int and revision.new_version > 0):
        versions = (str(current_version), str(revision.new_version))
    return AuditEvent(
        event_id=token_urlsafe(16),
        occurred_at=now,
        event_type="governance.config_decision",
        tenant_id=principal.tenant_id if valid_principal else None,
        actor_id=principal.user_id if valid_principal else None,
        actor_role=principal.active_role.value if valid_principal else None,
        resource_type="R01",
        resource_id=None,
        action="config_version",
        outcome=AuditOutcome.DENIED,
        reason_code=reason.value,
        policy_version=bundle.version,
        reference=(revision.audit_reference
                   if isinstance(revision, ConfigRevision)
                   and _identified(revision.audit_reference) else None),
        before_reference=before_reference,
        after_reference=after_reference,
        coi_result="od05_open",
        versions=versions,
    )


def review_config_revision(*, principal, revision, current_version, threshold_floor,
                           independent_approval, risk_review_recorded,
                           institutional_authorization_recorded, as_of,
                           resolve_audit_reference, fresh_step_up, record_event,
                           policy_version=None):
    """Classify a modeled protection change. OD-05 keeps every path denied.

    The authenticated OrgAdmin principal is required so the denial event is
    attributable; the tenant is derived from that principal, never from a
    caller-supplied parameter. The approval and review flags are accepted only
    so callers cannot forget them; they can never unlock a permit. A later
    signed OD-05 decision and a new platform policy version are required before
    any sensitive change can be represented as permitted.
    """
    bundle = CANONICAL_BUNDLE
    try:
        valid_principal = (_principal_valid(principal)
                           and principal.active_role is Role.ORG_ADMIN)
        valid_revision = (
            isinstance(revision, ConfigRevision)
            and type(revision.expected_version) is int and revision.expected_version > 0
            and type(revision.new_version) is int and revision.new_version > 0
            and type(revision.threshold) is int
            and type(revision.nlp_enabled) is bool
            and type(revision.l3_enabled) is bool
            and _identified(revision.audit_reference)
        )
        if not _principal_valid(principal):
            reason = ReasonCode.UNAUTHENTICATED
        elif principal.active_role is not Role.ORG_ADMIN:
            reason = ReasonCode.INVALID_REQUEST
        elif not valid_revision or not _aware(as_of):
            reason = ReasonCode.INVALID_REQUEST
        elif policy_version is not None and policy_version != bundle.version:
            reason = ReasonCode.POLICY_VERSION_MISMATCH
        elif (type(current_version) is not int or current_version < 1
              or revision.expected_version != current_version
              or revision.new_version <= current_version):
            reason = ReasonCode.VERSION_CONFLICT
        elif (type(threshold_floor) is not int or threshold_floor < THRESHOLD_FLOOR
              or revision.threshold < max(threshold_floor, THRESHOLD_FLOOR)):
            reason = ReasonCode.THRESHOLD_FLOOR
        elif revision.nlp_enabled is not False or revision.l3_enabled is not False:
            reason = ReasonCode.FEATURE_DISABLED
        elif fresh_step_up is not True:
            reason = ReasonCode.STEP_UP_REQUIRED
        elif not (independent_approval is True
                  and risk_review_recorded is True
                  and institutional_authorization_recorded is True):
            reason = ReasonCode.OD05_BLOCKED
        elif not _resolve_audit(resolve_audit_reference, principal.tenant_id,
                                revision.audit_reference, "R01"):
            reason = ReasonCode.EVIDENCE_UNAVAILABLE
        else:
            reason = ReasonCode.OD05_BLOCKED
        event = _config_event(now=as_of, principal=principal, revision=revision,
                              current_version=current_version, reason=reason,
                              bundle=bundle)
        if not _record(record_event, event):
            return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                bundle.version)
        return PolicyResult(Decision.DENY, reason, bundle.version,
                            matched_rule_id="R01:OrgAdmin:U")
    except Exception:
        try:
            event = _config_event(now=as_of, principal=principal, revision=revision,
                                  current_version=current_version,
                                  reason=ReasonCode.EVIDENCE_UNAVAILABLE,
                                  bundle=bundle)
            if not _record(record_event, event):
                return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                    POLICY_VERSION)
        except Exception:
            pass
        return PolicyResult(Decision.DENY, ReasonCode.EVIDENCE_UNAVAILABLE,
                            POLICY_VERSION)


def _switch_event(*, now, principal, target, outcome, reason, bundle):
    return AuditEvent(
        event_id=token_urlsafe(16),
        occurred_at=now,
        event_type="auth.role_switch_decision",
        tenant_id=principal.tenant_id if _principal_valid(principal) else None,
        actor_id=principal.user_id if _principal_valid(principal) else None,
        actor_role=(principal.active_role.value if _principal_valid(principal) else None),
        resource_type="R02",
        resource_id=None,
        action="role_switch",
        outcome=outcome,
        reason_code=(reason.value if outcome is AuditOutcome.DENIED else None),
        policy_version=bundle.version,
        reference=None,
        before_reference=(f"role:{principal.active_role.value}"
                          if _principal_valid(principal) else None),
        after_reference=f"role:{target.value}" if isinstance(target, Role) else None,
        coi_result=None,
        versions=(),
    )


def role_switch_decision(*, principal, target_role, assigned_roles, as_of,
                         fresh_step_up, record_event, policy_version=None):
    """Check an explicit switch; session rotation and SoD stay person-based.

    The active-role restriction lives in ``authorize``; switching never unions
    roles and never changes ``user_id``. A sensitive target needs a fresh
    step-up. The caller rotates the session and records the old and new roles.
    """
    bundle = CANONICAL_BUNDLE
    try:
        if (not _principal_valid(principal) or not isinstance(target_role, Role)
                or not isinstance(assigned_roles, frozenset)
                or not all(isinstance(role, Role) for role in assigned_roles)
                or principal.active_role not in assigned_roles
                or not _aware(as_of)):
            return PolicyResult(Decision.DENY, ReasonCode.INVALID_REQUEST,
                                bundle.version)
        if policy_version is not None and policy_version != bundle.version:
            return PolicyResult(Decision.DENY, ReasonCode.POLICY_VERSION_MISMATCH,
                                bundle.version)
        if target_role is principal.active_role or target_role not in assigned_roles:
            event = _switch_event(now=as_of, principal=principal, target=target_role,
                                  outcome=AuditOutcome.DENIED,
                                  reason=ReasonCode.ROLE_INVALID, bundle=bundle)
            if not _record(record_event, event):
                return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                    bundle.version)
            return PolicyResult(Decision.DENY, ReasonCode.ROLE_INVALID, bundle.version)
        if target_role in SENSITIVE_ROLES and fresh_step_up is not True:
            event = _switch_event(now=as_of, principal=principal, target=target_role,
                                  outcome=AuditOutcome.DENIED,
                                  reason=ReasonCode.STEP_UP_REQUIRED, bundle=bundle)
            if not _record(record_event, event):
                return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                    bundle.version)
            return PolicyResult(Decision.REAUTH_REQUIRED,
                                ReasonCode.STEP_UP_REQUIRED, bundle.version)
        event = _switch_event(now=as_of, principal=principal, target=target_role,
                              outcome=AuditOutcome.PERMITTED, reason=None,
                              bundle=bundle)
        if not _record(record_event, event):
            return PolicyResult(Decision.DENY, ReasonCode.AUDIT_UNAVAILABLE,
                                bundle.version)
        return PolicyResult(
            Decision.PERMIT, ReasonCode.PERMITTED, bundle.version,
            matched_rule_id="role_switch",
            obligations=Obligations(
                None, False, True, False, False,
                _predicate(Scope.TENANT, principal),
                suppression_floor=THRESHOLD_FLOOR,
                complementary_suppression=False,
                rotate_session_required=True,
            ),
        )
    except Exception:
        return PolicyResult(Decision.DENY, ReasonCode.EVIDENCE_UNAVAILABLE,
                            POLICY_VERSION)
