"""Private API-C-04 transaction and disclosure-proof contract."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from ..m02.ports import run_audited_command
from ..m12.contracts import AuditEvent, AuditOutcome
from ..m12.ports import append_postgres_event
from .recommendations import RecommendationError


REQUIRED_FEEDBACK_PROTECTIONS = frozenset({
    "floor_five", "complementary_suppression", "denominator_inference", "status_inference",
})
_THEME_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_RELEASE_REF = re.compile(r"[A-Za-z0-9._:/-]{1,255}")
_STRONG_VERSION = re.compile(r'"([1-9][0-9]{0,18})"')


@dataclass(frozen=True)
class FeedbackDisclosureProof:
    """Attestation from the trusted M11 provider for an exact manual release."""

    recommendation_id: str
    tenant_id: str
    program_id: str
    cohort_id: str
    taxonomy_version_id: str
    theme_codes: tuple[str, ...]
    release_ref: str
    projection_sha256: str
    history_sha256: str
    protections: frozenset[str]
    label_source: str
    current: bool
    withheld: bool


def parse_feedback_link(body, *, if_match, idempotency_key):
    """Validate the closed C-04 body and strong recommendation version token."""
    if not if_match:
        raise RecommendationError(428, "if_match_required")
    match = _STRONG_VERSION.fullmatch(if_match) if isinstance(if_match, str) else None
    if match is None or int(match[1]) >= 2**63:
        raise RecommendationError(412, "version_conflict")
    if not isinstance(idempotency_key, str) or not idempotency_key:
        raise RecommendationError(428, "idempotency_key_required")
    if len(idempotency_key) > 255 or not idempotency_key.isascii() or any(
        not 33 <= ord(char) <= 126 for char in idempotency_key
    ):
        raise RecommendationError(422, "invalid_request")
    if isinstance(body, dict) and body == {"mode": "no_feedback_evidence"}:
        return dict(body), int(match[1])
    if not isinstance(body, dict) or body.keys() != {
        "mode", "taxonomy_version_id", "theme_codes",
    } or body["mode"] != "theme_aggregate":
        raise RecommendationError(422, "invalid_request")
    taxonomy, codes = body["taxonomy_version_id"], body["theme_codes"]
    try:
        if not isinstance(taxonomy, str) or str(UUID(taxonomy)) != taxonomy:
            raise ValueError
    except ValueError:
        raise RecommendationError(422, "invalid_request") from None
    if not isinstance(codes, (list, tuple)) or not 1 <= len(codes) <= 32 or any(
        not isinstance(code, str) or _THEME_CODE.fullmatch(code) is None for code in codes
    ) or len(set(codes)) != len(codes):
        raise RecommendationError(422, "invalid_request")
    return {
        "mode": "theme_aggregate", "taxonomy_version_id": taxonomy, "theme_codes": sorted(codes),
    }, int(match[1])


def require_feedback_proof(proof, scope, taxonomy_version_id, theme_codes):
    """Accept only a current affirmative release for the requested projection."""
    if not isinstance(proof, FeedbackDisclosureProof) or (
        proof.recommendation_id, proof.tenant_id, proof.program_id, proof.cohort_id,
        proof.taxonomy_version_id, proof.theme_codes,
    ) != (
        scope["id"], scope["tenant_id"], scope["program_id"], scope["cohort_id"],
        taxonomy_version_id, tuple(theme_codes),
    ) or proof.current is not True or proof.withheld is not False or (
        proof.label_source != "manual" or not isinstance(proof.protections, frozenset)
        or not REQUIRED_FEEDBACK_PROTECTIONS <= proof.protections
    ) or any(
        not isinstance(value, str) or pattern.fullmatch(value) is None
        for pattern, value in (
            (_RELEASE_REF, proof.release_ref), (_SHA256, proof.projection_sha256),
            (_SHA256, proof.history_sha256),
        )
    ):
        raise RecommendationError(422, "evidence_not_proved")
    return proof


class EvidencePostgres:
    """Link evidence using a trusted, tenant-bound transaction from connect(principal).

    The transaction belongs to this command and commits on a clean exit, so a
    refusal stays audited after the evidence writes roll back.
    The binder must establish tenant scope on the same connection and hold
    canonical session and assignment authority through the command. The
    injected proof provider must load authoritative M07/M11 state in that
    transaction. The repository intentionally supplies no production binder.
    """

    def __init__(self, connect, *, authorize, prove_feedback, record_event=append_postgres_event):
        if not all(callable(binding) for binding in (connect, authorize, prove_feedback, record_event)):
            raise ValueError("C-04 requires transaction, authority, disclosure proof and audit bindings")
        self._connect = connect
        self._authorize = authorize
        self._prove_feedback = prove_feedback
        self._record_event = record_event

    def link_feedback(self, principal, recommendation_id, body, *, if_match, idempotency_key):
        import psycopg
        from psycopg.types.json import Jsonb

        if not isinstance(principal, dict):
            raise RecommendationError(403, "forbidden")

        def audited(command):
            return run_audited_command(
                self._connect, principal, command, refused=RecommendationError, resource_type="R16",
                action="C", unavailable="evidence_unavailable", record_event=self._record_event,
            )

        def refuse_role(_db, _attempt):
            raise RecommendationError(403, "forbidden")

        if principal.get("role") != "MEOfficer":
            return audited(refuse_role)
        try:
            tenant, actor = (str(UUID(principal[name])) for name in ("tenant_id", "user_id"))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise RecommendationError(403, "forbidden") from None

        def command(db, attempt):
            # Malformed input is refused here, so that its denial is audited like any other.
            try:
                if not isinstance(recommendation_id, str) or len(recommendation_id) not in (32, 36):
                    raise ValueError
                identifier = UUID(recommendation_id).hex
            except ValueError:
                raise RecommendationError(404, "not_found") from None
            request, expected_version = parse_feedback_link(
                body, if_match=if_match, idempotency_key=idempotency_key,
            )
            receipt_request = {"recommendation_id": identifier, "version": expected_version, **request}
            try:
                return self._link(
                    db, attempt, principal, tenant, actor, identifier,
                    receipt_request, idempotency_key, Jsonb,
                )
            except psycopg.errors.CheckViolation as exc:
                if exc.diag.constraint_name == "recommendation_evidence_before_coordination":
                    raise RecommendationError(409, "state_conflict") from None
                raise

        return audited(command)

    def _link(self, db, attempt, principal, tenant, actor, recommendation_id, request, key, jsonb):
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 16))",
            (f"{tenant}:{actor}:link_feedback:{key}",),
        )
        row = db.execute("""
            SELECT id, tenant_id::text, program_id::text, cohort_id::text,
                   state, version, draft_sha256, run_id::text
            FROM decision.recommendation
            WHERE (tenant_id, id) = (%s, %s) AND state <> 'abstained'
            FOR UPDATE
            """, (tenant, recommendation_id)).fetchone()
        if row is None:
            raise RecommendationError(404, "not_found")
        scope = dict(zip(
            ("id", "tenant_id", "program_id", "cohort_id", "state", "version",
             "draft_sha256", "run_id"),
            row, strict=True,
        ))
        self._require_authority(db, principal, scope)
        attempt.resource_id = recommendation_id
        self._require_current_run(db, scope)
        existing = db.execute("""
            SELECT kind, release_ref, projection_sha256, history_sha256
            FROM decision.recommendation_evidence
            WHERE (tenant_id, recommendation_id) = (%s, %s)
            """, (tenant, recommendation_id)).fetchone()
        receipt = db.execute("""
            SELECT request, response FROM decision.recommendation_command
            WHERE (tenant_id, actor_id, operation, idempotency_key) = (%s, %s, 'link_feedback', %s)
            """, (tenant, actor, key)).fetchone()
        if receipt is not None:
            if receipt[0] != request:
                raise RecommendationError(409, "idempotency_conflict")
            proof_fields = self._proof_fields(db, principal, scope, request)
            if existing != (request["mode"], *proof_fields):
                raise RecommendationError(422, "evidence_not_proved")
            self._require_authority(db, principal, scope)
            return receipt[1]
        if request["version"] != scope["version"] + (existing is not None):
            raise RecommendationError(412, "version_conflict")
        if existing is not None or scope["state"] != "draft":
            raise RecommendationError(409, "state_conflict")
        proof_fields = self._proof_fields(db, principal, scope, request)
        self._require_authority(db, principal, scope)
        evidence_id = db.execute("""
            INSERT INTO decision.recommendation_evidence (
                tenant_id, recommendation_id, draft_version, actor_id, kind, taxonomy_version,
                theme_codes, release_ref, projection_sha256, history_sha256
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """, (tenant, recommendation_id, scope["version"], actor, request["mode"],
                  request.get("taxonomy_version_id"), request.get("theme_codes"), *proof_fields)
        ).fetchone()[0]
        response = self._project(scope, request["mode"])
        db.execute("""
            INSERT INTO decision.recommendation_command (
                tenant_id, actor_id, operation, idempotency_key, request, response
            ) VALUES (%s, %s, 'link_feedback', %s, %s, %s)
            """, (tenant, actor, key, jsonb(request), jsonb(response)))
        self._audit(db, scope, actor, evidence_id)
        return response

    def _require_authority(self, db, principal, scope):
        try:
            permitted = self._authorize(db, principal, scope)
        except OSError:
            raise RecommendationError(503, "audit_unavailable") from None
        if permitted is not True:
            raise RecommendationError(404, "not_found")

    @staticmethod
    def _require_current_run(db, scope):
        # M06 stale events reference this immutable run. Its FK key-share
        # lock conflicts with this lock until the evidence transaction ends.
        run = (scope["tenant_id"], scope["run_id"])
        present = db.execute("""
            SELECT 1 FROM measure.calculation_run
            WHERE (tenant_id, id) = (%s, %s) FOR UPDATE
            """, run).fetchone()
        if present is None or db.execute("""
            SELECT 1 FROM measure.result_status_event WHERE (tenant_id, run_id) = (%s, %s)
            """, run).fetchone() is not None:
            raise RecommendationError(409, "run_not_current")

    def _proof_fields(self, db, principal, scope, request):
        if request["mode"] == "no_feedback_evidence":
            return (None, None, None)
        version, theme_codes = request["taxonomy_version_id"], tuple(request["theme_codes"])
        rows = db.execute("""
            SELECT theme.theme_code
            FROM decision.theme_taxonomy_theme AS theme
            JOIN decision.theme_taxonomy_version AS taxonomy
              ON (taxonomy.tenant_id, taxonomy.version_id) = (theme.tenant_id, theme.version_id)
            WHERE (theme.tenant_id, theme.version_id) = (%s, %s)
              AND taxonomy.approved AND theme.theme_code = ANY(%s)
            FOR SHARE OF theme, taxonomy
            """, (scope["tenant_id"], version, list(theme_codes))).fetchall()
        if {row[0] for row in rows} != set(theme_codes):
            raise RecommendationError(422, "evidence_not_proved")
        try:
            proof = self._prove_feedback(db, principal, scope, version, theme_codes)
        except Exception:
            raise RecommendationError(422, "evidence_not_proved") from None
        proof = require_feedback_proof(proof, scope, version, theme_codes)
        return proof.release_ref, proof.projection_sha256, proof.history_sha256

    @staticmethod
    def _project(scope, mode):
        return {
            "id": scope["id"], "state": scope["state"], "draft_sha256": scope["draft_sha256"],
            "version": scope["version"] + 1, "evidence": {
                "feedback_evidence": "linked" if mode == "theme_aggregate" else "no_feedback_evidence",
            },
        }

    def _audit(self, db, scope, actor, evidence_id):
        try:
            result = self._record_event(db, AuditEvent(
                event_id=str(uuid4()), occurred_at=datetime.now(UTC),
                event_type="rec.evidence_linked", tenant_id=scope["tenant_id"],
                actor_id=actor, actor_role="MEOfficer", resource_type="R16",
                resource_id=scope["id"], action="C", outcome=AuditOutcome.SUCCEEDED,
                reason_code=None, policy_version="qisha-access-matrix-1.0.0",
                reference=str(evidence_id), before_reference=scope["draft_sha256"],
                after_reference=None, coi_result=None,
                versions=(str(scope["version"]), str(scope["version"] + 1)),
            ))
            if result is not True:
                raise ValueError("audit not appended")
        except Exception:
            raise RecommendationError(503, "audit_unavailable") from None
