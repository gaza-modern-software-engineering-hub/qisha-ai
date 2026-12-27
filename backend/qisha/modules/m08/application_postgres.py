"""C-01 and C-04 on the application login, through the functions of migration 057."""

from uuid import UUID

from ..m02.ports import read_postgres_aggregate_inputs
from ..m06.ports import canonical_run_evidence
from .recommendations import RecommendationError

_INVALID = 422, "validation_failed"


def _identifier(value):
    try:
        return str(UUID(value))
    except (AttributeError, TypeError, ValueError):
        raise RecommendationError(*_INVALID) from None


def generate_drafts(sql, credentials, scope, body, *, idempotency_key):
    """Verify the run from its committed source, then store its drafts and their requester.

    The caller has authorized C-01 over scope in this transaction. The database derives
    each draft or abstention from the stored result and the approved rules, and binds a new
    draft to the MEOfficer whose current session requested it. Later requests never replace
    that requester.
    """
    if not isinstance(body, dict) or body.keys() != {"run_id", "rule_version_ids"} or not isinstance(
            body["rule_version_ids"], list) or not 1 <= len(body["rule_version_ids"]) <= 100:
        raise RecommendationError(*_INVALID)
    rules = [_identifier(value) for value in body["rule_version_ids"]]
    proof = credentials["session_proof"]
    if not scope["stale"]:
        request = {name: scope[name] for name in (
            "tenant_id", "program_id", "cohort_id", "group_id", "roster_version_id", "run_id")}
        try:
            canonical_run_evidence(request, read_postgres_aggregate_inputs(sql, proof, [request]))
        except (AttributeError, KeyError, PermissionError, TypeError, ValueError):
            raise RecommendationError(409, "state_conflict") from None
    answer, = sql.execute("SELECT app.m08_generate(%s, %s, %s, %s, %s::uuid[])", (
        proof, credentials["csrf_proof"], _identifier(idempotency_key), scope["run_id"], rules)).fetchone()
    return answer


def link_feedback(sql, credentials, scope, body, *, recommendation_id, if_match):
    """Record that no feedback evidence exists.

    A theme aggregate needs an affirmative M11 release of that theme projection. No M11
    release covers themes, so the request is refused and nothing is stored.
    """
    if body != {"mode": "no_feedback_evidence"}:
        raise RecommendationError(*_INVALID)
    answer, = sql.execute("SELECT app.m08_link_no_feedback(%s, %s, %s, %s)", (
        credentials["session_proof"], credentials["csrf_proof"], recommendation_id, if_match)).fetchone()
    return answer
