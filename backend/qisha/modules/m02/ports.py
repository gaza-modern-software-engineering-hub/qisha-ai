"""F05-01: M02's read-only contract for staff assignments owned by M03.

This is an interface, not an authorization engine or database model.
The M03 adapter is supplied through dependency injection; M02 does not
import M03. M02 remains responsible for current scope, validity, and
revocation checks before making an access decision.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Protocol, Sequence


class ImportRequestRejected(PermissionError):
    """M01 rejected authentication or verification of an unsafe import request."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class RosterAuthorityUnavailable(Exception):
    """Roster preflight could not verify current authority."""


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


def create_canonical_skill_definition_access(**bindings):
    from .skill_definition_access import CanonicalSkillDefinitionAccess

    return CanonicalSkillDefinitionAccess(**bindings)


def postgres_current_session(sql, proof):
    """Resolve the actor for an existing PostgreSQL transaction."""
    from .postgres_authority import current_session

    return current_session(sql, proof)


def postgres_request_context(headers, session_policy):
    """Build the request context required by the PostgreSQL policy binding."""
    from .postgres_authority import request_context

    return request_context(headers, session_policy)


def create_postgres_governance_handler(**bindings):
    """Compose durable role assignment and grant operations."""
    from .governance_postgres import PostgresGovernanceHandler

    return PostgresGovernanceHandler(**bindings)


def create_postgres_account_state_handler(**bindings):
    """Compose durable account state requests and decisions."""
    from .governance_postgres import PostgresAccountStateHandler

    return PostgresAccountStateHandler(**bindings)


def create_postgres_teach_results_handler(**bindings):
    """Compose the TEACH result policy with a bound PostgreSQL authority read."""
    from .governance_postgres import PostgresTeachResultsHandler

    return PostgresTeachResultsHandler(**bindings)


def bind_postgres_import_request(db, env, session_policy):
    from .import_access import bind_postgres_import_request as bind

    return bind(db, env, session_policy)


def import_access(headers, sessions, assignments, clock, record_event,
                  resolve_principal, resolve_review):
    """Construct the M01/M02 R10 policy adapter for S1-BL-025 imports."""
    from .import_access import import_access as _import_access

    return _import_access(headers, sessions, assignments, clock, record_event,
                          resolve_principal, resolve_review)


def create_canonical_roster_access(**bindings):
    from .roster_canonical_adapter import CanonicalRosterAccess

    return CanonicalRosterAccess(**bindings)


def create_postgres_feedback_authority(**bindings):
    from .recommendation_access import create_postgres_feedback_authority as create

    return create(**bindings)


def create_postgres_coordination_authority(**bindings):
    from .recommendation_access import create_postgres_coordination_authority as create

    return create(**bindings)


def create_postgres_audit_authority(*, staff_reader, record_event):
    """Compose R24 audit authorization with current M03 facts and durable audit."""
    from .audit_access import PostgresAuditAuthority

    return PostgresAuditAuthority(staff_reader, record_event)


def read_postgres_aggregate_inputs(sql, session_proof, requests):
    """Read only canonically authorized R13 input evidence."""
    from .aggregation_access import read_aggregate_inputs
    return read_aggregate_inputs(sql, session_proof, requests)


def resolve_postgres_aggregate_sources(sql, proof, csrf, components):
    from .aggregation_access import resolve_aggregate_sources
    return resolve_aggregate_sources(sql, proof, csrf, components)


def commit_postgres_aggregate(sql, proof, csrf, key, request, requests):
    from .aggregation_access import commit_aggregate
    return commit_aggregate(sql, proof, csrf, key, request, requests)


def postgres_staff_person(sql, *, tenant_id, account_id):
    """Read the opaque institutional identity through M01."""
    from .review_access import postgres_staff_person as resolve_staff_person

    return resolve_staff_person(sql, tenant_id=tenant_id, account_id=account_id)


def postgres_staff_party(sql, *, tenant_id, account_id):
    """Read the last verified institutional identity of a non-acting party through M01."""
    from .review_access import postgres_staff_party as resolve_staff_party

    return resolve_staff_party(sql, tenant_id=tenant_id, account_id=account_id)


def run_audited_command(connect, credentials, command, **options):
    """Run a command that commits one denial in place of its writes when refused."""
    from .refusal import run_audited

    return run_audited(connect, credentials, command, **options)


def create_postgres_followup_authority(**bindings):
    from .followup_access import create_postgres_followup_authority as create

    return create(**bindings)


def create_postgres_review_authority(**bindings):
    from .review_access import create_postgres_review_authority as create

    return create(**bindings)


def create_postgres_loop_authority(**bindings):
    from .loop_access import create_postgres_loop_authority as create

    return create(**bindings)
