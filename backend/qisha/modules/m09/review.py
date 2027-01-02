"""M09 independent review policy. No route or persistence is provided here."""

from dataclasses import dataclass, field
from datetime import datetime
import re

_STRONG_VERSION = re.compile(r'"([1-9][0-9]{0,18})"')
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DECISION_STATES = {"accept": "accepted", "modify": "modified", "reject": "rejected"}
_DELEGATED_ROLES = frozenset({"TrainingManager", "MEOfficer"})


class ReviewError(Exception):
    """A refusal. The reason is for the private audit and may be more specific than the code.

    errors holds the contract's field errors, each with a pointer and a code.
    """

    def __init__(self, status, code, *, reason=None, errors=()):
        super().__init__(code)
        self.status = status
        self.code = code
        self.reason = reason or code
        self.errors = errors


class ReviewDenied(ReviewError):
    def __init__(self, code, *, reason=None):
        status = {
            "review_authority_unavailable": 503,
            "review_content_unavailable": 503,
            "review_forbidden": 403,
            "step_up_required": 403,
            "state_conflict": 409,
            "if_match_required": 428,
            "version_conflict": 412,
            "invalid_request": 422,
            "invalid_review_content": 422,
        }[code]
        super().__init__(status, code, reason=reason)


@dataclass(frozen=True)
class ReviewScope:
    tenant_id: str
    program_id: str
    cohort_id: str
    recommendation_id: str


@dataclass(frozen=True)
class Reviewer:
    person_id: str
    user_id: str
    role: str


@dataclass(frozen=True)
class ReviewVersion:
    """Identity of the exact draft and append-only effective evidence reviewed."""

    version: int
    cycle: int
    draft_sha256: str
    evidence_sha256: str


@dataclass(frozen=True)
class ReviewerAssignment:
    scope: ReviewScope
    cycle: int
    reviewer: Reviewer


@dataclass(frozen=True)
class ReviewContext:
    """Locked recommendation and current parties from authoritative sources."""

    scope: ReviewScope
    state: str
    version: ReviewVersion
    assignment: ReviewerAssignment | None
    rule_drafter: str
    generation_requester: str
    cohort_trainers: frozenset[str]
    eligible_reviewers: frozenset[Reviewer]


@dataclass(frozen=True)
class ReviewDelegation:
    """References a grant verified against the current canonical M02 ledger."""

    grant_id: str
    reviewer: Reviewer
    scope: ReviewScope
    valid_from: datetime
    valid_until: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class ReviewAuthority:
    """Result of the canonical, current C-06 M01/M02 authorization binding.

    Only a trusted adapter supplies this object, after verifying session,
    CSRF, exact current staff authority, M02 policy and any institutional
    grant. Protected evidence also requires certified M11 proof for this
    reviewer and version, with the applicable projection and history
    bindings. A step-up proof must identify the same session and auth epoch.
    """

    scope: ReviewScope
    reviewer: Reviewer
    session_id: str = field(repr=False)
    auth_epoch: int
    step_up_session_id: str = field(repr=False)
    step_up_epoch: int
    step_up_valid_until: datetime
    delegation: ReviewDelegation | None = None


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _eligible_role(role):
    return isinstance(role, str) and (role in _DELEGATED_ROLES or role == "ExpertApprover")


def independent_reviewers(context):
    """Filter an authoritative roster by person, including across account or role changes.

    Missing or malformed resolution raises. An empty, resolved set means
    there is no available independent reviewer.
    """
    if not isinstance(context, ReviewContext) or not isinstance(context.scope, ReviewScope) or not (
        all(_identified(identifier) for identifier in (
            context.scope.tenant_id, context.scope.program_id, context.scope.cohort_id,
            context.scope.recommendation_id, context.rule_drafter, context.generation_requester,
        ))
        and isinstance(context.cohort_trainers, frozenset)
        and all(_identified(person) for person in context.cohort_trainers)
        and isinstance(context.eligible_reviewers, frozenset)
        and all(
            isinstance(reviewer, Reviewer) and _identified(reviewer.person_id)
            and _identified(reviewer.user_id) and _eligible_role(reviewer.role)
            for reviewer in context.eligible_reviewers
        )
    ):
        raise ReviewDenied("review_authority_unavailable")
    parties = context.cohort_trainers | {context.rule_drafter, context.generation_requester}
    return frozenset(reviewer for reviewer in context.eligible_reviewers if reviewer.person_id not in parties)


def validate_coordination(context, *, actor_person_id, operation, reviewer_user_id=None):
    """Validate the requested command against a trusted, current roster.

    The transaction owns session and scope authorization, the immutable
    recommendation binding, and the resolver supplying stable person identities.
    """
    if not _identified(actor_person_id):
        raise ReviewDenied("review_authority_unavailable")
    candidates = independent_reviewers(context)
    if not _valid_version(context.version):
        raise ReviewDenied("review_authority_unavailable")
    if context.state not in {"draft", "pending_review", "pending_reviewer"}:
        raise ReviewDenied("state_conflict")
    if operation == "API-C-07":
        if reviewer_user_id is not None:
            raise ReviewDenied("invalid_request")
        if candidates:
            raise ReviewDenied("state_conflict")
        return None
    if operation != "API-C-05" or not _identified(reviewer_user_id):
        raise ReviewDenied("invalid_request")
    selected = [reviewer for reviewer in candidates
                if reviewer.user_id == reviewer_user_id and reviewer.person_id != actor_person_id]
    if len(selected) != 1:
        conflict = any(reviewer.user_id == reviewer_user_id
                       and (reviewer not in candidates or reviewer.person_id == actor_person_id)
                       for reviewer in context.eligible_reviewers)
        raise ReviewDenied("review_forbidden", reason="separation_of_duties" if conflict else None)
    return selected[0]


def _valid_version(version):
    return (
        isinstance(version, ReviewVersion)
        and type(version.version) is int and 0 < version.version < 2**63
        and type(version.cycle) is int and 0 < version.cycle < 2**63
        and all(isinstance(digest, str) and _SHA256.fullmatch(digest)
                for digest in (version.draft_sha256, version.evidence_sha256))
    )


def validate_review(context, *, session_proof, presented_version, if_match,
                    decision, reason, modified_text, now, authorize, validate_content):
    """Return the proposed state for a current, assigned human decision.

    Supply a current locked context, resolve canonical C-06 authorization
    for this exact scope and evidence, and validate reason/text with the
    approved content provider. Call again with freshly resolved authority
    and data before publication. Persist the reviewed version, private
    justification, status event and M12 audit in the same transaction.
    """
    if not _aware(now) or not callable(authorize) or not _identified(session_proof):
        raise ReviewDenied("review_authority_unavailable")
    candidates = independent_reviewers(context)
    try:
        authority = authorize(session_proof, context.scope, context.version, now)
    except Exception:
        raise ReviewDenied("review_authority_unavailable") from None
    assignment = context.assignment
    if (
        not isinstance(authority, ReviewAuthority) or authority.scope != context.scope
        or not isinstance(authority.reviewer, Reviewer) or authority.reviewer not in candidates
        or not isinstance(assignment, ReviewerAssignment) or assignment.scope != context.scope
        or assignment.reviewer != authority.reviewer
    ):
        raise ReviewDenied("review_forbidden")
    if (
        not _identified(authority.session_id) or type(authority.auth_epoch) is not int
        or authority.auth_epoch < 0 or authority.step_up_session_id != authority.session_id
        or type(authority.step_up_epoch) is not int or authority.step_up_epoch != authority.auth_epoch
        or not _aware(authority.step_up_valid_until) or now >= authority.step_up_valid_until
    ):
        raise ReviewDenied("step_up_required")
    if authority.reviewer.role in _DELEGATED_ROLES:
        grant = authority.delegation
        if (
            not isinstance(grant, ReviewDelegation) or not _identified(grant.grant_id)
            or grant.reviewer != authority.reviewer or grant.scope != context.scope
            or grant.revoked_at is not None
            or not _aware(grant.valid_from) or not _aware(grant.valid_until)
            or not grant.valid_from <= now < grant.valid_until
        ):
            raise ReviewDenied("review_forbidden")
    if context.state != "pending_review":
        raise ReviewDenied("state_conflict")
    if not _valid_version(context.version) or type(assignment.cycle) is not int:
        raise ReviewDenied("review_authority_unavailable")
    if not isinstance(if_match, str) or not if_match:
        raise ReviewDenied("if_match_required")
    tag = _STRONG_VERSION.fullmatch(if_match)
    if (
        tag is None or int(tag[1]) != context.version.version
        or not _valid_version(presented_version) or presented_version != context.version
        or assignment.cycle != context.version.cycle
    ):
        raise ReviewDenied("version_conflict")
    if (
        not isinstance(decision, str) or decision not in _DECISION_STATES
        or not isinstance(reason, dict) or reason.keys() - {"code", "note"}
        or not _identified(reason.get("code"))
        or ("note" in reason and (not isinstance(reason["note"], str) or len(reason["note"]) > 1000))
        or (decision != "modify" and modified_text is not None)
        or (decision == "modify" and (
            not isinstance(modified_text, dict) or modified_text.keys() != {"ar", "en"}
            or any(not isinstance(value, str) or not value.strip() or len(value) > 2000
                   for value in modified_text.values())
        ))
    ):
        raise ReviewDenied("invalid_request")
    if not callable(validate_content):
        raise ReviewDenied("review_content_unavailable")
    try:
        valid_content = validate_content(decision, reason, modified_text)
    except Exception:
        raise ReviewDenied("review_content_unavailable") from None
    if valid_content is not True:
        raise ReviewDenied("invalid_review_content")
    return _DECISION_STATES[decision]
