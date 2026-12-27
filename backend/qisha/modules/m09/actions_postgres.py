"""Guarded C-11 creation from the current authoritative independent decision."""

from datetime import UTC, date
from hashlib import sha256
import json
from uuid import UUID, uuid4

from qisha.modules.m02.ports import postgres_current_session, run_audited_command
from qisha.modules.m06.ports import current_run_evidence
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event

from .identity import independent_reviewer_binding, review_party_accounts
from .review import ReviewDenied, ReviewError, ReviewScope

_METRICS = frozenset({
    "improvement_pp", "improvement_raw", "pair_coverage_pct", "evidence_coverage_pct",
    "attainment_pct", "mean_post_pct", "mean_gap_pp",
})
_REQUIRED = {"owner_user_id", "due_date", "indicator", "follow_up_window"}
_VERSIONS = {
    "instrument_version_id": "instruments", "skill_version_id": "skills",
    "target_version_id": "targets",
}


def _date(value):
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("Expected a date in YYYY-MM-DD format")
    return result


def _normalize(body):
    if not isinstance(body, dict) or not _REQUIRED <= body.keys() or body.keys() - _REQUIRED - {"basis"}:
        raise ReviewError(422, "invalid_request")
    indicator, window = body["indicator"], body["follow_up_window"]
    basis = body.get("basis")
    if (not isinstance(indicator, dict) or not {"metric_code", "instrument_version_id"} <= indicator.keys()
            or indicator.keys() - _VERSIONS.keys() - {"metric_code"}
            or not isinstance(window, dict) or window.keys() != {"start", "end"}
            or ("basis" in body and (not isinstance(basis, str) or len(basis) > 1000 or "\x00" in basis))):
        raise ReviewError(422, "invalid_request")
    try:
        owner = str(UUID(body["owner_user_id"]))
        due, start, end = _date(body["due_date"]), _date(window["start"]), _date(window["end"])
        metric = indicator["metric_code"]
        if metric not in _METRICS or end < start:
            raise ValueError("Invalid indicator or follow-up window")
        versions = {name: str(UUID(indicator[name])) for name in _VERSIONS if name in indicator}
    except (AttributeError, TypeError, ValueError):
        raise ReviewError(422, "invalid_request") from None
    return {
        "owner_user_id": owner, "due_date": due.isoformat(), "indicator": {"metric_code": metric, **versions},
        "follow_up_window": {"start": start.isoformat(), "end": end.isoformat()}, "basis": basis,
    }


class CorrectiveActionPostgres:
    """Command store on its own tenant-bound owner transaction.

    The requester resolver supplies trusted generation provenance. The
    authorization port checks canonical M02 C-11 and current reviewer
    authority, applicable M03 bindings, and M11 release of the candidate.
    The port receives both the actor and the authoritative reviewer/owner
    references. Missing authority blocks creation and replay. An authorized
    replay returns its receipt before the state preconditions (W04-03 7.3.1),
    so it still succeeds after the source result becomes stale. A new key
    then gets a state conflict.
    """

    def __init__(self, connect, *, resolve_requester, authorize):
        self._connect = connect
        self._resolve_requester = resolve_requester
        self._authorize = authorize

    def create(self, credentials, review_id, body, *, idempotency_key):
        if not isinstance(credentials, dict):
            raise ReviewError(403, "action_forbidden")
        # Malformed input is refused in the transaction, so that its denial is audited.
        return run_audited_command(
            self._connect, credentials,
            lambda sql, attempt: self._create(sql, attempt, credentials,
                                              *self._request(review_id, body, idempotency_key), idempotency_key),
            refused=ReviewError, resource_type="R18", action="C", unavailable="action_authority_unavailable",
        )

    @staticmethod
    def _request(review_id, body, idempotency_key):
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise ReviewError(428, "idempotency_key_required")
        if (len(idempotency_key) > 255 or not idempotency_key.isascii() or not idempotency_key.isprintable()
                or any(value.isspace() for value in idempotency_key)):
            raise ReviewError(422, "invalid_request")
        try:
            review_id = str(UUID(review_id))
        except (AttributeError, TypeError, ValueError):
            raise ReviewError(404, "not_found") from None
        request = _normalize(body)
        return review_id, request, sha256(json.dumps(
            [review_id, request], sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _actor(sql, credentials):
        proof, csrf = credentials.get("session_proof"), credentials.get("csrf_proof")
        if not isinstance(proof, str) or not isinstance(csrf, str):
            raise ReviewError(403, "action_forbidden")
        actor = postgres_current_session(sql, proof)
        if actor is None or actor.role.value != "TrainingManager" or (
                actor.tenant_id, actor.user_id, actor.role.value) != (
                credentials.get("tenant_id"), credentials.get("user_id"), credentials.get("role")
        ) or sql.execute("SELECT app.int001_csrf_valid(%s, %s)", (proof, csrf)).fetchone() != (True,):
            raise ReviewError(403, "action_forbidden")
        return actor

    def _create(self, sql, attempt, credentials, review_id, request, request_hash, key):
        if sql.execute("SHOW transaction_isolation").fetchone() != ("read committed",):
            raise ReviewError(503, "action_authority_unavailable")
        actor = self._actor(sql, credentials)
        sql.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 41))",
                    (f"{actor.tenant_id}:{actor.user_id}:API-C-11:{key}",))
        row = sql.execute("""
            SELECT r.id, r.program_id::text, r.cohort_id::text, p.review_cycle,
                   p.effective_version, p.draft_sha256, p.evidence_link_id::text,
                   p.run_id::text, p.reviewer_id::text, p.person_id::text,
                   p.binding_id::text, p.evidence_sha256, h.decision, rule.drafter_id::text, audit.actor_role
            FROM decision.review_publication p
            JOIN decision.recommendation r
              ON (p.tenant_id, p.recommendation_id) = (r.tenant_id, r.id)
            JOIN decision.review h ON (p.tenant_id, p.review_id) = (h.tenant_id, h.id)
            JOIN audit.audit_event audit ON (p.tenant_id, p.audit_event_id) = (audit.tenant_id, audit.id)
            JOIN decision.recommendation_rule_version rule
              ON (r.tenant_id, r.rule_id) = (rule.tenant_id, rule.id)
            WHERE (p.tenant_id, p.review_id) = (%s, %s)
            FOR UPDATE OF r
            """, (actor.tenant_id, review_id)).fetchone()
        if row is None:
            raise ReviewError(404, "not_found")
        (rec_id, program, cohort, cycle, version, draft_hash, link, run_id, reviewer_id,
         person, binding_id, evidence_hash, decision, drafter, reviewer_role) = row
        coordinates = sql.execute("""
            SELECT group_id::text, roster_version_id::text
            FROM measure.calculation_run
            WHERE (tenant_id, id, program_id, cohort_id) = (%s, %s, %s, %s)
            FOR UPDATE
            """, (actor.tenant_id, run_id, program, cohort)).fetchone()
        if coordinates is None or not actor.covers((program, cohort, coordinates[0])):
            raise ReviewError(404, "not_found")
        attempt.reference = review_id
        group, roster = coordinates
        scope = {"tenant_id": actor.tenant_id, "program_id": program, "cohort_id": cohort,
                 "group_id": group, "roster_version_id": roster}
        now, = sql.execute("SELECT clock_timestamp()").fetchone()
        owner = request["owner_user_id"]
        receipt = sql.execute("""
            SELECT action_id::text, review_id::text, request_sha256, overdue_on_create
            FROM decision.corrective_action_command
            WHERE (tenant_id, actor_id, idempotency_key) = (%s, %s, %s)
            """, (actor.tenant_id, actor.user_id, key)).fetchone()
        if receipt is None and not self._is_current_staff(sql, scope, owner, ("manager", "trainer", "me"), now):
            raise ReviewError(404, "not_found")
        action_id = receipt[0] if receipt else str(uuid4())
        overdue = receipt[3] if receipt else _date(request["due_date"]) < now.date()
        response = {"id": action_id, "review_id": review_id, "state": "open", "overdue": overdue,
                    "owner_user_id": owner, "due_date": request["due_date"],
                    "indicator": request["indicator"].copy(), "version": 1}
        source = {"recommendation_id": rec_id, "review_id": review_id, "review_cycle": cycle,
                  "reviewer_id": reviewer_id, "reviewer_role": reviewer_role,
                  "draft_sha256": draft_hash, "run_id": run_id,
                  "evidence_link_id": link, "evidence_sha256": evidence_hash, "effective_version": version}
        self._prove_authority(sql, actor, scope, source, owner, response, now)
        if receipt is not None:
            if receipt[1:3] != (review_id, request_hash):
                raise ReviewError(409, "idempotency_conflict")
            return response
        # C-16 declares a follow-up only before its window, so this action could never have one.
        if _date(request["follow_up_window"]["start"]) <= now.astimezone(UTC).date():
            raise ReviewError(422, "invalid_request")
        if decision not in ("accept", "modify") or sql.execute("""
            SELECT max(cycle) FROM decision.review_cycle WHERE (tenant_id, recommendation_id) = (%s, %s)
            """, (actor.tenant_id, rec_id)).fetchone() != (cycle,):
            raise ReviewError(409, "state_conflict")
        self._check_independence(sql, scope, now, source, drafter, person, binding_id)
        self._check_baseline(sql, scope, run_id, request["indicator"])
        self._persist(sql, actor, now, key, request_hash, scope, source, request, response)
        observed_at, = sql.execute("SELECT clock_timestamp()").fetchone()
        if self._actor(sql, credentials) != actor or not self._is_current_staff(
                sql, scope, owner, ("manager", "trainer", "me"), observed_at):
            raise ReviewError(404, "not_found")
        self._check_independence(sql, scope, observed_at, source, drafter, person, binding_id)
        self._prove_authority(sql, actor, scope, source, owner, response, observed_at)
        return response

    def _prove_authority(self, sql, actor, scope, source, owner, response, now):
        candidate = {**response, "indicator": response["indicator"].copy()}
        if self._authorize(sql, actor, scope.copy(), source.copy(), owner, candidate, now) is not True:
            raise ReviewError(404, "not_found")

    @staticmethod
    def _is_current_staff(sql, scope, account, duties, now):
        return sql.execute("""
            SELECT 1 FROM core.staff_assignment a
            JOIN core.user_account u ON (a.tenant_id, a.user_id) = (u.tenant_id, u.id)
            WHERE (a.tenant_id, a.program_id, a.cohort_id, a.user_id) = (%s, %s, %s, %s)
              AND (a.group_id IS NULL OR a.group_id = %s) AND a.duty = ANY(%s)
              AND a.validity @> %s AND a.revoked_at IS NULL AND u.active
            LIMIT 1
            """, (scope["tenant_id"], scope["program_id"], scope["cohort_id"], account,
                  scope["group_id"], list(duties), now)).fetchone() is not None

    def _check_independence(self, sql, scope, now, source, drafter, person, binding_id):
        tenant, program, cohort = (scope[key] for key in ("tenant_id", "program_id", "cohort_id"))
        reviewer, reviewer_role = source["reviewer_id"], source["reviewer_role"]
        if sql.execute("""
            SELECT 1 FROM gov.role_assignment role
            JOIN core.user_account account
              ON (role.tenant_id, role.user_id) = (account.tenant_id, account.id)
            WHERE (role.tenant_id, role.user_id, role.role) = (%s, %s, %s)
              AND (role.program_id IS NULL OR role.program_id = %s)
              AND (role.cohort_id IS NULL OR role.cohort_id = %s)
              AND (role.group_id IS NULL OR role.group_id = %s)
              AND role.validity @> %s AND role.revoked_at IS NULL AND account.active
            LIMIT 1
            """, (tenant, reviewer, reviewer_role, program, cohort, scope["group_id"], now)).fetchone() is None:
            raise ReviewError(409, "state_conflict")
        review_scope = ReviewScope(tenant, program, cohort, source["recommendation_id"])
        requester = self._resolve_requester(sql, review_scope)
        try:
            binding, _ = independent_reviewer_binding(
                sql, tenant_id=tenant, reviewer_id=reviewer,
                party_ids=review_party_accounts(sql, review_scope, drafter_id=drafter, requester_id=requester),
            )
        except ReviewDenied as error:
            raise ReviewError(409, "state_conflict", reason=error.reason) from None
        if (binding.person_id, binding.binding_id) != (person, binding_id):
            raise ReviewError(409, "state_conflict")


    @staticmethod
    def _check_baseline(sql, scope, run_id, indicator):
        try:
            versions, result = current_run_evidence(sql, scope, run_id)
            if any(identifier != versions[_VERSIONS[name]]["id"]
                   for name, identifier in indicator.items() if name in _VERSIONS):
                raise ReviewError(422, "indicator_version_mismatch")
            if result.get(indicator["metric_code"]) is None:
                raise ReviewError(422, "indicator_unavailable")
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ReviewError(409, "state_conflict") from None

    @staticmethod
    def _persist(sql, actor, now, key, request_hash, scope, source, request, response):
        action_id, review_id, audit_id = response["id"], source["review_id"], str(uuid4())
        indicator = request["indicator"]
        if append_postgres_event(sql, AuditEvent(
            event_id=audit_id, occurred_at=now, event_type="action.created",
            tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.role.value,
            resource_type="R18", resource_id=action_id, action="C", outcome=AuditOutcome.SUCCEEDED,
            reason_code=None, policy_version="qisha-access-matrix-1.0.0", reference=action_id,
            before_reference=None, after_reference=None, coi_result=None,
            versions=(str(source["review_cycle"]), str(source["effective_version"]),
                      *(indicator[name] for name in _VERSIONS if name in indicator)),
        )) is not True:
            raise ReviewError(503, "audit_unavailable")
        sql.execute("""
            INSERT INTO decision.corrective_action_command (
                tenant_id, actor_id, idempotency_key, request_sha256, action_id, review_id,
                basis, overdue_on_create, audit_event_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (actor.tenant_id, actor.user_id, key, request_hash, action_id, review_id,
                  request["basis"], response["overdue"], audit_id))
        sql.execute("""
            INSERT INTO decision.corrective_action (
                tenant_id, id, program_id, cohort_id, group_id, recommendation_id, review_id,
                review_cycle, effective_version, draft_sha256, evidence_link_id, run_id, owner_id,
                due_date, metric_code, instrument_version, skill_version, target_version,
                follow_up_start, follow_up_end
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                      %s, %s, %s, %s)
            """, (actor.tenant_id, action_id, scope["program_id"], scope["cohort_id"], scope["group_id"],
                  source["recommendation_id"], review_id, source["review_cycle"], source["effective_version"],
                  source["draft_sha256"], source["evidence_link_id"], source["run_id"],
                  request["owner_user_id"], request["due_date"], indicator["metric_code"],
                  indicator["instrument_version_id"], indicator.get("skill_version_id"),
                  indicator.get("target_version_id"), request["follow_up_window"]["start"],
                  request["follow_up_window"]["end"]))
