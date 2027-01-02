"""Private C-05/C-07 commands bound to one guarded PostgreSQL transaction."""

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

from qisha.modules.m02.ports import run_audited_command
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event

from .review import (
    ReviewContext, ReviewError, ReviewerAssignment, ReviewScope, ReviewVersion, validate_coordination,
)


_ASSIGN = "API-C-05"
_ESCALATE = "API-C-07"
_ETAG = re.compile(r'"[1-9][0-9]{0,18}:[1-9][0-9]{0,8}:(?:0|[1-9][0-9]{0,18})"')
_DIGEST = re.compile(r"[0-9a-f]{64}")
_PROTECTIONS = frozenset({
    "floor_five", "complementary_suppression", "denominator_inference", "status_inference",
})


@dataclass(frozen=True)
class CoordinationDisclosureProof:
    release_sha256: str
    history_sha256: str
    protections: frozenset[str]
    current: bool
    withheld: bool


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def coordination_release_digest(credentials, operation, scope, response, history_sha256):
    audience = {name: credentials[name] for name in ("tenant_id", "user_id", "role")}
    return _digest({
        "audience": audience, "operation": operation, "scope": scope,
        "response": response, "history_sha256": history_sha256,
    })


def require_review_release(proof, credentials, operation, scope, response):
    if not isinstance(proof, CoordinationDisclosureProof) or (
        not isinstance(proof.history_sha256, str) or _DIGEST.fullmatch(proof.history_sha256) is None
        or proof.release_sha256 != coordination_release_digest(
            credentials, operation, scope, response, proof.history_sha256,
        )
        or not isinstance(proof.protections, frozenset) or not _PROTECTIONS <= proof.protections
        or proof.current is not True or proof.withheld is not False
    ):
        raise ReviewError(404, "not_found")


def _tag(version, cycle, revision):
    return f'"{version}:{cycle}:{revision}"'


class CoordinationPostgres:
    """Owner-scoped connector usable only with trusted transactional binders.

    The connector must bind the request tenant to the command's own private
    transaction and commit on a clean exit, so that a refusal stays audited.
    Authorization and roster resolution must use authoritative current data
    in that transaction. The context resolver returns the actor's person ID
    and the exact ReviewContext. The disclosure provider certifies the
    audience, response, scope, and release history in the same transaction.
    """

    def __init__(self, connect, *, authorize, resolve_context, prove_release,
                 record_event=append_postgres_event, clock):
        if not all(callable(binding) for binding in (
            connect, authorize, resolve_context, prove_release, record_event, clock,
        )):
            raise ValueError("Coordination requires transaction, authority, roster, disclosure and audit bindings")
        self._connect = connect
        self._authorize = authorize
        self._resolve_context = resolve_context
        self._prove_release = prove_release
        self._record_event = record_event
        self._clock = clock

    def assign(self, credentials, recommendation_id, *, if_match, idempotency_key, reviewer_user_id):
        return self._execute(credentials, recommendation_id, _ASSIGN, if_match, idempotency_key, reviewer_user_id)

    def escalate(self, credentials, recommendation_id, *, if_match, idempotency_key):
        return self._execute(credentials, recommendation_id, _ESCALATE, if_match, idempotency_key, None)

    def _execute(self, credentials, recommendation_id, operation, if_match, key, reviewer_id):
        if not isinstance(credentials, dict):
            raise ReviewError(403, "review_forbidden")

        def audited(command):
            return run_audited_command(
                self._connect, credentials, command, refused=ReviewError, resource_type="R16",
                action="U" if operation == _ASSIGN else "C", unavailable="coordination_unavailable",
                record_event=self._record_event,
            )

        def refuse_role(_db, _attempt):
            raise ReviewError(403, "review_forbidden")

        if credentials.get("role") != "TrainingManager":
            return audited(refuse_role)
        try:
            tenant, actor = (str(UUID(credentials[name])) for name in ("tenant_id", "user_id"))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ReviewError(403, "review_forbidden") from None

        def command(db, attempt):
            # Malformed input is refused here, so that its denial is audited like any other.
            rec_id, reviewer = self._request(operation, recommendation_id, if_match, key, reviewer_id)
            if db.execute("SHOW transaction_isolation").fetchone() != ("read committed",):
                raise ReviewError(503, "coordination_unavailable")
            db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 40))",
                (f"{tenant}:{actor}:{operation}:{key}",),
            )
            return self._coordinate(db, attempt, credentials, tenant, actor, rec_id, operation,
                                    if_match, key, reviewer)

        return audited(command)

    @staticmethod
    def _request(operation, recommendation_id, if_match, key, reviewer_id):
        try:
            reviewer = str(UUID(reviewer_id)) if operation == _ASSIGN else None
        except (AttributeError, TypeError, ValueError):
            raise ReviewError(422, "invalid_request") from None
        try:
            rec_id = UUID(recommendation_id).hex
        except (AttributeError, TypeError, ValueError):
            raise ReviewError(404, "not_found") from None
        if not isinstance(if_match, str) or not if_match:
            raise ReviewError(428, "if_match_required")
        if _ETAG.fullmatch(if_match) is None:
            raise ReviewError(412, "version_conflict")
        if not isinstance(key, str) or not key:
            raise ReviewError(428, "idempotency_key_required")
        if len(key) > 255 or not key.isascii() or not key.isprintable() or any(ch.isspace() for ch in key):
            raise ReviewError(422, "invalid_request")
        return rec_id, reviewer

    def _coordinate(self, db, attempt, credentials, tenant, actor, rec_id, operation, if_match, key, reviewer_id):
        row = db.execute("""
            SELECT program_id::text, cohort_id::text, state, version, draft_sha256, run_id::text
            FROM decision.recommendation
            WHERE (tenant_id, id) = (%s, %s) AND state IN ('draft', 'pending_review')
            FOR UPDATE
            """, (tenant, rec_id)).fetchone()
        if row is None:
            raise ReviewError(404, "not_found")
        program, cohort, base_state, base_version, draft_sha256, run_id = row
        number, = db.execute("""
            SELECT coalesce(max(cycle), 1) FROM decision.review_cycle WHERE (tenant_id, recommendation_id) = (%s, %s)
            """, (tenant, rec_id)).fetchone()
        head = db.execute("""
            SELECT revision, status, reviewer_id::text
            FROM decision.review_coordination_command
            WHERE (tenant_id, recommendation_id, cycle) = (%s, %s, %s)
            ORDER BY revision DESC LIMIT 1
            """, (tenant, rec_id, number)).fetchone()
        revision, state, current_reviewer = head or (0, base_state, None)
        scope = {"id": rec_id, "tenant_id": tenant, "program_id": program, "cohort_id": cohort, "state": state}
        self._require_authority(db, credentials, scope, operation)
        attempt.resource_id = rec_id
        if db.execute("""
            SELECT 1 FROM measure.calculation_run WHERE (tenant_id, id) = (%s, %s) FOR UPDATE
            """, (tenant, run_id)).fetchone() is None or db.execute("""
            SELECT 1 FROM measure.result_status_event WHERE (tenant_id, run_id) = (%s, %s)
            """, (tenant, run_id)).fetchone() is not None:
            raise ReviewError(404, "not_found")
        link_row = db.execute("""
            SELECT id::text FROM decision.recommendation_evidence WHERE (tenant_id, recommendation_id) = (%s, %s)
            """, (tenant, rec_id)).fetchone()
        link_id = link_row[0] if link_row else None
        version = ReviewVersion(base_version + bool(link_id), number, draft_sha256, _digest([draft_sha256, link_id]))
        release_scope = {
            **scope, "draft_sha256": version.draft_sha256, "evidence_sha256": version.evidence_sha256,
            "effective_version": version.version, "review_cycle": version.cycle,
        }
        cycle = db.execute("""
            SELECT draft_sha256, evidence_link_id::text, effective_version
            FROM decision.review_cycle WHERE (tenant_id, recommendation_id, cycle) = (%s, %s, %s)
            """, (tenant, rec_id, number)).fetchone()
        if cycle is not None and cycle != (draft_sha256, link_id, version.version):
            self._reject(db, credentials, operation, release_scope, 412, "version_conflict")
        if db.execute("""
            SELECT 1 FROM decision.review WHERE (tenant_id, recommendation_id, review_cycle) = (%s, %s, %s)
            """, (tenant, rec_id, number)).fetchone() is not None:
            raise ReviewError(404, "not_found")
        receipt = db.execute("""
            SELECT recommendation_id, request_version, reviewer_id::text, revision, status, escalation_id
            FROM decision.review_coordination_command
            WHERE (tenant_id, actor_id, operation, idempotency_key) = (%s, %s, %s, %s)
            """, (tenant, actor, operation, key)).fetchone()
        # No stale or unauthorized replay can publish a prior response.
        if receipt is not None:
            if receipt[:3] != (rec_id, if_match, reviewer_id):
                self._reject(db, credentials, operation, release_scope, 409, "idempotency_conflict")
            if receipt[3] != revision:
                self._reject(db, credentials, operation, release_scope, 412, "version_conflict")
        elif if_match != _tag(version.version, version.cycle, revision):
            self._reject(db, credentials, operation, release_scope, 412, "version_conflict")
        elif operation == _ESCALATE and state == "pending_reviewer":
            self._reject(db, credentials, operation, release_scope, 409, "state_conflict")
        try:
            reviewer = self._validate(db, credentials, scope, version, current_reviewer, operation, reviewer_id)
        except ReviewError as error:
            self._reject(db, credentials, operation, release_scope, error.status, error.code, error.reason)
        if receipt is not None:
            response = self._response(rec_id, version, revision, receipt[4], receipt[5])
            self._release(db, credentials, operation, release_scope, response)
            self._revalidate(db, credentials, scope, version, current_reviewer, operation, reviewer_id, reviewer)
            return response
        status = "pending_review" if operation == _ASSIGN else "pending_reviewer"
        escalation_id = uuid4() if operation == _ESCALATE else None
        response = self._response(rec_id, version, revision + 1, status, escalation_id)
        self._release(db, credentials, operation, release_scope, response)
        if cycle is None:
            db.execute("""
                INSERT INTO decision.review_cycle (tenant_id, recommendation_id, cycle,
                    draft_sha256, evidence_link_id, effective_version)
                VALUES (%s, %s, 1, %s, %s, %s)
                """, (tenant, rec_id, draft_sha256, link_id, version.version))
        sequence = self._persist(db, tenant, actor, rec_id, number, reviewer_id, escalation_id)
        audit_id = self._audit(db, tenant, actor, operation, rec_id, response, escalation_id)
        self._revalidate(db, credentials, scope, version, current_reviewer, operation, reviewer_id, reviewer)
        self._release(db, credentials, operation, release_scope, response)
        db.execute("""
            INSERT INTO decision.review_coordination_command (
                tenant_id, recommendation_id, cycle, revision, actor_id, operation,
                idempotency_key, request_version, reviewer_id, assignment_sequence,
                escalation_id, status, audit_event_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (tenant, rec_id, number, revision + 1, actor, operation, key, if_match, reviewer_id,
                  sequence, escalation_id, status, audit_id))
        return response

    def _require_authority(self, db, credentials, scope, operation):
        if self._authorize(db, credentials, scope, operation) is not True:
            raise ReviewError(404, "not_found")

    def _revalidate(self, db, credentials, scope, version, current_reviewer, operation, reviewer_id, reviewer):
        self._require_authority(db, credentials, scope, operation)
        try:
            current = self._validate(db, credentials, scope, version, current_reviewer, operation, reviewer_id)
        except ReviewError:
            raise ReviewError(404, "not_found") from None
        if current != reviewer:
            raise ReviewError(404, "not_found")

    def _validate(self, db, credentials, scope, version, current_reviewer, operation, reviewer_id):
        try:
            person_id, context = self._resolve_context(db, credentials, scope, version)
        except Exception:
            raise ReviewError(503, "review_authority_unavailable") from None
        expected_scope = ReviewScope(scope["tenant_id"], scope["program_id"], scope["cohort_id"], scope["id"])
        if not isinstance(context, ReviewContext) or (
            context.scope, context.state, context.version
        ) != (expected_scope, scope["state"], version):
            raise ReviewError(503, "review_authority_unavailable")
        if current_reviewer is None:
            valid_assignment = context.assignment is None
        else:
            assignment = context.assignment
            valid_assignment = (
                isinstance(assignment, ReviewerAssignment) and assignment.scope == expected_scope
                and assignment.cycle == version.cycle
                and getattr(assignment.reviewer, "user_id", None) == current_reviewer
            )
        if not valid_assignment:
            raise ReviewError(503, "review_authority_unavailable")
        return validate_coordination(context, actor_person_id=person_id, operation=operation,
                                     reviewer_user_id=reviewer_id)

    def _release(self, db, credentials, operation, scope, response):
        try:
            proof = self._prove_release(db, credentials, operation, dict(scope), dict(response))
        except Exception:
            raise ReviewError(404, "not_found") from None
        require_review_release(proof, credentials, operation, scope, response)

    def _reject(self, db, credentials, operation, scope, status, code, reason=None):
        self._release(db, credentials, operation, scope, {"error": code, "status": status})
        raise ReviewError(status, code, reason=reason)

    @staticmethod
    def _response(rec_id, version, revision, status, escalation_id):
        result = {
            "id": rec_id, "state": status, "version": _tag(version.version, version.cycle, revision),
        }
        if escalation_id is not None:
            result["escalation_id"] = str(escalation_id)
        return result

    @staticmethod
    def _persist(db, tenant, actor, rec_id, number, reviewer_id, escalation_id):
        if escalation_id is not None:
            db.execute("""
                INSERT INTO decision.escalation (tenant_id, id, recommendation_id, cycle, reason_code, raised_by)
                VALUES (%s, %s, %s, %s, 'no_eligible_reviewer', %s)
                """, (tenant, escalation_id, rec_id, number, actor))
            return None
        sequence, = db.execute("""
            SELECT coalesce(max(sequence), 0) + 1 FROM decision.review_assignment
            WHERE (tenant_id, recommendation_id, cycle) = (%s, %s, %s)
            """, (tenant, rec_id, number)).fetchone()
        db.execute("""
            INSERT INTO decision.review_assignment (
                tenant_id, recommendation_id, cycle, sequence, reviewer_id, assigned_by
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """, (tenant, rec_id, number, sequence, reviewer_id, actor))
        return sequence

    def _audit(self, db, tenant, actor, operation, rec_id, response, escalation_id):
        event_id = str(uuid4())
        try:
            result = self._record_event(db, AuditEvent(
                event_id=event_id, occurred_at=self._clock(),
                event_type="review.assigned" if operation == _ASSIGN else "escalation.raised",
                tenant_id=tenant, actor_id=actor, actor_role="TrainingManager",
                resource_type="R16", resource_id=rec_id, action="U" if operation == _ASSIGN else "C",
                outcome=AuditOutcome.SUCCEEDED, policy_version="qisha-access-matrix-1.0.0",
                reason_code=None if operation == _ASSIGN else "no_eligible_reviewer",
                reference=str(escalation_id) if escalation_id is not None else None,
                before_reference=None, after_reference=None,
                coi_result="clear" if operation == _ASSIGN else None,
                versions=(response["version"].strip('"'),),
            ))
        except Exception:
            raise ReviewError(503, "audit_unavailable") from None
        if result is not True:
            raise ReviewError(503, "audit_unavailable")
        return event_id
