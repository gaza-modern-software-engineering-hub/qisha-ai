"""Canonical M02 authorization for M12 audit endpoints."""

from uuid import uuid4

from psycopg.rows import tuple_row

from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .policy import (
    Action, Decision, FeatureFlags, POLICY_VERSION, Principal, ReasonCode,
    Resource, Role, authorize, authorize_list,
)
from .postgres_authority import current_session


_DUTIES = {
    Role.TRAINING_MANAGER: "manager",
    Role.ME_OFFICER: "me",
    Role.EXPERT_APPROVER: "reviewer",
}


class AuditDecisionUnavailable(OSError):
    """The request cannot be completed without its durable access decision."""


class _CurrentAssignments:
    def __init__(self, reader, actor):
        self._reader = reader
        self._actor = actor

    def assignments(self, *, tenant_id, user_id, as_of):
        return tuple(
            row for row in self._reader.assignments(
                tenant_id=tenant_id, user_id=user_id, as_of=as_of,
            )
            if self._actor.covers((row.program_id, row.cohort_id, row.group_id))
        )


class PostgresAuditAuthority:
    """Bind the R24 PDP and M03 fact reader to the current session transaction."""

    def __init__(self, staff_reader, record_event):
        self._staff_reader = staff_reader
        self._record_event = record_event

    def current(self, db, proof):
        return current_session(db, proof)

    def _record(self, db, event):
        if self._record_event(db, event) is not True:
            raise AuditDecisionUnavailable
        return True

    def _now(self, db):
        with db.cursor(row_factory=tuple_row) as cursor:
            return cursor.execute("SELECT clock_timestamp()").fetchone()[0]

    def scope_binding(self, db, proof, actor):
        """Bind a page cursor to current assignment tuples, including ungrouped."""
        duty = _DUTIES.get(actor.role)
        if duty is None:
            return ()
        assignments = _CurrentAssignments(self._staff_reader(db, proof), actor)
        rows = assignments.assignments(
            tenant_id=actor.tenant_id, user_id=actor.user_id, as_of=self._now(db),
        )
        scopes = {(row.program_id, row.cohort_id, row.group_id) for row in rows if row.duty == duty}
        return sorted(scopes, key=lambda scope: tuple(value or "" for value in scope))

    def _options(self, db, proof, actor, operation):
        now = self._now(db)
        return dict(
            principal=Principal(actor.tenant_id, actor.user_id, actor.role,
                                actor.session_id, actor.auth_epoch),
            purpose=operation, as_of=now, features=FeatureFlags(False, False, False),
            assignments=_CurrentAssignments(self._staff_reader(db, proof), actor),
            assignment_duty=_DUTIES.get(actor.role), grant=None,
            resolve_audit_reference=None, artifact_parties=None,
            fresh_step_up=actor.fresh_step_up,
            authority_current=lambda principal, resource, at: actor.covers(
                (resource.program_id, resource.cohort_id, resource.group_id)),
            record_event=lambda event: self._record(db, event),
        )

    def permitted(self, db, proof, actor, operation, *, event_id=None, scope=None):
        institutional = actor.role is Role.ORG_ADMIN
        if (institutional and not actor.covers((None, None, None))
                or not institutional and (actor.role not in _DUTIES
                                          or operation == "API-AU-04")):
            self.deny(db, actor, "forbidden")
            return False
        options = self._options(db, proof, actor, operation)
        if event_id is None:
            return self._permitted(authorize_list(resource_type="R24", **options))
        return self._permit_event(db, actor, event_id, scope, options)

    def _permit_event(self, db, actor, event_id, scope, options):
        program_id, cohort_id, group_id = scope
        if actor.role is not Role.ORG_ADMIN and (
                program_id is None or cohort_id is None or not actor.covers(scope)):
            self.deny(db, actor, "not_found")
            return False
        result = authorize(
            resource=Resource(
                tenant_id=actor.tenant_id, resource_type="R24",
                resource_id=event_id, program_id=program_id,
                cohort_id=cohort_id, group_id=group_id, owner_id=None,
                state="ready", privacy_level="L2",
            ),
            action=Action.READ, eligible_reviewers=None, **options,
        )
        return self._permitted(result)

    def permit_page(self, db, proof, actor, rows):
        options = self._options(db, proof, actor, "API-AU-01")
        return all(self._permit_event(db, actor, row[0], row[6:9], options) for row in rows)

    def _permitted(self, result):
        if result.reason_code in (ReasonCode.AUDIT_UNAVAILABLE, ReasonCode.EVIDENCE_UNAVAILABLE):
            raise AuditDecisionUnavailable
        return result.decision is Decision.PERMIT

    def deny(self, db, actor, code):
        reason = {
            "unauthenticated": ReasonCode.UNAUTHENTICATED,
            "forbidden": ReasonCode.SCOPE_DENIED,
            "not_found": ReasonCode.SCOPE_DENIED,
        }.get(code, ReasonCode.INVALID_REQUEST)
        self._record(db, AuditEvent(
            event_id=str(uuid4()), occurred_at=self._now(db),
            event_type="access.decision", tenant_id=actor.tenant_id,
            actor_id=actor.user_id, actor_role=actor.role.value,
            resource_type="R24", resource_id=None, action=Action.READ.value,
            outcome=AuditOutcome.DENIED, reason_code=reason.value,
            policy_version=POLICY_VERSION, reference=None, before_reference=None,
            after_reference=None, coi_result=None,
        ))
