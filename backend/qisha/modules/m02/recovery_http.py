"""Local L2 HTTP binding for W04-03 recovery requests and credential recovery.

The caller supplies server-owned account and authority facts. The handler owns
one process-local ledger and serializes access to it. The audit sink must append
once or raise before appending. Callbacks must not reenter the handler or write
to fenced state during publication. The shared session service fences logins and
session checks. The host must serialize any other writes to the local stores.
The guarantee is process-local and assumes normal in-memory dict writes.
A persistent deployment requires the PostgreSQL transaction and protected
institutional broker in W04-02 sections 20.1 and 21.1.
"""

from collections import deque
from contextlib import nullcontext
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from hmac import compare_digest, digest
from http.cookies import CookieError, SimpleCookie
from re import fullmatch
from secrets import token_bytes, token_urlsafe
from threading import Lock
from uuid import UUID, uuid4

from qisha.modules.m01.contracts import RequestProof, Role, SessionCheck
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .authority import AuthorityScope, IndependentAuthority, authority_failure
from .policy import Action, CANONICAL_BUNDLE, Scope


_CREATE_CELL = CANONICAL_BUNDLE.cell(Role.ORG_ADMIN, "R02", Action.CREATE)
_REVIEW_CELL = CANONICAL_BUNDLE.cell(Role.EXPERT_APPROVER, "R02", Action.APPROVE)
_CREATE_ROUTE = r"/api/v1/users/([^/]+)/recovery-codes"
_RECEIPT_ROUTE = r"/api/v1/recovery-requests/([^/]+)(?:/(decision|issue|revoke|redeem))?"
_SCOPE_FIELDS = ("program_id", "cohort_id", "group_id")
_HEADER_NAME = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"

_PROBLEMS = {
    "unknown_parameter": (400, "Unknown parameter", "معامل غير معروف"),
    "malformed_request": (400, "Invalid request", "طلب غير صالح"),
    "unauthenticated": (401, "Authentication required", "المصادقة مطلوبة"),
    "forbidden": (403, "Forbidden", "غير مسموح"),
    "csrf_rejected": (403, "Request verification failed", "تعذّر التحقق من الطلب"),
    "reauth_required": (403, "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "separation_of_duties": (403, "An alternate reviewer is required", "يتطلب مراجعًا بديلًا"),
    "not_found": (404, "Not found", "غير موجود"),
    "state_conflict": (409, "State conflict", "تعارض في الحالة"),
    "idempotency_key_reused": (409, "Idempotency key reused", "أُعيد استخدام مفتاح التكرار"),
    "precondition_failed": (412, "Precondition failed", "لم يتحقق الشرط المسبق"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "precondition_required": (428, "Precondition required", "الشرط المسبق مطلوب"),
    "rate_limited": (429, "Too many requests", "طلبات كثيرة جدًا"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}


@dataclass(frozen=True)
class AccountBinding:
    scope: tuple[tuple[str, str], ...]
    account_version: int
    auth_epoch: int
    lineage_ref: str
    lineage_version: int
    lineage_time: datetime
    action: str
    reason_code: str

    @property
    def scope_ref(self):
        return self.scope[-1][1]


@dataclass(frozen=True)
class RecoveryVerifier:
    digest: bytes = field(repr=False)
    issued_at: datetime
    requester_epoch: int
    consumed_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True)
class RecoveryRequest:
    receipt_id: str
    tenant_id: str
    requester_id: str
    subject_id: str
    binding: AccountBinding
    expires_at: datetime
    version_tag: str
    state: str = "pending"
    decision: tuple[str, str | None] | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    authority_ref: str | None = None
    approver_epoch: int | None = None
    revocation: tuple[str, str | None] | None = None
    audit_ref: str | None = None
    verifier: RecoveryVerifier | None = None


@dataclass(frozen=True)
class Replay:
    request_digest: bytes
    receipt_id: str
    expires_at: datetime


def _uuid(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def _scope(account):
    if not isinstance(account, dict):
        return ()
    scope = account.get("scope_ref", {})
    if not isinstance(scope, dict) or set(scope) - set(_SCOPE_FIELDS):
        return ()
    fields = tuple(field for field in _SCOPE_FIELDS if field in scope)
    if not fields or fields != _SCOPE_FIELDS[:len(fields)]:
        return ()
    normalized = tuple((field, _uuid(scope[field])) for field in fields)
    return normalized if all(value is not None for _, value in normalized) else ()


def _binding(account, now):
    scope = _scope(account)
    if not scope:
        return None
    versions = (account.get("account_version"), account.get("auth_epoch"))
    first_activation = account.get("first_activation")
    never_activated = account.get("never_activated")
    if any(type(version) is not int or version < 1 for version in versions):
        return None
    if (first_activation is None) == (never_activated is None):
        return None
    if first_activation is not None:
        evidence, action, reason = first_activation, "recovery_code", "lost_access"
    else:
        evidence, action, reason = never_activated, "activation_code", "initial_activation"
    if not isinstance(evidence, dict):
        return None
    ref = _uuid(evidence.get("event_id"))
    version = evidence.get("evidence_version")
    occurred_at = evidence.get("occurred_at")
    if (ref is None or type(version) is not int or version < 1
            or not isinstance(occurred_at, datetime) or occurred_at.utcoffset() is None
            or occurred_at > now or evidence.get("current", True) is not True):
        return None
    return AccountBinding(scope, *versions, ref, version, occurred_at, action, reason)


def _etag():
    return f'"{uuid4()}"'


def _session_id(value):
    cookie = SimpleCookie()
    try:
        cookie.load(value)
    except CookieError:
        return ""
    morsel = cookie.get("__Host-qisha_session")
    return morsel.value if morsel else ""


def _normalized_headers(headers):
    if not isinstance(headers, Mapping):
        return None
    normalized = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not fullmatch(_HEADER_NAME, name):
            return None
        name = name.lower()
        if (name in normalized or not isinstance(value, str)
                or any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in value)):
            return None
        normalized[name] = value
    return normalized


def _problem(code, headers, *, retry_after=None):
    status, english, arabic = _PROBLEMS[code]
    language = headers.get("accept-language", "ar").lower()
    body = {
        "type": f"urn:qisha:problem:{code}",
        "title": english if language.startswith("en") else arabic,
        "status": status,
        "code": code,
        "request_id": str(uuid4()),
    }
    response_headers = {"Content-Type": "application/problem+json", "Cache-Control": "no-store"}
    if retry_after is not None:
        response_headers["Retry-After"] = str(retry_after)
        body["retry_after_seconds"] = retry_after
    return status, response_headers, body


def _json(status, body, **headers):
    return status, {"Content-Type": "application/json", "Cache-Control": "no-store", **headers}, body


def _receipt(request, state):
    return {"receipt_id": request.receipt_id, "state": state}


def _state(request, now):
    if request.state in ("pending", "approved", "issued") and now >= request.expires_at:
        return "expired"
    return request.state


def _reason(reason, reason_codes):
    if not isinstance(reason, dict) or set(reason) - {"code", "note"}:
        return None
    code = reason.get("code")
    if not isinstance(code, str) or code not in reason_codes:
        return None
    note = reason.get("note")
    if "note" in reason and (not isinstance(note, str) or len(note) > 1000
                             or (note and not note.isprintable())):
        return None
    return code, note


def _approval(body, reason_codes):
    if not isinstance(body, dict) or set(body) != {"outcome", "reason"}:
        return None
    outcome = body["outcome"]
    reason = _reason(body["reason"], reason_codes)
    if outcome not in ("approve", "reject") or reason is None:
        return None
    return outcome, *reason


def _recovery_response(status):
    return status, {"Cache-Control": "no-store"}, None


def _redemption_body(body):
    limits = {"code": 256, "new_password": 256, "institutional_proof": 512}
    return (
        isinstance(body, dict) and body.keys() == limits.keys()
        and all(isinstance(body[name], str) and 0 < len(body[name]) <= limit
                and not any(0xD800 <= ord(char) <= 0xDFFF for char in body[name])
                for name, limit in limits.items())
    )


class _RecoveryHandler:
    def __init__(self, *, sessions, clock, accounts, current_authority,
                 decision_reason_codes, request_ttl, record_audit, rate_limit,
                 recovery_proofs, hash_password):
        self.sessions = sessions
        self.clock = clock
        self.accounts = accounts
        self.current_authority = current_authority
        self.decision_reason_codes = frozenset(decision_reason_codes)
        self.request_ttl = request_ttl
        self.record_audit = record_audit
        self.rate_limit = rate_limit
        self.lock = Lock()
        self.requests = {}
        self.pending = {}
        self.replays = {}
        self.issue_replays = {}
        self.outstanding_codes = {}
        self.recovery_proofs = (
            sessions.recovery_proof_store(recovery_proofs) if recovery_proofs is not None else None
        )
        self.hash_password = hash_password
        self.redemption_attempts = deque()
        self.digest_key = token_bytes(32)

    def __call__(self, method, path, headers, body=None):
        if not isinstance(method, str) or not isinstance(path, str):
            return _problem("malformed_request", {})
        headers = _normalized_headers(headers)
        route, _, query = path.partition("?")
        create = fullmatch(_CREATE_ROUTE, route) if method == "POST" else None
        receipt = fullmatch(_RECEIPT_ROUTE, route)
        action = receipt[2] if receipt else None
        if method == "POST" and action == "redeem":
            with self.lock, self.sessions.credential_change(), self._transaction():
                return self._redeem(_uuid(receipt[1]), headers, body, query, self.clock())

        if headers is None:
            return _problem("malformed_request", {})
        receipt_route = receipt and (
            (method == "GET" and action is None)
            or (method == "POST" and action in ("decision", "issue", "revoke"))
        )
        if not create and not receipt_route:
            return _problem("not_found", headers)
        sid = _session_id(headers.get("cookie", ""))
        with self.lock, self.sessions.credential_change(), self._transaction():
            actor = self.sessions.current(sid)
            if actor is None:
                return _problem("unauthenticated", headers)
            if method == "POST":
                proof = RequestProof(
                    headers.get("x-csrf-token"), headers.get("origin"),
                    headers.get("referer"), headers.get("sec-fetch-site"),
                )
                check = self.sessions.check_unsafe(sid, proof)
                if check is not SessionCheck.ALLOWED:
                    code = "csrf_rejected" if check is SessionCheck.CSRF_REJECTED else "unauthenticated"
                    return _problem(code, headers)

            self._lock_tenant(actor.tenant_id)
            if self.sessions.current(sid) != actor:
                return _problem("unauthenticated", headers)
            now = self.clock()
            if query:
                return self._deny("unknown_parameter", headers, actor, now)
            if self.rate_limit is not None:
                try:
                    retry_after = self.rate_limit(sid, now)
                except Exception:
                    return _problem("unavailable", headers)
                if type(retry_after) is int and retry_after > 0:
                    return _problem("rate_limited", headers, retry_after=retry_after)
                if self.sessions.current(sid) != actor:
                    return _problem("unauthenticated", headers)
                now = self.clock()
            if create:
                return self._create(_uuid(create[1]), actor, sid, headers, body, now)
            request = self._get_request(actor.tenant_id, _uuid(receipt[1]))
            if self.sessions.current(sid) != actor:
                return _problem("unauthenticated", headers)
            now = self.clock()
            if request is None:
                return self._deny("not_found", headers, actor, now)
            if action == "issue":
                return self._issue(request, actor, sid, headers, body, now)
            account = (self._get_account(actor.tenant_id, request.subject_id) or {})
            if self.sessions.current(sid) != actor:
                return _problem("unauthenticated", headers)
            return self._existing(method, action, request, account, actor, sid, headers, body, self.clock())

    def _transaction(self):
        return nullcontext()

    def _lock_tenant(self, tenant):
        pass

    def _get_account(self, tenant, subject):
        return self.accounts.get((tenant, subject))

    def _get_request(self, tenant, receipt):
        return self.requests.get((tenant, receipt))

    def _get_active(self, state, tenant, subject):
        index = self.pending if state == "pending" else self.outstanding_codes
        return self._get_request(tenant, index.get((tenant, subject)))

    def _save_request(self, request):
        self.requests[request.tenant_id, request.receipt_id] = request
        subject = (request.tenant_id, request.subject_id)
        for state, index in (("pending", self.pending), ("issued", self.outstanding_codes)):
            if request.state == state:
                index[subject] = request.receipt_id
            elif index.get(subject) == request.receipt_id:
                del index[subject]

    def _get_replay(self, operation, tenant, actor, key_digest):
        ledger = self.replays if operation == "create" else self.issue_replays
        return ledger.get((tenant, actor, key_digest))

    def _save_replay(self, operation, tenant, actor, key_digest, replay):
        ledger = self.replays if operation == "create" else self.issue_replays
        ledger[tenant, actor, key_digest] = replay

    def _event(self, request, actor, now, event_type, outcome, *, reason=None, event_id=None):
        return AuditEvent(
            event_id=event_id or str(uuid4()), occurred_at=now, event_type=event_type,
            tenant_id=actor.tenant_id if actor else request.tenant_id if request else None,
            actor_id=actor.user_id if actor else None,
            actor_role=actor.role.value if actor else None,
            resource_type="R02", resource_id=request.receipt_id if request else None,
            action=event_type, outcome=outcome, reason_code=reason,
            policy_version=CANONICAL_BUNDLE.version, reference=None,
            before_reference=None, after_reference=request.state if request else None,
            coi_result=None,
        )

    def _append(self, event):
        try:
            self.record_audit(event)
        except Exception:
            return False
        return True

    def _deny(self, code, headers, actor, now, *, request=None):
        event = self._event(request, actor, now, "user.recovery_denied", AuditOutcome.DENIED,
                            reason=code)
        if not self._append(event) and code != "not_found":
            return _problem("unavailable", headers)
        return _problem(code, headers)

    def _create(self, subject, actor, sid, headers, body, now):
        if (actor.role is not Role.ORG_ADMIN or _CREATE_CELL is None
                or _CREATE_CELL.scope is not Scope.TENANT or not _CREATE_CELL.request_only):
            return self._deny("forbidden", headers, actor, now)
        account = self._get_account(actor.tenant_id, subject)
        if self.sessions.current(sid) != actor:
            return _problem("unauthenticated", headers)
        now = self.clock()
        if subject is None or account is None:
            return self._deny("not_found", headers, actor, now)
        if body is not None:
            return self._deny("malformed_request", headers, actor, now)
        binding = _binding(account, now)
        if binding is None:
            return self._deny("forbidden", headers, actor, now)
        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            return self._deny("malformed_request", headers, actor, now)

        key_digest = digest(self.digest_key, key.encode("ascii"), "sha256")
        request_digest = digest(self.digest_key, f"A-05/{subject}".encode("ascii"), "sha256")
        replay_key = (actor.tenant_id, actor.user_id, key_digest)
        replay = self._get_replay("create", *replay_key)
        if replay is not None:
            if not compare_digest(replay.request_digest, request_digest):
                return self._deny("idempotency_key_reused", headers, actor, now)
            request = self._get_request(actor.tenant_id, replay.receipt_id)
            if self.sessions.current(sid) != actor:
                return _problem("unauthenticated", headers)
            now = self.clock()
            if now >= replay.expires_at:
                return self._deny("state_conflict", headers, actor, now)
            if (request is None or request.requester_id != actor.user_id
                    or request.subject_id != subject or request.binding.scope != binding.scope):
                return self._deny("not_found", headers, actor, now)
            event = self._event(request, actor, now, "user.recovery_request_replayed",
                                AuditOutcome.PERMITTED)
            if not self._append(event):
                return _problem("unavailable", headers)
            return _json(202, _receipt(request, _state(request, now)), **{"Idempotent-Replayed": "true"})

        pending_request = self._get_active("pending", actor.tenant_id, subject)
        if self.sessions.current(sid) != actor:
            return _problem("unauthenticated", headers)
        now = self.clock()
        if pending_request is not None and _state(pending_request, now) == "pending":
            return self._deny("state_conflict", headers, actor, now)

        request = RecoveryRequest(
            str(uuid4()), actor.tenant_id, actor.user_id, subject, binding,
            now + self.request_ttl, _etag(), audit_ref=str(uuid4()),
        )
        expired = None
        if pending_request is not None and pending_request.state == "pending":
            expired = replace(pending_request, state="expired", version_tag=_etag())
        event = self._event(request, actor, now, "user.recovery_requested", AuditOutcome.SUCCEEDED,
                            event_id=request.audit_ref)
        if not self._append(event):
            return _problem("unavailable", headers)
        if expired is not None:
            self._save_request(expired)
        self._save_request(request)
        self._save_replay("create", *replay_key, Replay(request_digest, request.receipt_id, request.expires_at))
        return _json(202, _receipt(request, "pending"))

    def _existing(self, method, action, request, account, actor, sid, headers, body, now):
        requester = actor.user_id == request.requester_id and actor.role is Role.ORG_ADMIN
        if _scope(account) != request.binding.scope:
            return self._deny("not_found", headers, actor, now)
        if method == "GET" and requester:
            return _json(200, _receipt(request, _state(request, now)))
        own_request = actor.user_id in (request.requester_id, request.subject_id)
        if method == "POST" and requester:
            return self._deny("separation_of_duties", headers, actor, now, request=request)
        if (actor.role is not Role.EXPERT_APPROVER or _REVIEW_CELL is None
                or _REVIEW_CELL.scope is not Scope.ASSIGNED or not _REVIEW_CELL.authority_required):
            return self._deny("not_found", headers, actor, now)
        try:
            authority = self.current_authority(actor.tenant_id, actor.user_id)
        except Exception:
            return self._deny("not_found", headers, actor, now)
        stepped_up = self.sessions.has_fresh_step_up(sid)
        now = self.clock()
        # The authority reader can refresh account facts while resolving delegation.
        # Use the latest scope and binding for the response or state transition.
        account = (self._get_account(actor.tenant_id, request.subject_id) or {})
        if _scope(account) != request.binding.scope:
            return self._deny("not_found", headers, actor, now)
        if (not isinstance(authority, IndependentAuthority)
                or not isinstance(authority.scope, AuthorityScope)
                or type(authority.auth_epoch) is not int
                or authority.tenant_id != actor.tenant_id or authority.user_id != actor.user_id
                or not authority.scope.covers(request.binding.scope_ref)):
            return self._deny("not_found", headers, actor, now)
        failure = authority_failure(
            authority=authority, tenant_id=actor.tenant_id, user_id=actor.user_id, role=actor.role,
            scope_ref=request.binding.scope_ref, auth_epoch=actor.auth_epoch, as_of=now,
            forbidden_persons=frozenset({request.requester_id, request.subject_id}),
        )
        if failure is not None:
            return self._deny("not_found", headers, actor, now)
        if own_request:
            if method == "GET":
                return self._deny("not_found", headers, actor, now)
            return self._deny("separation_of_duties", headers, actor, now, request=request)
        if not stepped_up:
            return self._deny("reauth_required", headers, actor, now)
        if method == "GET":
            detail = {
                **_receipt(request, _state(request, now)),
                "subject_ref": request.subject_id,
                "scope_ref": dict(request.binding.scope),
                "request_kind": "recovery",
                "action": request.binding.action,
                "expires_at": request.expires_at.astimezone(timezone.utc).isoformat(),
                "reason_code": request.binding.reason_code,
            }
            tag = self._current_tag(request, now)
            return _json(200, detail, ETag=tag)
        if action == "revoke":
            return self._revoke(request, actor, headers, body, now)
        return self._decide(request, account, actor, authority, headers, body, now)

    @staticmethod
    def _current_tag(request, now):
        if _state(request, now) == "expired":
            return f'{request.version_tag[:-1]}-expired"'
        return request.version_tag

    def _decide(self, request, account, actor, authority, headers, body, now):
        if "if-match" not in headers:
            return self._deny("precondition_required", headers, actor, now, request=request)
        if headers["if-match"] != self._current_tag(request, now):
            return self._deny("precondition_failed", headers, actor, now, request=request)
        if _state(request, now) != "pending" or _binding(account, now) != request.binding:
            return self._deny("state_conflict", headers, actor, now, request=request)
        if account.get("institutional_delivery_approved") is not True:
            return self._deny("forbidden", headers, actor, now, request=request)
        decision = _approval(body, self.decision_reason_codes)
        if decision is None:
            return self._deny("validation_failed", headers, actor, now, request=request)

        outcome, code, note = decision
        decided = replace(
            request, state="approved" if outcome == "approve" else "rejected",
            version_tag=_etag(), decision=(code, note), decided_by=actor.user_id, decided_at=now,
            authority_ref=authority.approval_reference, approver_epoch=actor.auth_epoch,
            audit_ref=str(uuid4()),
        )
        event = self._event(decided, actor, now, "user.recovery_decided", AuditOutcome.SUCCEEDED,
                            reason=code, event_id=decided.audit_ref)
        if not self._append(event):
            return _problem("unavailable", headers)
        self._save_request(decided)
        return _json(200, _receipt(decided, decided.state), ETag=decided.version_tag)


    def _current_approval(self, request):
        try:
            authority = self.current_authority(request.tenant_id, request.decided_by)
        except Exception:
            return None
        if self.sessions.has_current_identity(
            request.tenant_id, request.decided_by, Role.EXPERT_APPROVER, request.approver_epoch,
        ):
            return authority
        return None

    @staticmethod
    def _approval_is_current(request, authority, now):
        return (
            isinstance(authority, IndependentAuthority)
            and type(authority.auth_epoch) is int
            and authority.approval_reference == request.authority_ref
            and authority_failure(
                authority=authority, tenant_id=request.tenant_id, user_id=request.decided_by,
                role=Role.EXPERT_APPROVER, scope_ref=request.binding.scope_ref,
                auth_epoch=request.approver_epoch, as_of=now,
                forbidden_persons=frozenset({request.requester_id, request.subject_id}),
            ) is None
        )

    def _issue(self, request, actor, sid, headers, body, now):
        subject_key = (request.tenant_id, request.subject_id)
        if (
            actor.role is not Role.ORG_ADMIN or actor.user_id != request.requester_id
            or _scope((self._get_account(*subject_key) or {})) != request.binding.scope
        ):
            return self._deny("not_found", headers, actor, now)
        if request.subject_id == actor.user_id:
            return self._deny("separation_of_duties", headers, actor, now, request=request)
        if not self.sessions.has_fresh_step_up(sid):
            return self._deny("reauth_required", headers, actor, now)
        if _state(request, now) not in ("approved", "issued"):
            return self._deny("state_conflict", headers, actor, now, request=request)
        authority = self._current_approval(request)
        stepped_up = self.sessions.has_fresh_step_up(sid)
        now = self.clock()
        account = (self._get_account(*subject_key) or {})
        if _scope(account) != request.binding.scope:
            return self._deny("not_found", headers, actor, now)
        if not self._approval_is_current(request, authority, now):
            return self._deny("forbidden", headers, actor, now, request=request)
        if _state(request, now) not in ("approved", "issued"):
            return self._deny("state_conflict", headers, actor, now, request=request)
        if (_binding(account, now) != request.binding
                or account.get("institutional_delivery_approved") is not True):
            return self._deny("forbidden", headers, actor, now, request=request)
        if not stepped_up:
            return self._deny("reauth_required", headers, actor, now)

        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            return self._deny("malformed_request", headers, actor, now, request=request)
        request_digest = digest(
            self.digest_key, f"A-20/{request.receipt_id}".encode("ascii"), "sha256",
        )
        replay_key = (actor.tenant_id, actor.user_id, digest(
            self.digest_key, f"A-20/key/{key}".encode("ascii"), "sha256",
        ))
        replay = self._get_replay("issue", *replay_key)
        if replay is not None and (body is not None or not compare_digest(
            replay.request_digest, request_digest,
        )):
            return self._deny("idempotency_key_reused", headers, actor, now, request=request)
        if body is not None:
            return self._deny("validation_failed", headers, actor, now, request=request)
        if replay is not None:
            if (now >= replay.expires_at or replay.receipt_id != request.receipt_id
                    or request.state != "issued" or request.verifier is None
                    or request.verifier.consumed_at is not None or request.verifier.revoked_at is not None
                    or request.verifier.requester_epoch != actor.auth_epoch):
                return self._deny("state_conflict", headers, actor, now, request=request)
            event = self._event(request, actor, now, "user.recovery_issue_replayed",
                                AuditOutcome.PERMITTED)
            if not self._append(event):
                return _problem("unavailable", headers)
            return _json(
                200, _receipt(request, "issued"), **{"Idempotent-Replayed": "true"},
            )
        if request.state != "approved":
            return self._deny("state_conflict", headers, actor, now, request=request)
        previous = self._get_active("issued", *subject_key)
        authority = self._current_approval(request)
        account = self._get_account(*subject_key) or {}
        stepped_up = self.sessions.has_fresh_step_up(sid)
        now = self.clock()
        if _scope(account) != request.binding.scope:
            return self._deny("not_found", headers, actor, now)
        if (not self._approval_is_current(request, authority, now) or _binding(account, now) != request.binding
                or account.get("institutional_delivery_approved") is not True):
            return self._deny("forbidden", headers, actor, now, request=request)
        if not stepped_up:
            return self._deny("reauth_required", headers, actor, now)
        if (_state(request, now) != "approved"
                or (previous is not None and _state(previous, now) == "issued")):
            return self._deny("state_conflict", headers, actor, now, request=request)

        code = token_urlsafe(32)
        issued = replace(
            request, state="issued", version_tag=_etag(), audit_ref=str(uuid4()),
            verifier=RecoveryVerifier(
                digest=self._code_digest(request, code), issued_at=now,
                requester_epoch=actor.auth_epoch,
            ),
        )
        response = _json(201, {
            "receipt_id": issued.receipt_id, "code": code,
            "expires_at": issued.expires_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        })
        event = self._event(issued, actor, now, "user.recovery_issued", AuditOutcome.SUCCEEDED,
                            event_id=issued.audit_ref)
        if not self._append(event):
            return _problem("unavailable", headers)
        self._save_request(issued)
        self._save_replay("issue", *replay_key, Replay(request_digest, issued.receipt_id, issued.expires_at))
        return response

    def _code_digest(self, request, code):
        message = f"A-20/verifier/{request.tenant_id}/{request.receipt_id}/{code}"
        return digest(self.digest_key, message.encode("utf-8"), "sha256")

    def _revoke(self, request, actor, headers, body, now):
        if "if-match" not in headers:
            return self._deny("precondition_required", headers, actor, now, request=request)
        if headers["if-match"] != self._current_tag(request, now):
            return self._deny("precondition_failed", headers, actor, now, request=request)
        if _state(request, now) not in ("pending", "approved", "issued"):
            return self._deny("state_conflict", headers, actor, now, request=request)
        reason = (
            _reason(body["reason"], self.decision_reason_codes)
            if isinstance(body, dict) and set(body) == {"reason"} else None
        )
        if reason is None:
            return self._deny("validation_failed", headers, actor, now, request=request)

        verifier = request.verifier
        revoked = replace(
            request, state="revoked", version_tag=_etag(), audit_ref=str(uuid4()),
            revocation=reason,
            verifier=replace(verifier, revoked_at=now) if verifier is not None else None,
        )
        event = self._event(
            revoked, actor, now, "user.recovery_revoked", AuditOutcome.SUCCEEDED,
            reason=reason[0], event_id=revoked.audit_ref,
        )
        if not self._append(event):
            return _problem("unavailable", headers)
        self._save_request(revoked)
        return _json(200, _receipt(revoked, revoked.state), ETag=revoked.version_tag)

    def _redeem_denied(self, now):
        self._append(self._event(
            None, None, now, "user.recovery_denied", AuditOutcome.DENIED,
            reason="invalid_recovery_credentials",
        ))
        return _recovery_response(403)

    def _redemption_context(self, request, headers, body):
        authority = self._current_approval(request)
        requester_current = self.sessions.has_current_identity(
            request.tenant_id, request.requester_id, Role.ORG_ADMIN, request.verifier.requester_epoch,
        )
        now = self.clock()
        bound = self.recovery_proofs.resolve(headers, body["institutional_proof"], now)
        if (bound is None or not requester_current or _state(request, now) != "issued"
                or not self._approval_is_current(request, authority, now)):
            return None
        context, proof = bound
        if (_uuid(proof.get("tenant_id")) != request.tenant_id
                or proof.get("receipt_id") != request.receipt_id
                or proof["issued_at"] < request.verifier.issued_at
                or proof.get("subject_id") != request.subject_id
                or proof.get("scope_ref") != dict(request.binding.scope)
                or proof.get("purpose") != request.binding.action
                or type(proof.get("authority_epoch")) is not int
                or proof["authority_epoch"] != request.binding.auth_epoch):
            return None
        account = self._get_account(request.tenant_id, request.subject_id)
        if (type(account) is not dict or _binding(account, now) != request.binding
                or account.get("institutional_delivery_approved") is not True):
            return None
        return context, proof, account, now

    def _begin_redemption(self, tenant):
        self._lock_tenant(tenant)
        return True

    def _redeem(self, receipt_id, headers, body, query, now):
        # This process-local limit is shared across receipt IDs and credentials.
        cutoff = now - timedelta(minutes=1)
        while self.redemption_attempts and self.redemption_attempts[0] <= cutoff:
            self.redemption_attempts.popleft()
        if len(self.redemption_attempts) >= 60:
            return _recovery_response(429)
        self.redemption_attempts.append(now)

        if (headers is None or receipt_id is None or query
                or headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
                or self.recovery_proofs is None or not _redemption_body(body)):
            return self._redeem_denied(now)
        bound = self.recovery_proofs.resolve(headers, body["institutional_proof"], now)
        if bound is None:
            return self._redeem_denied(now)
        _, proof = bound
        tenant_id = _uuid(proof.get("tenant_id"))
        if tenant_id is None or proof.get("receipt_id") != receipt_id:
            return self._redeem_denied(now)
        if not self._begin_redemption(tenant_id):
            return self._redeem_denied(now)
        request = self._get_request(tenant_id, receipt_id)
        now = self.clock()
        if (request is None or _state(request, now) != "issued"
                or request.requester_id == request.subject_id):
            return self._redeem_denied(now)
        verifier = request.verifier
        if (
            verifier is None or verifier.consumed_at is not None or verifier.revoked_at is not None
            or not compare_digest(verifier.digest, self._code_digest(request, body["code"]))
        ):
            return self._redeem_denied(now)
        if self._redemption_context(request, headers, body) is None:
            return self._redeem_denied(self.clock())
        if self.hash_password is None:
            return _recovery_response(503)
        try:
            password_hash = self.hash_password(body["new_password"])
        except Exception:
            return _recovery_response(503)
        if not isinstance(password_hash, (str, bytes)) or not password_hash:
            return _recovery_response(503)
        if password_hash in (body["new_password"], body["new_password"].encode("utf-8")):
            return _recovery_response(503)

        publication = self._prepare_redemption(request)
        binding = self._redemption_context(request, headers, body)
        if binding is None:
            return self._redeem_denied(self.clock())
        context, proof, account, now = binding
        redeemed = replace(
            request, state="redeemed", version_tag=_etag(), audit_ref=str(uuid4()),
            verifier=replace(verifier, consumed_at=now),
        )
        updated_account = {
            **account, "password_hash": password_hash,
            "account_version": request.binding.account_version + 1,
            "auth_epoch": request.binding.auth_epoch + 1,
        }
        event = self._event(
            redeemed, None, now, "user.recovery_redeemed", AuditOutcome.SUCCEEDED,
            event_id=redeemed.audit_ref,
        )

        return self._publish_redemption(redeemed, updated_account, context, proof, event, now, publication)

    def _prepare_redemption(self, request):
        return None

    def _publish_redemption(self, redeemed, account, context, proof, event, now, publication):
        # The local ledger and SessionService locks keep consumers out during
        # publication. The sink must append once or raise before writing; on
        # failure all staged changes remain unpublished. SessionService checks
        # the new account epoch on every use, including pending MFA sessions.
        if not self._append(event):
            return _recovery_response(503)
        self.accounts[redeemed.tenant_id, redeemed.subject_id] = account
        self._save_request(redeemed)
        self.recovery_proofs.mark_consumed(context, proof, now)
        return _json(200, {"state": "redeemed"})


def create_recovery_handler(*, sessions, clock, accounts, current_authority,
                            decision_reason_codes, request_ttl, record_audit, rate_limit=None,
                            recovery_proofs=None, hash_password=None):
    """Build a decoded-request handler over the local recovery ledger.

    Account facts are keyed by (tenant UUID, subject UUID). An account supplies
    a typed scope and versions plus exactly one trusted lineage event.
    The optional shared session limiter returns retry seconds or None.
    For L2 redemption, the trusted fixture broker supplies a plain dict of
    pre-provisioned contexts for configured session origins and the host supplies
    a password hash callable.
    Session authentication and identity callbacks read the same accounts dict.
    """
    if not isinstance(request_ttl, timedelta) or request_ttl <= timedelta(0):
        raise ValueError("Recovery request TTL must be positive")
    if recovery_proofs is not None and (
        type(recovery_proofs) is not dict or type(accounts) is not dict
        or not callable(hash_password)
    ):
        raise ValueError("L2 redemption requires local proof and account stores and a password hasher")
    return _RecoveryHandler(
        sessions=sessions, clock=clock, accounts=accounts, current_authority=current_authority,
        decision_reason_codes=decision_reason_codes, request_ttl=request_ttl,
        record_audit=record_audit, rate_limit=rate_limit,
        recovery_proofs=recovery_proofs,
        hash_password=hash_password,
    )
