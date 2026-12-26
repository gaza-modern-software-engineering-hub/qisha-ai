"""Bind the local skill definition endpoints to M01 and the R07 policy."""

from contextlib import contextmanager

from . import policy
from .http_request import normalized_headers, session_id, unsafe_request_problem


# Scoped staff permits use the shared D-02–D-06 Definition schema. The
# trainee's approved name and description projection belongs to D-01.
_STAFF_ACCESS = {
    policy.Role.TRAINER: ("trainer", "P-TEACH-MIN"),
    policy.Role.EXPERT_APPROVER: ("reviewer", "P-REVIEW"),
    policy.Role.TRAINING_MANAGER: ("manager", "P-TM-SUMMARY"),
    policy.Role.ME_OFFICER: ("me", "P-QUALITY"),
}
_FEATURES = policy.FeatureFlags(False, False, False)


class SkillDefinitionAccess:
    normalize_headers = staticmethod(normalized_headers)
    policy_version = policy.POLICY_VERSION
    _group_review_authority = None

    def __init__(self, sessions, assignments, record_event):
        self._sessions = sessions
        self._assignments = assignments
        self._record = record_event

    def _principal(self, identifier):
        identity = self._sessions.current(identifier, allow_scoped=True)
        if identity is None:
            return None
        return policy.Principal(
            identity.tenant_id, identity.user_id, identity.role, identifier, identity.auth_epoch,
        )

    @contextmanager
    def session(self, headers, *, write):
        identifier = session_id(headers.get("cookie", ""))
        with self._sessions.credential_change():
            actor = self._principal(identifier)
            failure = None
            if actor is None:
                failure = "unauthenticated"
            elif write:
                failure = unsafe_request_problem(
                    self._sessions, identifier, headers, allow_scoped=True,
                )
            yield (actor if failure in (None, "csrf_rejected") else None), failure

    def current(self, actor):
        return actor is not None and self._principal(actor.session_id) == actor

    def default_scope(self, actor, now):
        """Resolve an omitted scope only from one exact current Trainer assignment."""
        if actor.active_role is not policy.Role.TRAINER:
            return None
        facts = policy._assignment_facts(self._assignments, actor, "trainer", now)
        if facts is None:
            return None
        scopes = [scope for scope in facts if self._sessions.role_covers(actor, scope)]
        return scopes[0] if len(scopes) == 1 else None

    @staticmethod
    def resource_type(kind):
        return "R08" if kind in ("instruments", "attempt-policies", "assessment-occurrences") else "R07"

    @staticmethod
    def _resource(actor, scope, definition_id, state, drafter, kind):
        program, cohort, group = scope
        return policy.Resource(
            actor.tenant_id, SkillDefinitionAccess.resource_type(kind), definition_id, program, cohort, None, state, "L2",
            group_id=group, created_by=drafter,
        )

    def fault(self, actor, *, scope, definition_id, state, drafter, action, now,
              after_approval=False, kind="skills", review_operation="detail"):
        if not self.current(actor):
            return "unauthenticated"
        if not isinstance(scope, tuple) or len(scope) != 3 or not scope[0]:
            return "not_found" if action == policy.Action.READ else "forbidden"
        action = policy.Action(action)
        if action in (policy.Action.CREATE, policy.Action.UPDATE):
            author = (policy.Role.ME_OFFICER if kind in ("attempt-policies", "assessment-occurrences")
                      else policy.Role.TRAINER)
            if actor.active_role is not author:
                return "forbidden"
        if action is policy.Action.APPROVE and not drafter:
            return "forbidden"
        # Trainee name-only reads require their own program and projection binding.
        staff_access = _STAFF_ACCESS.get(actor.active_role)
        if staff_access is None:
            return "not_found" if action is policy.Action.READ else "forbidden"
        duty, definition_projection = staff_access
        resource = self._resource(actor, scope, definition_id, state, drafter, kind)
        group_review = (
            resource.resource_type == "R07"
            and actor.active_role is policy.Role.EXPERT_APPROVER
            and resource.group_id is not None
            and action in (policy.Action.READ, policy.Action.APPROVE)
        )
        attempt_review = kind == "attempt-policies" and action is policy.Action.APPROVE
        institutional_review = attempt_review or (group_review and self._group_review_authority is not None)
        authority_current = None
        purpose = kind if resource.resource_type == "R08" else "skill_definition"
        if institutional_review:
            if (self._group_review_authority is None
                    or (action is policy.Action.READ and review_operation != "detail")
                    or (action is policy.Action.APPROVE and review_operation not in ("approve", "reject", "retire"))):
                return "not_found"

            def authority_current(principal, target, _as_of):
                return self._group_review_authority(principal, target, kind, review_operation, after_approval)

            purpose = ("attempt_policy_review" if attempt_review else
                       "skill_definition_group_retire" if review_operation == "retire"
                       else "skill_definition_group_review")
        result = policy.authorize(
            principal=actor,
            resource=resource,
            action=action,
            purpose=purpose,
            as_of=now,
            features=_FEATURES,
            assignments=(self._assignments if not institutional_review
                         and self._sessions.role_covers(actor, scope) else None),
            assignment_duty=duty,
            grant=None,
            resolve_audit_reference=None,
            authority_current=authority_current,
            fresh_step_up=(
                action is policy.Action.APPROVE
                and self._sessions.has_fresh_step_up(actor.session_id)
            ),
            artifact_parties=frozenset({drafter}) if drafter is not None else frozenset(),
            eligible_reviewers=frozenset({actor.user_id}),
            record_event=self._record,
        )
        if result.policy_version != self.policy_version:
            return "unavailable"
        if result.reason_code in (
            policy.ReasonCode.AUDIT_UNAVAILABLE,
            policy.ReasonCode.EVIDENCE_UNAVAILABLE,
        ):
            return "unavailable"
        if result.decision is policy.Decision.PERMIT:
            obligations = result.obligations
            if (
                not isinstance(obligations, policy.Obligations)
                or obligations.projection_profile != definition_projection
                or obligations.audit_required is not True
                or obligations.synthetic_label_required is not True
                or obligations.scope_predicate.tenant_id != actor.tenant_id
                or obligations.scope_predicate.user_id != actor.user_id
            ):
                return "forbidden"
            return None
        if result.decision is policy.Decision.REAUTH_REQUIRED:
            return "reauth_required"
        if result.reason_code is policy.ReasonCode.COI:
            return "separation_of_duties"
        if result.reason_code is policy.ReasonCode.STATE_DENIED:
            if action is policy.Action.UPDATE:
                if actor.user_id != drafter:
                    return "forbidden"
                return "definition_immutable" if state in ("approved", "retired") else "state_conflict"
            return "state_conflict"
        if result.decision is policy.Decision.NOT_FOUND or (
            action in (policy.Action.CREATE, policy.Action.APPROVE, policy.Action.UPDATE)
            and result.reason_code is policy.ReasonCode.SCOPE_DENIED
        ):
            return "not_found"
        return "forbidden"

    def publication_failure(self, actor, *, scope, definition_id, state, drafter, action, now,
                            after_approval=False, kind="skills", review_operation="detail"):
        """Revalidate session, role scope, assignment, drafter, and step-up before publishing."""
        return self.fault(
            actor, scope=scope, definition_id=definition_id, state=state,
            drafter=drafter, action=action, now=now, after_approval=after_approval, kind=kind, review_operation=review_operation,
        )


class CanonicalSkillDefinitionAccess(SkillDefinitionAccess):
    def __init__(self, *, open_request, staff_reader, session_policy, record_event, unavailable):
        from .postgres_authority import PostgresRequestAuthority

        self._open_request = open_request
        self._session_policy = session_policy
        self._authority = PostgresRequestAuthority(
            None, staff_reader, session_policy, unavailable,
        )
        super().__init__(self._authority, self._authority, record_event)

    def _group_review_authority(self, actor, resource, kind, operation, after_approval):
        from psycopg.rows import tuple_row

        with self._authority.sql(actor.session_id) as sql:
            if sql is None:
                return False
            with sql.cursor(row_factory=tuple_row) as cursor:
                row = cursor.execute(
                    "SELECT app.m04_definition_review_current(%s, %s, %s, %s, %s, %s, %s, %s)",
                    (actor.session_id, resource.program_id, resource.cohort_id,
                     resource.group_id, resource.resource_id, kind, operation, after_approval),
                ).fetchone()
        return row == (True,)

    @contextmanager
    def session(self, headers, *, write):
        from .postgres_authority import request_context

        try:
            _, proof, csrf, _ = request_context(headers, self._session_policy)
        except OSError:
            raise self._authority.unavailable from None
        if not proof:
            yield None, "unauthenticated"
            return
        with self._open_request(proof, csrf) as sql:
            if sql is None:
                yield None, "unauthenticated"
                return
            # Keep authorization on the transaction that commits the definition and audit.
            with self._authority.bind(sql, proof), super().session(headers, write=write) as result:
                yield result
