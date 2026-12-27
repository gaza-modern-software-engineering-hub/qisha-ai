"""Durable C-06 publication in the private PostgreSQL command transaction."""

from dataclasses import replace
from uuid import UUID, uuid4

from qisha.modules.m02.ports import postgres_current_session, run_audited_command
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event

from .coordination_postgres import _digest, require_review_release
from .identity import independent_reviewer_binding, review_party_accounts
from .review import (
    ReviewAuthority, ReviewContext, ReviewDenied, ReviewError, Reviewer, ReviewerAssignment,
    ReviewScope, ReviewVersion, validate_review,
)


class ReviewPublicationPostgres:
    """Record an immutable review and its current-decision publication atomically.

    The transaction factory binds the request to a private owner transaction
    of its own, which commits on a clean exit so that a refusal stays audited.
    The requester resolver supplies the account from trusted generation
    provenance. The authority port supplies canonical M02 and M11 proof for
    this session, scope and evidence. No operation is mounted by this store.
    """

    def __init__(self, connect, *, resolve_requester, authorize, validate_content, prove_release):
        if not all(callable(port) for port in (
            connect, resolve_requester, authorize, validate_content, prove_release,
        )):
            raise ValueError("C-06 requires transaction, generation, authority, content and disclosure bindings")
        self._connect = connect
        self._resolve_requester = resolve_requester
        self._authorize = authorize
        self._validate_content = validate_content
        self._prove_release = prove_release

    def publish(self, credentials, recommendation_id, body, *, if_match):
        if not isinstance(credentials, dict):
            raise ReviewDenied("review_forbidden")
        # Malformed input is refused in the transaction, so that its denial is audited.
        return run_audited_command(
            self._connect, credentials,
            lambda sql, attempt: self._publish(
                sql, attempt, credentials, self._request(recommendation_id, body), body, if_match),
            refused=ReviewError, resource_type="R17", action="A", unavailable="review_authority_unavailable",
        )

    @staticmethod
    def _request(recommendation_id, body):
        if not isinstance(body, dict) or not {"decision", "reason", "draft_sha256"} <= body.keys() or (
            body.keys() - {"decision", "reason", "draft_sha256", "modified_text"}
        ):
            raise ReviewDenied("invalid_request")
        try:
            return UUID(recommendation_id).hex
        except (AttributeError, TypeError, ValueError):
            raise ReviewError(404, "not_found") from None

    def _publish(self, sql, attempt, credentials, rec_id, body, if_match):
        proof, csrf = credentials.get("session_proof"), credentials.get("csrf_proof")
        if not isinstance(proof, str) or not isinstance(csrf, str):
            raise ReviewDenied("review_forbidden")
        actor = postgres_current_session(sql, proof)
        if actor is None or (actor.tenant_id, actor.user_id, actor.role.value) != (
            credentials.get("tenant_id"), credentials.get("user_id"), credentials.get("role"),
        ) or sql.execute("SELECT app.int001_csrf_valid(%s, %s)", (proof, csrf)).fetchone() != (True,):
            raise ReviewDenied("review_forbidden")
        if not actor.fresh_step_up:
            raise ReviewDenied("step_up_required")
        if sql.execute("SHOW transaction_isolation").fetchone() != ("read committed",):
            raise ReviewDenied("review_authority_unavailable")

        row = sql.execute("""
            SELECT r.program_id::text, r.cohort_id::text, r.run_id::text, rule.drafter_id::text
            FROM decision.recommendation r
            JOIN decision.recommendation_rule_version rule
              ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
            WHERE (r.tenant_id, r.id) = (%s, %s) AND r.state IN ('draft', 'pending_review')
            FOR UPDATE OF r
            """, (actor.tenant_id, rec_id)).fetchone()
        if row is None:
            raise ReviewError(404, "not_found")
        program, cohort, run_id, drafter_id = row
        run = sql.execute("""
            SELECT group_id::text FROM measure.calculation_run
            WHERE (tenant_id, id, program_id, cohort_id) = (%s, %s, %s, %s) FOR UPDATE
            """, (actor.tenant_id, run_id, program, cohort)).fetchone()
        if run is None or not actor.covers((program, cohort, run[0])):
            raise ReviewError(404, "not_found")
        review = sql.execute("""
            SELECT c.cycle, c.effective_version, c.draft_sha256, c.evidence_link_id::text,
                   command.assignment_sequence
            FROM decision.review_cycle c
            JOIN LATERAL (
                SELECT a.status, a.reviewer_id, a.assignment_sequence
                FROM decision.review_coordination_command a
                WHERE (a.tenant_id, a.recommendation_id, a.cycle) = (c.tenant_id, c.recommendation_id, c.cycle)
                ORDER BY a.revision DESC LIMIT 1
            ) command ON command.status = 'pending_review' AND command.reviewer_id = %s
            WHERE (c.tenant_id, c.recommendation_id) = (%s, %s) AND c.cycle = (
                SELECT max(head.cycle) FROM decision.review_cycle head
                WHERE (head.tenant_id, head.recommendation_id) = (c.tenant_id, c.recommendation_id)
            )
            """, (actor.user_id, actor.tenant_id, rec_id)).fetchone()
        if review is None:
            raise ReviewError(404, "not_found")
        attempt.resource_id = rec_id
        # Only the assigned reviewer may learn that the result is stale.
        if sql.execute("""
            SELECT 1 FROM measure.result_status_event WHERE (tenant_id, run_id) = (%s, %s)
            """, (actor.tenant_id, run_id)).fetchone() is not None:
            raise ReviewDenied("state_conflict")
        cycle, effective_version, draft_hash, evidence_link, assignment_sequence = review
        if sql.execute("""
            SELECT 1 FROM decision.review
            WHERE (tenant_id, recommendation_id, review_cycle) = (%s, %s, %s)
            """, (actor.tenant_id, rec_id, cycle)).fetchone() is not None:
            raise ReviewDenied("state_conflict")
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        scope = ReviewScope(actor.tenant_id, program, cohort, rec_id)
        try:
            requester_id = str(UUID(self._resolve_requester(sql, scope)))
        except (AttributeError, TypeError, ValueError):
            raise ReviewDenied("review_authority_unavailable") from None
        party_ids = review_party_accounts(sql, scope, drafter_id=drafter_id, requester_id=requester_id)
        binding, parties = independent_reviewer_binding(
            sql, tenant_id=actor.tenant_id, reviewer_id=actor.user_id,
            party_ids=party_ids,
        )
        reviewer = Reviewer(binding.person_id, actor.user_id, actor.role.value)
        version = ReviewVersion(effective_version, cycle, draft_hash, _digest([draft_hash, evidence_link, run_id]))
        context = ReviewContext(
            scope, "pending_review", version, ReviewerAssignment(scope, cycle, reviewer),
            parties[0].person_id, parties[1].person_id,
            frozenset(party.person_id for party in parties[2:]), frozenset({reviewer}),
        )

        def authorize(session_proof, exact_scope, exact_version, as_of):
            authority = self._authorize(
                sql, session_proof, exact_scope, exact_version, reviewer, as_of,
                group_id=run[0], party_ids=frozenset(party_ids),
            )
            if not isinstance(authority, ReviewAuthority) or (
                authority.session_id, authority.auth_epoch
            ) != (actor.session_id, actor.auth_epoch):
                return None
            return authority

        def validate():
            observed_at, = sql.execute("SELECT clock_timestamp()").fetchone()
            return validate_review(
                context, session_proof=proof, presented_version=replace(version, draft_sha256=body["draft_sha256"]),
                if_match=if_match, decision=body["decision"], reason=body["reason"],
                modified_text=body.get("modified_text"), now=observed_at,
                authorize=authorize, validate_content=self._validate_content,
            )

        validate()
        review_id = str(uuid4())
        response = {
            "id": review_id, "decision": body["decision"], "reason_ref": review_id,
            "recommendation_id": str(UUID(hex=rec_id)), "draft_sha256": draft_hash,
            "coi_result": "clear", "reviewer_role": actor.role.value,
            "decided_at": now.isoformat().replace("+00:00", "Z"),
        }
        release_scope = {
            "id": rec_id, "tenant_id": actor.tenant_id, "program_id": program, "cohort_id": cohort,
            "group_id": run[0], "review_cycle": cycle, "effective_version": effective_version,
            "draft_sha256": draft_hash, "evidence_sha256": version.evidence_sha256,
        }
        self._release(sql, credentials, release_scope, response)
        self._persist(sql, actor, version, run_id, evidence_link, assignment_sequence, binding,
                      response, body, now, rec_id)
        validate()
        self._release(sql, credentials, release_scope, response)
        return response

    def _release(self, sql, credentials, scope, response):
        try:
            proof = self._prove_release(sql, credentials, dict(scope), dict(response))
        except Exception:
            raise ReviewError(404, "not_found") from None
        require_review_release(proof, credentials, "API-C-06", scope, response)

    @staticmethod
    def _persist(sql, actor, version, run_id, evidence_link, assignment_sequence, binding,
                 response, body, now, rec_id):
        review_id = response["id"]
        sql.execute("""
            INSERT INTO decision.review (tenant_id, id, recommendation_id, review_cycle,
                                         assignment_sequence, reviewer_id, decision, decided_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (actor.tenant_id, review_id, rec_id, version.cycle, assignment_sequence,
                  actor.user_id, body["decision"], now))
        text = body.get("modified_text") or {}
        sql.execute("""
            INSERT INTO decision.review_reason
                (tenant_id, review_id, reason_code, reason_note, modified_text_en, modified_text_ar)
            VALUES (%s, %s, %s, %s, %s, %s)
            """, (actor.tenant_id, review_id, body["reason"]["code"], body["reason"].get("note"),
                  text.get("en"), text.get("ar")))
        audit_id = str(uuid4())
        if append_postgres_event(sql, AuditEvent(
            event_id=audit_id, occurred_at=now, event_type="review.decided",
            tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value,
            resource_type="R17", resource_id=rec_id, action="A", outcome=AuditOutcome.SUCCEEDED,
            reason_code=None, policy_version="qisha-access-matrix-1.0.0",
            reference=review_id, before_reference=None, after_reference=None, coi_result="clear",
            versions=(version.draft_sha256, str(version.version), str(version.cycle)),
            justification_ref=review_id,
        )) is not True:
            raise ReviewError(503, "audit_unavailable")
        sql.execute("""
            INSERT INTO decision.review_publication (
                tenant_id, review_id, recommendation_id, review_cycle, reviewer_id, person_id,
                binding_id, draft_sha256, effective_version, evidence_link_id, evidence_sha256,
                run_id, audit_event_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (actor.tenant_id, review_id, rec_id, version.cycle, actor.user_id, binding.person_id,
                  binding.binding_id, version.draft_sha256, version.version, evidence_link,
                  version.evidence_sha256, run_id, audit_id))
