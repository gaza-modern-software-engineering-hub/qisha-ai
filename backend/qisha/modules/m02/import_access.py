"""Bind the S1-BL-025 import endpoints (I-01..I-09) to M01 and R10 policy.

The adapter resolves the current M01 session on every decision, enforces
CSRF on unsafe requests at construction, and delegates the scoped decision
to the canonical M02 policy with the ``import`` assignment duty. I-09 uses the creator's R10 CREATE lifecycle authority.
Commit requires fresh step-up.
"""

from qisha.modules.m01.contracts import RequestProof, SessionCheck
from qisha.modules.m01.ports import postgres_csrf_proof

from .http_request import session_id
from .ports import ImportRequestRejected

from . import policy

_FEATURES = policy.FeatureFlags(False, False, False)
_ACTIONS = {
    "read": policy.Action.READ,
    "create": policy.Action.CREATE,
    "upload": policy.Action.CREATE,
    "validate": policy.Action.CREATE,
    "commit": policy.Action.CREATE,
    "cancel": policy.Action.CREATE,
}
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _header(headers, name):
    for key in (name, "HTTP_" + name.upper().replace("-", "_")):
        value = headers.get(key)
        if isinstance(value, str):
            return value
    return None


def _session_identifier(headers):
    return session_id(_header(headers, "cookie"))


def bind_postgres_import_request(db, env, session_policy):
    """Pin the browser proof to this transaction after tenant binding."""
    proof = _session_identifier(env)
    if not proof:
        return False
    if env.get("REQUEST_METHOD") in _UNSAFE:
        headers = {name: _header(env, name) for name in (
            "x-csrf-token", "origin", "referer", "sec-fetch-site",
        )}
        csrf = postgres_csrf_proof(headers, session_policy)
        if not db.execute("SELECT app.int001_csrf_valid(%s,%s)", (proof, csrf)).fetchone()[0]:
            return False
    db.execute("SELECT set_config('qisha.import_session_proof', %s, true)", (proof,))
    return True


class ImportAccess:
    """Current-session R10 decisions for one import request."""

    def __init__(self, headers, sessions, assignments, clock, record_event,
                 resolve_principal, resolve_review):
        self._headers = headers
        self._sessions = sessions
        self._assignments = assignments
        self._clock = clock
        self._record = record_event
        self._resolve_principal = resolve_principal
        self._resolve_review = resolve_review
        self._identifier = _session_identifier(headers)
        method = (_header(headers, "request-method")
                  or headers.get("REQUEST_METHOD") or "GET").upper()
        if method in _UNSAFE:
            proof = RequestProof(
                _header(headers, "x-csrf-token"), _header(headers, "origin"),
                _header(headers, "referer"), _header(headers, "sec-fetch-site"),
            )
            try:
                check = self._sessions.check_unsafe(self._identifier, proof)
            except TypeError:
                check = self._sessions.check_unsafe(self._identifier, proof,
                                                    allow_scoped=True)
            if check is not SessionCheck.ALLOWED:
                code = "csrf_rejected" if check is SessionCheck.CSRF_REJECTED else "unauthenticated"
                raise ImportRequestRejected(code)

    def _principal(self):
        try:
            identity = self._sessions.current(self._identifier)
        except TypeError:
            identity = self._sessions.current(self._identifier, allow_scoped=True)
        if identity is None:
            return None
        principal = policy.Principal(
            identity.tenant_id, identity.user_id, identity.role,
            self._identifier, identity.auth_epoch,
        )
        if self._resolve_principal is not None:
            resolved = self._resolve_principal(principal)
            if isinstance(resolved, tuple):
                resolved = resolved[0]
            if not isinstance(resolved, policy.Principal):
                return None
            principal = resolved
        return principal

    def permit_quarantine_escalation(self, scope, case):
        """Evaluate the scoped R11 READ and UPDATE cells for API-I-13."""
        principal = self._principal()
        program, cohort = scope.get("program_id"), scope.get("cohort_id")
        if (principal is None or principal.role is not policy.Role.ME_OFFICER
                or set(scope) != {"program_id", "cohort_id"} or not program or not cohort
                or not self._sessions.role_covers(principal, (program, cohort, None))
                or self._sessions.has_fresh_step_up(self._identifier) is not True):
            return False
        resource = policy.Resource(
            principal.tenant_id, "R11", case, program, cohort, None, "open", "L2",
        )
        as_of = self._clock()
        return all(policy.authorize(
            principal=principal, resource=resource, action=action, purpose="API-I-13",
            as_of=as_of, features=_FEATURES, assignments=self._assignments,
            assignment_duty="me", grant=None, resolve_audit_reference=None,
            fresh_step_up=True, authority_current=None, artifact_parties=None,
            eligible_reviewers=None, record_event=self._record,
        ).decision == policy.Decision.PERMIT for action in (policy.Action.READ, policy.Action.UPDATE))

    def permit(self, scope, action):
        """Return True only for a current, scoped, policy-permitted action."""
        if action in ("quarantine", "case", "trainees"):
            if not isinstance(scope, dict) or not scope.get("program_id") or not scope.get("cohort_id"):
                return False
            principal = self._principal()
            roles = {
                "quarantine": (policy.Role.ME_OFFICER, policy.Role.TRAINING_MANAGER),
                "case": (policy.Role.ME_OFFICER,),
                "trainees": (policy.Role.ME_OFFICER, policy.Role.TRAINING_MANAGER, policy.Role.TRAINER),
            }
            # Storage checks the canonical session and exact current duty again.
            return (principal is not None and principal.role in roles[action]
                    and self._sessions.role_covers(principal, (
                        scope["program_id"], scope["cohort_id"], scope.get("group_id"))))
        mapped = _ACTIONS.get(action)
        if mapped is None or not isinstance(scope, dict):
            return False
        principal = self._principal()
        if principal is None:
            return False
        program = scope.get("program_id")
        cohort = scope.get("cohort_id")
        if not program or not cohort:
            return False
        covered = self._sessions.role_covers(
            principal, (program, cohort, scope.get("group_id")))
        if not covered:
            return False
        resource = policy.Resource(
            principal.tenant_id, "R10", scope.get("batch_id"), program,
            cohort, principal.user_id, scope.get("state", "awaiting_upload"),
            "L2", created_by=principal.user_id,
        )
        result = policy.authorize(
            principal=principal,
            resource=resource,
            action=mapped,
            purpose="import_discard" if action == "cancel" else "import",
            as_of=self._clock(),
            features=_FEATURES,
            assignments=self._assignments,
            assignment_duty="me",
            grant=None,
            resolve_audit_reference=None,
            fresh_step_up=bool(
                self._sessions.has_fresh_step_up(self._identifier)),
            authority_current=None,
            artifact_parties=None,
            eligible_reviewers=None,
            record_event=self._record,
        )
        return result.decision == policy.Decision.PERMIT


def import_access(headers, sessions, assignments, clock, record_event,
                  resolve_principal, resolve_review):
    """Construct the R10 import access adapter for one request."""
    return ImportAccess(headers, sessions, assignments, clock, record_event,
                        resolve_principal, resolve_review)
