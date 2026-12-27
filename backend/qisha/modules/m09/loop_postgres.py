"""Private C-10 command: close a decided loop, or reopen it in a new review cycle."""

from re import fullmatch
from uuid import UUID, uuid4

from qisha.modules.m02.ports import run_audited_command
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event

from .identity import independent_reviewer_binding, review_party_accounts
from .review import ReviewError, ReviewScope
from .session import require_actor


class DecisionLoopPostgres:
    """Loop store for a trusted, tenant-bound owner connector.

    authorize is the canonical M02 R17 approval authority, including step-up.
    resolve_requester reads trusted generation provenance. validate_reason checks
    the code against an approved catalogue. The mounted C-10 command is that of
    migration 057, which holds the catalogue, so this one stays unmounted.
    """

    def __init__(self, connect, *, authorize, resolve_requester, validate_reason):
        if not all(callable(port) for port in (connect, authorize, resolve_requester, validate_reason)):
            raise ValueError("C-10 requires transaction, authority, generation and reason bindings")
        self._connect = connect
        self._authorize = authorize
        self._resolve_requester = resolve_requester
        self._validate_reason = validate_reason

    def record(self, credentials, recommendation_id, body, *, if_match):
        if not isinstance(credentials, dict):
            raise ReviewError(403, "review_forbidden")

        def command(sql, attempt):
            # Malformed input is refused here, so that its denial is audited like any other.
            rec_id, event, reason = self._request(recommendation_id, body, if_match)
            return self._record(sql, attempt, credentials, rec_id, event, reason, if_match)

        return run_audited_command(
            self._connect, credentials, command, refused=ReviewError, resource_type="R17", action="A",
            unavailable="review_authority_unavailable",
        )

    @staticmethod
    def _request(recommendation_id, body, if_match):
        try:
            rec_id = UUID(recommendation_id).hex
        except (AttributeError, TypeError, ValueError):
            raise ReviewError(404, "not_found") from None
        if not isinstance(if_match, str) or not if_match:
            raise ReviewError(428, "if_match_required")
        if fullmatch(r'"[1-9][0-9]{0,18}:[1-9][0-9]{0,8}:(?:0|[1-9][0-9]{0,18})"', if_match) is None:
            raise ReviewError(412, "version_conflict")
        reason = body.get("reason") if isinstance(body, dict) else None
        if (not isinstance(body, dict) or body.keys() != {"event", "reason"}
                or body["event"] not in ("close", "reopen")
                or not isinstance(reason, dict) or "code" not in reason or reason.keys() - {"code", "note"}
                or not isinstance(reason["code"], str) or not reason["code"].strip()
                or ("note" in reason and (not isinstance(reason["note"], str) or len(reason["note"]) > 1000))):
            raise ReviewError(422, "invalid_request")
        return rec_id, body["event"], reason

    def _record(self, sql, attempt, credentials, rec_id, event, reason, if_match):
        actor = require_actor(sql, credentials, forbidden="review_forbidden",
                              unavailable="review_authority_unavailable")
        if not actor.fresh_step_up:
            raise ReviewError(403, "step_up_required")
        tenant = actor.tenant_id
        row = sql.execute("""
            SELECT r.program_id::text, r.cohort_id::text, r.run_id::text, rule.drafter_id::text
            FROM decision.recommendation r
            JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
            WHERE (r.tenant_id, r.id) = (%s, %s)
            FOR UPDATE OF r
            """, (tenant, rec_id)).fetchone()
        if row is None:
            raise ReviewError(404, "not_found")
        program, cohort, run_id, drafter = row
        group = sql.execute("""
            SELECT group_id::text FROM measure.calculation_run
            WHERE (tenant_id, id, program_id, cohort_id) = (%s, %s, %s, %s) FOR UPDATE
            """, (tenant, run_id, program, cohort)).fetchone()
        if group is None or not actor.covers((program, cohort, group[0])):
            raise ReviewError(404, "not_found")
        scope = ReviewScope(tenant, program, cohort, rec_id)
        parties = review_party_accounts(sql, scope, drafter_id=drafter,
                                        requester_id=self._resolve_requester(sql, scope))
        if self._authorize(
            sql, credentials["session_proof"], tenant_id=tenant, recommendation_id=rec_id, program_id=program,
            cohort_id=cohort, group_id=group[0], reviewer_user_id=actor.user_id,
            reviewer_role=actor.role.value, party_ids=frozenset(party for party in parties if party),
        ) is None:
            raise ReviewError(403, "review_forbidden")
        attempt.resource_id = rec_id
        binding, _ = independent_reviewer_binding(sql, tenant_id=tenant, reviewer_id=actor.user_id, party_ids=parties)
        cycle = sql.execute("""
            SELECT c.cycle, c.effective_version, c.draft_sha256, c.evidence_link_id, review.id::text
            FROM decision.review_cycle c
            LEFT JOIN decision.review review
              ON (review.tenant_id, review.recommendation_id, review.review_cycle)
               = (c.tenant_id, c.recommendation_id, c.cycle)
            WHERE (c.tenant_id, c.recommendation_id) = (%s, %s) ORDER BY c.cycle DESC LIMIT 1
            """, (tenant, rec_id)).fetchone()
        if cycle is None:
            raise ReviewError(409, "state_conflict")
        number, version, draft, link, review_id = cycle
        sequence, last = sql.execute("""
            SELECT command.sequence, event.event FROM decision.decision_loop_command command
            JOIN decision.decision_loop_event event
              ON (event.tenant_id, event.id) = (command.tenant_id, command.loop_event_id)
            WHERE (command.tenant_id, command.recommendation_id) = (%s, %s)
            ORDER BY command.sequence DESC LIMIT 1
            """, (tenant, rec_id)).fetchone() or (0, None)
        if if_match != f'"{version}:{number}:{sequence}"':
            raise ReviewError(412, "version_conflict")
        if review_id is None or (event == "reopen") != (last == "close"):
            raise ReviewError(409, "state_conflict")
        # A stale result needs a new draft from its corrected run, not another cycle of this one.
        if event == "reopen" and sql.execute("""
            SELECT 1 FROM measure.result_status_event WHERE (tenant_id, run_id) = (%s, %s)
            """, (tenant, run_id)).fetchone() is not None:
            raise ReviewError(409, "state_conflict")
        if self._validate_reason(event, dict(reason)) is not True:
            raise ReviewError(422, "invalid_request")
        response = self._persist(sql, actor, binding, rec_id, event, reason, number, version, sequence + 1, review_id)
        if event == "reopen":
            number += 1
            sql.execute("""
                INSERT INTO decision.review_cycle_opening
                    (tenant_id, recommendation_id, cycle, loop_event_id, previous_review_id)
                VALUES (%s, %s, %s, %s, %s)
                """, (tenant, rec_id, number, response["id"], review_id))
            sql.execute("""
                INSERT INTO decision.review_cycle
                    (tenant_id, recommendation_id, cycle, draft_sha256, evidence_link_id, effective_version)
                VALUES (%s, %s, %s, %s, %s, %s)
                """, (tenant, rec_id, number, draft, link, version))
        return response, f'"{version}:{number}:{sequence + 1}"'

    @staticmethod
    def _persist(sql, actor, binding, rec_id, event, reason, cycle, version, sequence, review_id):
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        event_id, audit_id = str(uuid4()), str(uuid4())
        if append_postgres_event(sql, AuditEvent(
            event_id=audit_id, occurred_at=now, event_type="loop.closed" if event == "close" else "loop.reopened",
            tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value, resource_type="R17",
            resource_id=rec_id, action="A", outcome=AuditOutcome.SUCCEEDED, reason_code=reason["code"],
            policy_version="qisha-access-matrix-1.0.0", reference=event_id, before_reference=None,
            after_reference=None, coi_result="clear", versions=(str(version), str(cycle)),
        )) is not True:
            raise ReviewError(503, "audit_unavailable")
        sql.execute("""
            INSERT INTO decision.decision_loop_command (
                tenant_id, loop_event_id, recommendation_id, sequence, review_id, actor_role, person_id,
                binding_id, reason_note, audit_event_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (actor.tenant_id, event_id, rec_id, sequence, review_id, actor.role.value, binding.person_id,
                  binding.binding_id, reason.get("note"), audit_id))
        sql.execute("""
            INSERT INTO decision.decision_loop_event (
                tenant_id, id, recommendation_id, review_cycle, effective_version, event, reason_code,
                recorded_by, recorded_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (actor.tenant_id, event_id, rec_id, cycle, version, event, reason["code"], actor.user_id, now))
        return {"id": event_id, "event": event, "decided_by_role": actor.role.value,
                "at": now.isoformat().replace("+00:00", "Z")}
