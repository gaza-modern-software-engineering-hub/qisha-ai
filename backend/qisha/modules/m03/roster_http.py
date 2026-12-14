"""Process-local L2 binding for W04-03 R-01 through R-07.

Group and trainee directories are server-owned synthetic fixtures. The caller
injects current M02 authorization and a synchronous audit sink that appends
once or raises before appending. The handler serializes local writes and audit
publication. Persistent storage must share the audit transaction.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from re import fullmatch
from secrets import token_bytes
from threading import Lock
from uuid import uuid4

from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .contracts import ROSTER_SCOPE_FIELDS, canonical_id, count_eligible_memberships, roster_scope_key
from .program_read_http import _cursor_signature, _headers, _parse_query, _read_cursor, _session_token


_GROUP = r"/api/v1/groups/([^/]+)/roster-versions"
_ROSTER = r"/api/v1/roster-versions/([^/]+)(?:(/freeze|/memberships)(?:/([^/]+))?)?"
_PUBLIC_SCOPE_FIELDS = ROSTER_SCOPE_FIELDS[1:-1]
_PROBLEMS = {
    "malformed_request": (400, "Invalid request", "طلب غير صالح"),
    "unauthenticated": (401, "Authentication required", "المصادقة مطلوبة"),
    "forbidden": (403, "Forbidden", "غير مسموح"),
    "csrf_rejected": (403, "Request verification failed", "تعذّر التحقق من الطلب"),
    "reauth_required": (403, "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "not_found": (404, "Not found", "غير موجود"),
    "method_not_allowed": (405, "Method not allowed", "الطريقة غير مسموحة"),
    "state_conflict": (409, "State conflict", "تعارض في الحالة"),
    "roster_frozen": (409, "Roster is frozen", "القائمة مثبّتة"),
    "precondition_failed": (412, "Precondition failed", "لم يتحقق الشرط المسبق"),
    "unsupported_media_type": (415, "JSON content required", "محتوى JSON مطلوب"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "field_not_permitted": (422, "Field not permitted", "الحقل غير مسموح"),
    "precondition_required": (428, "Precondition required", "الشرط المسبق مطلوب"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}


@dataclass(frozen=True)
class _Roster:
    id: str
    tenant_id: str
    scope: dict
    members: dict = field(default_factory=dict)
    version: int = 1
    frozen_at: datetime | None = None
    frozen_by: str | None = None

    @property
    def status(self):
        return "frozen" if self.frozen_at is not None else "draft"

    @property
    def etag(self):
        return f'"{self.id}:{self.version}"'

    def projection(self, meta, *, pseudonyms_only):
        result = {
            "id": self.id, "scope": dict(self.scope), "roster_version": 1,
            "version": self.version, "status": self.status,
            "frozen_at": self.frozen_at.isoformat() if self.frozen_at else None,
            "supersedes_id": None, "meta": meta,
        }
        if not pseudonyms_only:
            result["eligible_count"] = count_eligible_memberships(self.members.values())
        return result


def _problem(code, headers, meta, *, allow=None):
    status, english, arabic = _PROBLEMS[code]
    response = {"Content-Type": "application/problem+json", "Cache-Control": "no-store"}
    if allow is not None:
        response["Allow"] = allow
    return status, response, {
        "type": f"urn:qisha:problem:{code}", "code": code, "status": status,
        "title": english if headers.get("accept-language", "").lower().startswith("en") else arabic,
        "request_id": meta["request_id"],
    }


def _json(status, body, *, etag=None, replay=False):
    headers = {"Content-Type": "application/json", "Cache-Control": "no-store"}
    if etag is not None:
        headers["ETag"] = etag
    if replay:
        headers["Idempotent-Replayed"] = "true"
    return status, headers, body


class _RosterHandler:
    def __init__(self, *, access, groups, trainees, clock, record_audit, replay_ttl):
        if replay_ttl.total_seconds() <= 0:
            raise ValueError("Replay TTL must be positive")
        self._access = access
        self._groups = {key: dict(scope) for key, scope in groups.items()}
        self._trainees = dict(trainees)
        self._clock = clock
        self._audit = record_audit
        self._replay_ttl = replay_ttl
        self._lock = Lock()
        self._cursor_key = token_bytes(32)
        self._rosters = {}
        self._by_group = {}
        self._replays = {}

    def __call__(self, method, path, headers, body=None):
        meta = {"privacy_level": "L2", "synthetic": True, "request_id": str(uuid4())}
        headers = _headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", {}, meta)
        path, _, query = path.partition("?")
        group_route = fullmatch(_GROUP, path)
        roster_route = fullmatch(_ROSTER, path)
        if not (group_route or roster_route):
            return _problem("not_found", headers, meta)
        route = group_route or roster_route
        resource_id = canonical_id(route[1])
        if resource_id is None:
            return _problem("not_found", headers, meta)

        with self._lock, self._access.session_guard():
            actor, failure = self._access.authenticate(
                _session_token(headers.get("cookie", "")), headers, unsafe=method != "GET",
            )
            if failure:
                return _problem(failure, headers, meta)
            if group_route:
                return self._group(method, resource_id, query, body, headers, meta, actor)
            roster = self._rosters.get((actor.tenant_id, resource_id))
            if roster is None:
                return _problem("not_found", headers, meta)
            return self._version(method, roster, route[2], route[3], query, body, headers, meta, actor)

    def _group(self, method, group_id, query, body, headers, meta, actor):
        if method not in ("GET", "POST"):
            return _problem("method_not_allowed", headers, meta, allow="GET, POST")
        scope = self._groups.get((actor.tenant_id, group_id))
        if (scope is None or set(scope) != set(_PUBLIC_SCOPE_FIELDS)
                or scope["group_id"] != group_id
                or not all(canonical_id(value) for value in scope.values())):
            return _problem("not_found", headers, meta)
        key = (actor.tenant_id, group_id)
        roster = self._rosters.get((actor.tenant_id, self._by_group.get(key)))
        now = self._clock()
        failure = self._access.permit(
            actor, scope=scope, resource_id=group_id, state="draft",
            action="R" if method == "GET" else "C", now=now,
        )
        if failure:
            return _problem(failure, headers, meta)
        if query:
            return _problem("malformed_request", headers, meta)
        if method == "GET":
            data = [] if roster is None else [
                roster.projection(meta, pseudonyms_only=self._access.pseudonyms_only(actor))
            ]
            return _json(200, {"data": data, "page": {"has_more": False}, "meta": meta})

        if body != {} or not isinstance(body, Mapping):
            return self._deny("field_not_permitted" if isinstance(body, Mapping) else "validation_failed",
                              actor, now, "C", headers, meta)
        if not self._json_content(headers):
            return _problem("unsupported_media_type", headers, meta)
        idem = canonical_id(headers.get("idempotency-key"))
        if idem is None:
            return _problem("validation_failed", headers, meta)
        replay_key = (*key, actor.user_id, actor.auth_epoch, idem)
        self._replays = {binding: value for binding, value in self._replays.items() if value[1] > now}
        if roster is not None:
            replay = self._replays.get(replay_key)
            if replay is not None and replay[0] == roster.id:
                return _json(201, roster.projection(meta, pseudonyms_only=False), replay=True)
            return self._deny("state_conflict", actor, now, "C", headers, meta)
        roster = _Roster(str(uuid4()), actor.tenant_id, scope)
        if not self._event("roster.draft_created", actor, now, "C", roster=roster):
            return _problem("unavailable", headers, meta)
        self._rosters[actor.tenant_id, roster.id] = roster
        self._by_group[key] = roster.id
        self._replays[replay_key] = (roster.id, now + self._replay_ttl)
        return _json(201, roster.projection(meta, pseudonyms_only=False))

    def _version(self, method, roster, suffix, member_id, query, body, headers, meta, actor):
        if suffix == "/freeze" and member_id is not None:
            return _problem("not_found", headers, meta)
        if member_id is not None and canonical_id(member_id) is None:
            return _problem("not_found", headers, meta)
        if member_id is not None:
            methods = {"PUT": "U", "DELETE": "U"}
        elif suffix == "/freeze":
            methods = {"POST": "A"}
        else:
            methods = {"GET": "R"}
        action = methods.get(method)
        if action is None:
            return _problem("method_not_allowed", headers, meta, allow=", ".join(methods))
        now = self._clock()
        failure = self._access.permit(
            actor, scope=roster.scope, resource_id=roster.id, state=roster.status,
            action=action, now=now,
        )
        if failure:
            return _problem(failure, headers, meta)
        pseudonyms_only = self._access.pseudonyms_only(actor)
        if method == "GET" and suffix == "/memberships":
            return self._memberships(roster, actor, pseudonyms_only, query, headers, meta)
        if query:
            return _problem("malformed_request", headers, meta)
        if method == "GET":
            return _json(200, roster.projection(meta, pseudonyms_only=pseudonyms_only), etag=roster.etag)

        failure = self._write_precondition(roster, headers)
        if failure:
            return self._deny(failure, actor, now, action, headers, meta)
        if method != "DELETE" and not self._json_content(headers):
            return _problem("unsupported_media_type", headers, meta)
        if action == "A":
            return self._freeze(roster, body, headers, meta, actor, now)
        return self._change_member(method, roster, member_id, body, headers, meta, actor, now)

    @staticmethod
    def _json_content(headers):
        return headers.get("content-type", "").split(";", 1)[0].strip().lower() == "application/json"

    @staticmethod
    def _write_precondition(roster, headers):
        if "if-match" not in headers:
            return "precondition_required"
        if headers["if-match"] != roster.etag:
            return "precondition_failed"
        if roster.status != "draft":
            return "roster_frozen"

    def _memberships(self, roster, actor, pseudonyms_only, query, headers, meta):
        binding = (actor.tenant_id, actor.user_id, actor.active_role.value, roster.id, roster.version)
        try:
            limit, _, cursor = _parse_query(query, {"limit", "cursor"})
            after = _read_cursor(self._cursor_key, binding, cursor) if cursor is not None else ""
        except (KeyError, ValueError):
            return _problem("malformed_request", headers, meta)
        keys = sorted(key for key in roster.members if key > after)[:limit + 1]
        has_more = len(keys) > limit
        keys = keys[:limit]
        rows = [self._member_projection(roster.members[key], pseudonyms_only) for key in keys]
        next_cursor = None
        if has_more:
            last_id = keys[-1].replace("-", "")
            next_cursor = f"{last_id}.{_cursor_signature(self._cursor_key, binding, last_id)}"
        return _json(200, {"data": rows, "page": {"has_more": has_more, "next_cursor": next_cursor},
                           "meta": meta})

    @staticmethod
    def _member_projection(member, pseudonyms_only):
        if pseudonyms_only:
            return {"trainee_pseudo_id": member["trainee_pseudo_id"]}
        return dict(member)

    def _change_member(self, method, roster, member_id, body, headers, meta, actor, now):
        members = dict(roster.members)
        if method == "DELETE":
            if body is not None:
                return self._deny("validation_failed", actor, now, "U", headers, meta)
            if members.pop(member_id, None) is None:
                return _problem("not_found", headers, meta)
        else:
            allowed = {"trainee_in_program_id", "eligible"}
            if isinstance(body, Mapping) and body.keys() - allowed:
                return self._deny("field_not_permitted", actor, now, "U", headers, meta)
            if (not isinstance(body, Mapping) or set(body) != allowed
                    or not canonical_id(body["trainee_in_program_id"])
                    or type(body["eligible"]) is not bool):
                return self._deny("validation_failed", actor, now, "U", headers, meta)
            trainee = body["trainee_in_program_id"]
            pseudo = self._trainees.get((actor.tenant_id, roster.scope["program_id"], trainee))
            if not isinstance(pseudo, str) or not pseudo:
                return self._deny("validation_failed", actor, now, "U", headers, meta)
            if any(row["trainee_in_program_id"] == trainee and key != member_id
                   for key, row in members.items()):
                return self._deny("validation_failed", actor, now, "U", headers, meta)
            existing = members.get(member_id)
            if existing is not None and existing["trainee_in_program_id"] != trainee:
                return self._deny("validation_failed", actor, now, "U", headers, meta)
            members[member_id] = {
                "membership_id": member_id, "trainee_in_program_id": trainee,
                "trainee_pseudo_id": pseudo, "eligible": body["eligible"],
            }
        updated = replace(roster, version=roster.version + 1, members=members)
        if not self._event("roster.membership_changed", actor, now, "U", roster=updated):
            return _problem("unavailable", headers, meta)
        self._rosters[actor.tenant_id, roster.id] = updated
        if method == "DELETE":
            return 204, {"Cache-Control": "no-store"}, None
        return _json(200, self._member_projection(members[member_id], False))

    def _freeze(self, roster, body, headers, meta, actor, now):
        # The local L2 catalogue has one freeze code and no justification note store.
        if body != {"reason": {"code": "roster_confirmed"}}:
            return self._deny("validation_failed", actor, now, "A", headers, meta)
        if not count_eligible_memberships(roster.members.values()):
            return self._deny("validation_failed", actor, now, "A", headers, meta)
        frozen = replace(roster, version=roster.version + 1, frozen_at=now, frozen_by=actor.user_id)
        if not self._event("roster.frozen", actor, now, "A", roster=frozen, reason="roster_confirmed"):
            return _problem("unavailable", headers, meta)
        self._rosters[actor.tenant_id, roster.id] = frozen
        return _json(200, frozen.projection(meta, pseudonyms_only=False), etag=frozen.etag)

    def _deny(self, code, actor, now, action, headers, meta):
        if not self._event("roster.write_denied", actor, now, action, reason=code):
            code = "unavailable"
        return _problem(code, headers, meta)

    def _event(self, kind, actor, now, action, *, roster=None, reason=None):
        try:
            return self._audit(AuditEvent(
                event_id=str(uuid4()), occurred_at=now, event_type=kind,
                tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.active_role.value,
                resource_type="R05", resource_id=roster.id if roster else None, action=action,
                outcome=AuditOutcome.SUCCEEDED if roster else AuditOutcome.DENIED,
                reason_code=reason, policy_version=self._access.policy_version, reference=None,
                before_reference=None,
                after_reference=f"{roster.id}:{roster.version}" if roster else None, coi_result=None,
            )) is not False
        except Exception:
            return False

    def roster_snapshot(self, scope):
        """Return the frozen snapshot for a server-authorized measurement scope."""
        key = roster_scope_key(scope)
        if key is None:
            return None
        tenant_id, program_id, cohort_id, group_id, roster_id = key
        with self._lock:
            roster = self._rosters.get((tenant_id, roster_id))
            expected = dict(zip(_PUBLIC_SCOPE_FIELDS, (program_id, cohort_id, group_id)))
            if roster is None or roster.status != "frozen" or roster.scope != expected:
                return None
            return {
                "scope": dict(zip(ROSTER_SCOPE_FIELDS, key)), "status": roster.status,
                "memberships": tuple(
                    {"trainee_in_program_id": member["trainee_in_program_id"], "eligible": member["eligible"]}
                    for member in roster.members.values()
                ),
            }


def create_roster_handler(*, access, groups, trainees, record_audit, replay_ttl,
                          clock=lambda: datetime.now(timezone.utc)):
    """Compose a scoped synthetic L2 roster with server-owned fixture directories."""
    return _RosterHandler(access=access, groups=groups, trainees=trainees, clock=clock,
                          record_audit=record_audit, replay_ttl=replay_ttl)
