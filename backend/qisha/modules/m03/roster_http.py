"""L2 HTTP binding for W04-03 R-01 through R-07."""

from collections.abc import Mapping
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hmac import compare_digest
from re import fullmatch
from secrets import token_bytes
from threading import Lock
from uuid import uuid4

from qisha.modules.m02.ports import RosterAuthorityUnavailable
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .contracts import ROSTER_SCOPE_FIELDS, canonical_id, count_eligible_memberships, roster_scope_key
from .program_read_http import _cursor_signature, _headers, _parse_query, _session_token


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
            "frozen_at": self.frozen_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if self.frozen_at else None,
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


class _StorageUnavailable(Exception):
    """The local roster operation could not be committed safely."""


class _PublicationDenied(Exception):
    def __init__(self, code, *, audit_action=None):
        super().__init__(code)
        self.code = code
        self.audit_action = audit_action


class _MemoryRosterStore:
    def __init__(self, groups, trainees, record_audit):
        self._groups = {key: dict(scope) for key, scope in groups.items()}
        self._trainees = dict(trainees)
        self._audit = record_audit
        self._lock = Lock()
        self._rosters = {}
        self._by_group = {}
        self._replays = {}

    @contextmanager
    def open(self, actor, *, write):
        with self._lock:
            yield self

    def authorize_publication(self, check):
        check(lambda: None)

    def group(self, tenant, group_id, *, for_write):
        return self._groups.get((tenant, group_id))

    def group_roster(self, tenant, group):
        return self._rosters.get((tenant, self._by_group.get((tenant, group))))

    def roster(self, tenant, roster_id, *, for_write=False):
        return self._rosters.get((tenant, roster_id))

    def pseudonym(self, tenant, program_id, trainee):
        return self._trainees.get((tenant, program_id, trainee))

    def replay(self, key, now):
        self._replays = {binding: entry for binding, entry in self._replays.items() if entry[1] > now}
        entry = self._replays.get(key)
        return entry[0] if entry else None

    def receipt_current(self, key, now, roster_id):
        return self.replay(key, now) == roster_id

    def append(self, event):
        try:
            if self._audit(event) is not False:
                return
        except CancelledError:
            raise
        except Exception:
            pass
        raise _StorageUnavailable

    def publish(self, roster, event, *, previous=None, replay=None):
        self.append(event)
        self._rosters[roster.tenant_id, roster.id] = roster
        if previous is None:
            self._by_group[roster.tenant_id, roster.scope["group_id"]] = roster.id
            key, expiry = replay
            self._replays[key] = (roster.id, expiry)


class _RosterHandler:
    def __init__(self, *, access, store, clock, replay_ttl, cursor_key=None):
        if replay_ttl.total_seconds() <= 0:
            raise ValueError("Replay TTL must be positive")
        self._access = access
        self._store = store
        self._clock = clock
        self._replay_ttl = replay_ttl
        self._cursor_key = cursor_key or token_bytes(32)

    def __call__(self, method, path, headers, body=None):
        meta = {"privacy_level": "L2", "synthetic": True, "request_id": str(uuid4()),
                "policy_version": self._access.policy_version}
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

        unsafe = method not in ("GET", "HEAD", "OPTIONS")
        with self._access.session_guard():
            try:
                actor, failure = self._access.authenticate(
                    _session_token(headers.get("cookie", "")), headers, unsafe=unsafe,
                )
                if failure:
                    return _problem(failure, headers, meta)
                # Publish the HTTP response only after the store transaction commits.
                with self._store.open(actor, write=unsafe) as store:
                    if group_route:
                        return self._group(store, method, resource_id, query, body, headers, meta, actor)
                    roster = store.roster(actor.tenant_id, resource_id, for_write=unsafe)
                    if roster is None:
                        return _problem("not_found", headers, meta)
                    return self._version(store, method, roster, route[2], route[3], query, body,
                                         headers, meta, actor)
            except _PublicationDenied as error:
                if error.audit_action is None:
                    return _problem(error.code, headers, meta)
                try:
                    # The provisional success and effect are already rolled back.
                    with self._store.open(actor, write=True) as store:
                        return self._deny(store, error.code, actor, self._clock(),
                                          error.audit_action, headers, meta)
                except (_PublicationDenied, _StorageUnavailable):
                    return _problem("unavailable", headers, meta)
            except (_StorageUnavailable, RosterAuthorityUnavailable):
                return _problem("unavailable", headers, meta)

    def _group(self, store, method, group_id, query, body, headers, meta, actor):
        scope = store.group(actor.tenant_id, group_id, for_write=method == "POST")
        if (scope is None or set(scope) != set(_PUBLIC_SCOPE_FIELDS)
                or scope["group_id"] != group_id
                or not all(canonical_id(value) for value in scope.values())):
            return _problem("not_found", headers, meta)
        key = (actor.tenant_id, group_id)
        now = self._clock()
        visibility = self._access.permit(
            actor, scope=scope, resource_id=group_id, state="draft", action="R", now=now,
        )
        if visibility:
            return _problem("unavailable" if visibility == "unavailable" else "not_found", headers, meta)
        if method not in ("GET", "POST"):
            return _problem("method_not_allowed", headers, meta, allow="GET, POST")
        if method == "POST":
            failure = self._access.permit(
                actor, scope=scope, resource_id=group_id, state="draft", action="C", now=now,
            )
            if failure:
                return _problem(failure, headers, meta)
        try:
            # Batch 1 has at most one version, so no continuation cursor exists.
            _parse_query(query, {"limit"} if method == "GET" else set())
        except (KeyError, ValueError):
            return _problem("malformed_request", headers, meta)
        roster = store.group_roster(*key)
        if method == "GET":
            self._guard_publication(store, actor, scope, group_id, "draft", "R")
            data = [] if roster is None else [
                roster.projection(meta, pseudonyms_only=self._access.pseudonyms_only(actor))
            ]
            return _json(200, {"data": data, "page": {"has_more": False, "next_cursor": None}, "meta": meta})

        if not self._json_content(headers):
            return _problem("unsupported_media_type", headers, meta)
        if body != {} or not isinstance(body, Mapping):
            return self._deny(store, "field_not_permitted" if isinstance(body, Mapping) else "validation_failed",
                              actor, now, "C", headers, meta)
        idem = canonical_id(headers.get("idempotency-key"))
        if idem is None:
            return _problem("validation_failed", headers, meta)
        replay_key = (*key, actor.user_id, actor.auth_epoch, idem)
        now = self._clock()
        if roster is not None:
            if store.replay(replay_key, now) == roster.id:
                self._guard_publication(
                    store, actor, scope, group_id, "draft", "C",
                    replay_is_current=lambda: store.receipt_current(replay_key, self._clock(), roster.id),
                )
                store.append(self._event("roster.replayed", actor, now, "R", roster=roster,
                                         request_id=meta["request_id"]))
                return _json(201, roster.projection(meta, pseudonyms_only=False), etag=roster.etag, replay=True)
            return self._deny(store, "state_conflict", actor, now, "C", headers, meta)
        self._guard_publication(store, actor, scope, group_id, "draft", "C")
        roster = _Roster(str(uuid4()), actor.tenant_id, scope)
        event = self._event("roster.draft_created", actor, now, "C", roster=roster,
                            request_id=meta["request_id"])
        store.publish(roster, event, replay=(replay_key, now + self._replay_ttl))
        return _json(201, roster.projection(meta, pseudonyms_only=False), etag=roster.etag)

    def _version(self, store, method, roster, suffix, member_id, query, body, headers, meta, actor):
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
        now = self._clock()
        visibility = self._access.permit(
            actor, scope=roster.scope, resource_id=roster.id, state=roster.status,
            action="R", now=now,
        )
        if visibility:
            return _problem("unavailable" if visibility == "unavailable" else "not_found", headers, meta)
        if action is None:
            return _problem("method_not_allowed", headers, meta, allow=", ".join(methods))
        if action != "R":
            failure = self._access.permit(
                actor, scope=roster.scope, resource_id=roster.id, state=roster.status,
                action=action, now=now,
            )
            if failure:
                return _problem(failure, headers, meta)
        pseudonyms_only = self._access.pseudonyms_only(actor)
        if method == "GET":
            self._guard_publication(store, actor, roster.scope, roster.id, roster.status, "R")
        if method == "GET" and suffix == "/memberships":
            return self._memberships(roster, actor, pseudonyms_only, query, headers, meta)
        if query:
            return _problem("malformed_request", headers, meta)
        if method == "GET":
            return _json(200, roster.projection(meta, pseudonyms_only=pseudonyms_only), etag=roster.etag)

        failure = self._write_precondition(roster, headers)
        if failure:
            return self._deny(store, failure, actor, now, action, headers, meta)
        if method != "DELETE" and not self._json_content(headers):
            return _problem("unsupported_media_type", headers, meta)
        self._guard_publication(store, actor, roster.scope, roster.id, roster.status, action)
        if action == "A":
            return self._freeze(store, roster, body, headers, meta, actor, now)
        return self._change_member(store, method, roster, member_id, body, headers, meta, actor, now)

    def _guard_publication(self, store, actor, scope, resource_id, state, action, *, replay_is_current=None):
        def check(verify_binding):
            failure = self._access.publication_failure(
                actor, scope=scope, resource_id=resource_id, state=state, action=action, clock=self._clock,
                verify_binding=verify_binding,
            )
            if failure is None and replay_is_current is not None and not replay_is_current():
                failure = "state_conflict"
            if failure is not None:
                if failure in ("unauthenticated", "unavailable"):
                    raise _PublicationDenied(failure)
                if action == "R":
                    raise _PublicationDenied("not_found")
                raise _PublicationDenied(failure, audit_action=action)

        store.authorize_publication(check)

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
        binding = (actor.tenant_id, actor.user_id, actor.session_id, actor.active_role.value,
                   actor.auth_epoch, roster.id, roster.version)
        try:
            limit, _, cursor = _parse_query(query, {"limit", "cursor"})
            after = ""
            if cursor is not None:
                if fullmatch(r"[0-9a-f]{64}", cursor) is None:
                    raise ValueError
                after = next((key for key in roster.members if compare_digest(
                    cursor, _cursor_signature(self._cursor_key, binding, key),
                )), None)
                if after is None:
                    raise ValueError
        except (KeyError, ValueError):
            return _problem("malformed_request", headers, meta)
        keys = sorted(key for key in roster.members if key > after)[:limit + 1]
        has_more = len(keys) > limit
        keys = keys[:limit]
        rows = [self._member_projection(roster.members[key], pseudonyms_only) for key in keys]
        next_cursor = None
        if has_more:
            next_cursor = _cursor_signature(self._cursor_key, binding, keys[-1])
        return _json(200, {"data": rows, "page": {"has_more": has_more, "next_cursor": next_cursor},
                           "meta": meta})

    @staticmethod
    def _member_projection(member, pseudonyms_only):
        if pseudonyms_only:
            return {"trainee_pseudo_id": member["trainee_pseudo_id"]}
        projection = {
            "membership_id": member["membership_id"],
            "trainee_pseudo_id": member["trainee_pseudo_id"],
            "eligible": member["eligible"],
        }
        if "trainee_in_program_id" in member:
            projection["trainee_in_program_id"] = member["trainee_in_program_id"]
        return projection

    def _change_member(self, store, method, roster, member_id, body, headers, meta, actor, now):
        members = dict(roster.members)
        if method == "DELETE":
            if body is not None:
                return self._deny(store, "validation_failed", actor, now, "U", headers, meta)
            if members.pop(member_id, None) is None:
                return _problem("not_found", headers, meta)
        else:
            allowed = {"trainee_in_program_id", "eligible"}
            if isinstance(body, Mapping) and body.keys() - allowed:
                return self._deny(store, "field_not_permitted", actor, now, "U", headers, meta)
            if (not isinstance(body, Mapping) or set(body) != allowed
                    or not canonical_id(body["trainee_in_program_id"])
                    or type(body["eligible"]) is not bool):
                return self._deny(store, "validation_failed", actor, now, "U", headers, meta)
            trainee = body["trainee_in_program_id"]
            pseudo = store.pseudonym(actor.tenant_id, roster.scope["program_id"], trainee)
            if not isinstance(pseudo, str) or not pseudo:
                return self._deny(store, "validation_failed", actor, now, "U", headers, meta)
            if any(row["trainee_in_program_id"] == trainee and key != member_id
                   for key, row in members.items()):
                return self._deny(store, "validation_failed", actor, now, "U", headers, meta)
            existing = members.get(member_id)
            if existing is not None and existing["trainee_in_program_id"] != trainee:
                return self._deny(store, "validation_failed", actor, now, "U", headers, meta)
            members[member_id] = {
                "membership_id": member_id, "trainee_in_program_id": trainee,
                "trainee_pseudo_id": pseudo, "eligible": body["eligible"],
            }
        updated = replace(roster, version=roster.version + 1, members=members)
        event = self._event("roster.membership_changed", actor, now, "U", roster=updated,
                            request_id=meta["request_id"], previous=roster)
        store.publish(updated, event, previous=roster)
        if method == "DELETE":
            return 204, {"Cache-Control": "no-store"}, None
        return _json(200, self._member_projection(members[member_id], False), etag=updated.etag)

    def _freeze(self, store, roster, body, headers, meta, actor, now):
        # The local L2 catalogue has one freeze code and no justification note store.
        if body != {"reason": {"code": "roster_confirmed"}}:
            return self._deny(store, "validation_failed", actor, now, "A", headers, meta)
        if not count_eligible_memberships(roster.members.values()):
            return self._deny(store, "validation_failed", actor, now, "A", headers, meta)
        now = self._clock()
        frozen = replace(roster, version=roster.version + 1, frozen_at=now, frozen_by=actor.user_id)
        event = self._event("roster.frozen", actor, now, "A", roster=frozen, reason="roster_confirmed",
                            request_id=meta["request_id"], previous=roster)
        store.publish(frozen, event, previous=roster)
        return _json(200, frozen.projection(meta, pseudonyms_only=False), etag=frozen.etag)

    def _deny(self, store, code, actor, now, action, headers, meta):
        store.append(self._event("roster.write_denied", actor, now, action,
                                 reason=code, request_id=meta["request_id"]))
        return _problem(code, headers, meta)

    def _event(self, kind, actor, now, action, *, request_id, roster=None, reason=None, previous=None):
        return AuditEvent(
            event_id=str(uuid4()), occurred_at=now, event_type=kind,
            tenant_id=actor.tenant_id, actor_id=actor.user_id, actor_role=actor.active_role.value,
            resource_type="R05", resource_id=roster.id if roster else None, action=action,
            outcome=AuditOutcome.SUCCEEDED if roster else AuditOutcome.DENIED,
            reason_code=reason, policy_version=self._access.policy_version, reference=request_id,
            before_reference=f"{previous.id}:{previous.version}" if previous else None,
            after_reference=f"{roster.id}:{roster.version}" if roster and action != "R" else None,
            coi_result=None,
        )

    def roster_snapshot(self, scope, *, actor=None, import_memberships=False):
        """Return the frozen snapshot for a server-authorized measurement scope."""
        key = roster_scope_key(scope)
        if key is None or (import_memberships and actor is None):
            return None
        tenant_id, program_id, cohort_id, group_id, roster_id = key
        if actor is not None and actor.tenant_id != tenant_id:
            return None
        try:
            with self._access.session_guard(), self._store.open(actor, write=False) as store:
                roster = store.roster(tenant_id, roster_id)
                expected = dict(zip(_PUBLIC_SCOPE_FIELDS, (program_id, cohort_id, group_id)))
                if roster is None or roster.status != "frozen" or roster.scope != expected:
                    return None
                if actor is not None and (self._access.pseudonyms_only(actor) or self._access.permit(
                    actor, scope=expected, resource_id=roster_id, state=roster.status,
                    action="R", now=self._clock(),
                )):
                    return None
                if actor is not None:
                    self._guard_publication(store, actor, expected, roster_id, roster.status, "R")
                return {
                    "scope": dict(zip(ROSTER_SCOPE_FIELDS, key)), "status": roster.status,
                    "memberships": tuple(
                        dict({"trainee_in_program_id": member["trainee_in_program_id"], "eligible": member["eligible"]},
                             **({"trainee_pseudo_id": member["trainee_pseudo_id"]} if import_memberships else {}))
                        for member in roster.members.values()
                    ),
                }
        except (_PublicationDenied, _StorageUnavailable):
            return None


def create_roster_handler(*, access, groups, trainees, record_audit, replay_ttl,
                          clock=lambda: datetime.now(timezone.utc)):
    """Compose a scoped synthetic L2 roster with server-owned fixture directories."""
    store = _MemoryRosterStore(groups, trainees, record_audit)
    return _RosterHandler(access=access, store=store, clock=clock, replay_ttl=replay_ttl)
