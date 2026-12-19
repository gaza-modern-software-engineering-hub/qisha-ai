"""Bind the S1-BL-025 import endpoints (I-01..I-09) to M01 and R10 policy.

The adapter resolves the current M01 session on every decision, enforces
CSRF on unsafe requests at construction, and delegates the scoped decision
to the canonical M02 policy with the ``import`` assignment duty. Commit and
the other state-creating import commands map to R10 CREATE, which the
policy gates behind a fresh step-up. Cancel maps to UPDATE: R10 currently
grants MEOfficer only CREATE/READ, so cancel stays denied until the
I-09-vs-R10 contract conflict is resolved by the product owner; this
adapter must not silently widen the policy to make cancel pass.
"""

from qisha.modules.m01.contracts import RequestProof, SessionCheck

from . import policy

_FEATURES = policy.FeatureFlags(False, False, False)
_ACTIONS = {
    "read": policy.Action.READ,
    "create": policy.Action.CREATE,
    "upload": policy.Action.CREATE,
    "validate": policy.Action.CREATE,
    "commit": policy.Action.CREATE,
    "cancel": policy.Action.UPDATE,
}
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _header(headers, name):
    for key in (name, "HTTP_" + name.upper().replace("-", "_")):
        value = headers.get(key)
        if isinstance(value, str):
            return value
    return None


def _session_identifier(headers):
    cookie = _header(headers, "cookie") or ""
    for pair in cookie.split(";"):
        name, separator, value = pair.strip().partition("=")
        if separator and name == "__Host-qisha_session":
            return value
    return ""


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
                raise PermissionError("unsafe import request rejected")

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

    def permit(self, scope, action):
        """Return True only for a current, scoped, policy-permitted action."""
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
            purpose="import",
            as_of=self._clock(),
            features=_FEATURES,
            assignments=self._assignments,
            assignment_duty="import",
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
