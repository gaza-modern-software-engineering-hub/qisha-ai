"""Bind a private command transaction to the caller's current session."""

from qisha.modules.m02.ports import postgres_current_session

from .review import ReviewError


def require_actor(sql, credentials, *, forbidden, unavailable, unsafe=True):
    """Return the current actor for matching credentials, with CSRF proof on writes."""
    if sql.execute("SHOW transaction_isolation").fetchone() != ("read committed",):
        raise ReviewError(503, unavailable)
    proof, csrf = credentials.get("session_proof"), credentials.get("csrf_proof")
    actor = postgres_current_session(sql, proof) if isinstance(proof, str) else None
    if actor is None or (actor.tenant_id, actor.user_id, actor.role.value) != (
            credentials.get("tenant_id"), credentials.get("user_id"), credentials.get("role")):
        raise ReviewError(403, forbidden)
    if unsafe and (not isinstance(csrf, str) or sql.execute(
            "SELECT app.int001_csrf_valid(%s, %s)", (proof, csrf)).fetchone() != (True,)):
        raise ReviewError(403, forbidden)
    return actor
