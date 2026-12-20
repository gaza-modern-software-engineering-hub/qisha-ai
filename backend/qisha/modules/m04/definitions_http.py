"""Local L2 HTTP binding for W04-03 section 7.6 skill definitions (D-02 through D-06)."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from re import fullmatch
from threading import Lock
from uuid import uuid4

from qisha.modules.m02.ports import create_skill_definition_access
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .skill_definition import (
    Rejected, Skill, canonical, fingerprint, identifier, scope_json,
    validate_create_payload, validate_decision_payload, validate_patch_payload,
)


_COLLECTION = r"/api/v1/definitions/skills"
_ITEM = r"/api/v1/definitions/skills/([^/]+)(?:/(submit|approve))?"
_PROBLEMS = {
    "malformed_request": (400, "Invalid request", "طلب غير صالح"),
    "unauthenticated": (401, "Authentication required", "المصادقة مطلوبة"),
    "forbidden": (403, "Forbidden", "غير مسموح"),
    "csrf_rejected": (403, "Request verification failed", "تعذّر التحقق من الطلب"),
    "reauth_required": (403, "Reauthentication required", "إعادة المصادقة مطلوبة"),
    "separation_of_duties": (403, "Alternative reviewer required", "يتطلّب مراجعًا بديلًا"),
    "not_found": (404, "Not found", "غير موجود"),
    "method_not_allowed": (405, "Method not allowed", "الطريقة غير مسموحة"),
    "state_conflict": (409, "State conflict", "تعارض في الحالة"),
    "definition_immutable": (409, "Approved definition is immutable", "التعريف المعتمد غير قابل للتعديل"),
    "idempotency_key_reused": (409, "Idempotency key reused", "أُعيد استخدام مفتاح التكرار"),
    "precondition_failed": (412, "Precondition failed", "لم يتحقق الشرط المسبق"),
    "unsupported_media_type": (415, "JSON content required", "محتوى JSON مطلوب"),
    "validation_failed": (422, "Validation failed", "لم يجتز الطلب التحقق"),
    "field_not_permitted": (422, "Field not permitted", "الحقل غير مسموح"),
    "precondition_required": (428, "Precondition required", "الشرط المسبق مطلوب"),
    "unavailable": (503, "Service unavailable", "الخدمة غير متاحة"),
}


class _StoreUnavailable(Exception):
    pass


class _StoreForbidden(Exception):
    pass


class _DenialAuditUnavailable(_StoreUnavailable):
    pass


def _problem(code, headers, request_id, *, allow=None, errors=()):
    status, english, arabic = _PROBLEMS[code]
    language = headers.get("accept-language", "").strip().lower()
    response_headers = {"Content-Type": "application/problem+json", "Cache-Control": "no-store"}
    if allow is not None:
        response_headers["Allow"] = allow
    body = {
        "type": f"urn:qisha:problem:{code}",
        "title": english if language.startswith("en") else arabic,
        "status": status,
        "code": code,
        "request_id": request_id,
    }
    if errors:
        body["errors"] = list(errors)
    return status, response_headers, body


def _json(status, body, *, etag=None, replay=False):
    headers = {"Content-Type": "application/json", "Cache-Control": "no-store"}
    if etag is not None:
        headers["ETag"] = etag
    if replay:
        headers["Idempotent-Replayed"] = "true"
    return status, headers, body


def _json_content(headers):
    return headers.get("content-type", "").split(";", 1)[0].strip().lower() == "application/json"


def _validate_scopes(scopes):
    validated = set()
    for entry in scopes:
        if not isinstance(entry, tuple) or len(entry) != 4:
            raise ValueError("Each definition scope must be a 4-tuple")
        tenant_id, program_id, cohort_id, group_id = entry
        if not identifier(tenant_id) or not identifier(program_id):
            raise ValueError("Scope tenant_id and program_id must be valid UUIDs")
        if cohort_id is not None and not identifier(cohort_id):
            raise ValueError("Scope cohort_id must be a valid UUID or None")
        if group_id is not None and (cohort_id is None or not identifier(group_id)):
            raise ValueError("Scope group_id requires a valid cohort_id and UUID")
        validated.add(entry)
    return frozenset(validated)


class _MemoryDefinitionStore:
    def __init__(self, reason_codes):
        self.skills = {}
        self.natural_keys = set()
        self.replays = {}
        self.justifications = {}
        self.reason_codes = frozenset(reason_codes)

    def reason_allowed(self, status, code):
        if not any(operation == status for operation, _ in self.reason_codes):
            raise _StoreUnavailable
        return (status, code) in self.reason_codes

    @contextmanager
    def request(self, actor):
        yield

    def get(self, tenant_id, skill_id):
        return self.skills.get((tenant_id, skill_id))

    def replay(self, key, now):
        receipt = self.replays.get(key)
        if receipt is None:
            return None
        digest, resource_id, expires_at = receipt
        return digest, resource_id, expires_at <= now

    def has_natural_key(self, key):
        return key in self.natural_keys

    def create(self, skill, natural_key, replay_key, request_digest, expires_at, event, append_audit):
        if natural_key in self.natural_keys:
            return "conflict"
        if not append_audit(event):
            return "unavailable"
        self.skills[(skill.tenant_id, skill.id)] = skill
        self.natural_keys.add(natural_key)
        self.replays[replay_key] = (request_digest, skill.id, expires_at)
        return "saved"

    def update(self, previous, updated, event, append_audit, *, reason_note):
        current = self.get(previous.tenant_id, previous.id)
        if current is None or current.version != previous.version:
            return "conflict"
        if not append_audit(event):
            return "unavailable"
        if event.justification_ref is not None:
            self.justifications[(updated.tenant_id, event.justification_ref)] = reason_note
        self.skills[(updated.tenant_id, updated.id)] = updated
        return "saved"


class _DefinitionsHandler:
    def __init__(self, *, access, scopes, clock, record_audit, replay_ttl, store=None, reason_codes=()):
        if replay_ttl.total_seconds() <= 0:
            raise ValueError("Replay TTL must be positive")
        if not callable(clock) or not callable(record_audit):
            raise ValueError("Clock and audit recorder must be callable")
        self._access = access
        self._scopes = _validate_scopes(scopes)
        self._clock = clock
        self._record_audit = record_audit
        self._replay_ttl = replay_ttl
        self._lock = Lock()
        self._store = store if store is not None else _MemoryDefinitionStore(reason_codes)

    def __call__(self, method, path, headers, body=None):
        request_id = str(uuid4())
        headers = self._access.normalize_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", {}, request_id)
        route, _, query = path.partition("?")
        collection = route == _COLLECTION
        item = None if collection else fullmatch(_ITEM, route)
        if not collection and item is None:
            return _problem("not_found", headers, request_id)
        resource_id = None
        subpath = None
        if item is not None:
            resource_id = identifier(item[1])
            if resource_id is None:
                return _problem("not_found", headers, request_id)
            subpath = item[2]

        write = method not in ("GET", "HEAD")
        response = None
        try:
            with self._access.session(headers, write=write) as (actor, auth_failure):
                if auth_failure == "csrf_rejected" and actor is not None:
                    action = "C" if collection else "A" if subpath == "approve" else "U"
                    response = self._deny(
                        auth_failure, actor, self._clock(), action, headers, request_id,
                    )
                elif auth_failure:
                    return _problem(auth_failure, headers, request_id)
                else:
                    with self._store.request(actor):
                        if collection:
                            response = self._handle_collection(
                                method, query, headers, body, actor, request_id,
                            )
                        else:
                            response = self._handle_item(
                                method, resource_id, subpath, query, headers, body, actor, request_id,
                            )
            return response
        except _StoreForbidden:
            return _problem("forbidden", headers, request_id)
        except _DenialAuditUnavailable:
            # A sink outage must not distinguish hidden resources from absent ones.
            if response is not None and response[0] == 404:
                return response
            return _problem("unavailable", headers, request_id)
        except _StoreUnavailable:
            return _problem("unavailable", headers, request_id)

    def _append_audit(self, event):
        return self._record_audit(event) is not False

    def _record_write(self, event, actor, skill, action):
        if not self._append_audit(event):
            return False
        self._check_publication(actor, skill, action)
        return True

    def _check_publication(self, actor, skill, action, *, after_approval=False):
        if self._access.publication_failure(
            actor, scope=skill.scope, definition_id=skill.id, state=skill.status,
            drafter=skill.drafted_by, action=action, now=self._clock(),
            after_approval=after_approval,
        ):
            raise _StoreForbidden

    def _event(
        self, kind, actor, now, action, *, request_id, skill=None,
        reason=None, previous=None, coi_result=None, has_justification=False,
    ):
        event_id = str(uuid4())
        return AuditEvent(
            event_id=event_id,
            occurred_at=now,
            event_type=kind,
            tenant_id=actor.tenant_id,
            actor_id=actor.user_id,
            actor_role=actor.active_role.value,
            resource_type="R07",
            resource_id=skill.id if skill else None,
            action=action,
            outcome=(
                AuditOutcome.DENIED if kind == "definition.write_denied"
                else AuditOutcome.SUCCEEDED
            ),
            reason_code=reason,
            policy_version=self._access.policy_version,
            reference=request_id,
            before_reference=f"{previous.id}:{previous.version}" if previous else None,
            after_reference=f"{skill.id}:{skill.version}" if skill and action != "R" else None,
            coi_result=coi_result,
            justification_ref=event_id if has_justification else None,
        )

    def _deny(self, code, actor, now, action, headers, request_id, *, skill=None, errors=()):
        event = self._event(
            "definition.write_denied", actor, now, action,
            request_id=request_id, reason=code,
            previous=skill,
        )
        if not self._append_audit(event):
            return _problem("unavailable", headers, request_id)
        return _problem(code, headers, request_id, errors=errors)

    def _handle_collection(self, method, query, headers, body, actor, request_id):
        if method != "POST":
            return _problem("method_not_allowed", headers, request_id, allow="POST")
        if query:
            return _problem("malformed_request", headers, request_id)
        if not _json_content(headers):
            return _problem("unsupported_media_type", headers, request_id)
        now = self._clock()
        idem_key = identifier(headers.get("idempotency-key"))
        if idem_key is None:
            return self._deny(
                "validation_failed", actor, now, "C", headers, request_id,
                errors=[{"pointer": "/Idempotency-Key", "code": "required"}],
            )
        try:
            validated = validate_create_payload(body)
        except Rejected as error:
            return self._deny(
                error.code, actor, now, "C", headers, request_id, errors=error.errors,
            )

        scope = validated["scope"]
        if scope is None:
            scope = self._access.default_scope(actor, now)
            if scope is None:
                return self._deny(
                    "validation_failed", actor, now, "C", headers, request_id,
                    errors=[{"pointer": "/scope", "code": "required"}],
                )
        if (actor.tenant_id, *scope) not in self._scopes:
            return _problem("not_found", headers, request_id)

        visibility = self._access.fault(
            actor, scope=scope, definition_id=None, state="draft",
            drafter=actor.user_id, action="R", now=now,
        )
        if visibility:
            code = "unavailable" if visibility == "unavailable" else "not_found"
            return _problem(code, headers, request_id)

        create_fault = self._access.fault(
            actor, scope=scope, definition_id=None, state="draft",
            drafter=actor.user_id, action="C", now=now,
        )
        if create_fault:
            return _problem(create_fault, headers, request_id)

        request_digest = sha256(canonical({
            "code": validated["code"],
            "namespace": validated["namespace"],
            "def_version": validated["def_version"],
            "scope": scope_json(scope),
            "content": validated["content"],
        })).hexdigest()
        replay_key = (actor.tenant_id, actor.user_id, actor.auth_epoch, "D-02", idem_key)
        natural_key = (
            actor.tenant_id, scope, validated["namespace"],
            validated["code"], validated["def_version"],
        )

        with self._lock:
            now = self._clock()
            existing_replay = self._store.replay(replay_key, now)
            if existing_replay is not None:
                stored_digest, stored_id, expired = existing_replay
                if stored_digest != request_digest:
                    return self._deny("idempotency_key_reused", actor, now, "C", headers, request_id)
                if expired:
                    return self._deny("state_conflict", actor, now, "C", headers, request_id)
                skill = self._store.get(actor.tenant_id, stored_id)
                if skill is None:
                    return _problem("unavailable", headers, request_id)
                pub_fault = self._access.publication_failure(
                    actor, scope=skill.scope, definition_id=skill.id, state=skill.status,
                    drafter=skill.drafted_by, action="R", now=now,
                )
                if pub_fault:
                    return _problem(pub_fault, headers, request_id)
                event = self._event(
                    "definition.replayed", actor, now, "R", request_id=request_id, skill=skill,
                )
                if not self._append_audit(event):
                    return _problem("unavailable", headers, request_id)
                return _json(201, skill.projection(request_id), etag=skill.etag, replay=True)

            if self._store.has_natural_key(natural_key):
                return self._deny("state_conflict", actor, now, "C", headers, request_id)

            skill = Skill(
                id=str(uuid4()),
                tenant_id=actor.tenant_id,
                scope=scope,
                code=validated["code"],
                namespace=validated["namespace"],
                def_version=validated["def_version"],
                content=validated["content"],
                drafted_by=actor.user_id,
            )
            pub_fault = self._access.publication_failure(
                actor, scope=scope, definition_id=skill.id, state="draft",
                drafter=skill.drafted_by, action="C", now=now,
            )
            if pub_fault:
                return _problem(pub_fault, headers, request_id)
            event = self._event(
                "definition.drafted", actor, now, "C", request_id=request_id, skill=skill,
            )
            post_fault = self._access.publication_failure(
                actor, scope=scope, definition_id=skill.id, state="draft",
                drafter=skill.drafted_by, action="C", now=self._clock(),
            )
            if post_fault:
                return self._deny(post_fault, actor, self._clock(), "C", headers, request_id)
            result = self._store.create(
                skill, natural_key, replay_key, request_digest,
                now + self._replay_ttl, event,
                lambda item: self._record_write(item, actor, skill, "C"),
            )
            if result == "unavailable":
                return _problem("unavailable", headers, request_id)
            if result != "saved":
                return self._deny("state_conflict", actor, now, "C", headers, request_id)
            return _json(201, skill.projection(request_id), etag=skill.etag)

    def _handle_item(self, method, resource_id, subpath, query, headers, body, actor, request_id):
        with self._lock:
            skill = self._store.get(actor.tenant_id, resource_id)
        if skill is None:
            return _problem("not_found", headers, request_id)

        now = self._clock()
        visibility = self._access.fault(
            actor, scope=skill.scope, definition_id=skill.id, state=skill.status,
            drafter=skill.drafted_by, action="R", now=now,
        )
        if visibility:
            code = "unavailable" if visibility == "unavailable" else "not_found"
            return _problem(code, headers, request_id)

        if subpath == "submit":
            allowed_methods = {"POST": "U"}
        elif subpath == "approve":
            allowed_methods = {"POST": "A"}
        else:
            allowed_methods = {"GET": "R", "PATCH": "U"}

        action = allowed_methods.get(method)
        if action is None:
            return _problem(
                "method_not_allowed", headers, request_id, allow=", ".join(allowed_methods),
            )
        if query or (method == "GET" and body is not None):
            return _problem("malformed_request", headers, request_id)
        if method == "GET":
            return _json(200, skill.projection(request_id), etag=skill.etag)

        return self._write_item(
            method, resource_id, subpath, headers, body, actor, request_id, action,
        )

    def _write_item(self, method, resource_id, subpath, headers, body, actor, request_id, action):
        with self._lock:
            skill = self._store.get(actor.tenant_id, resource_id)
            if skill is None:
                return _problem("not_found", headers, request_id)
            now = self._clock()
            fault = self._access.fault(
                actor, scope=skill.scope, definition_id=skill.id, state=skill.status,
                drafter=skill.drafted_by, action=action, now=now,
            )
            if action == "U" and fault in ("definition_immutable", "state_conflict"):
                # Authorize role/scope/drafter before exposing precondition or state errors.
                if actor.user_id != skill.drafted_by:
                    return _problem("forbidden", headers, request_id)
            elif fault:
                return _problem(fault, headers, request_id)
            if action == "U" and actor.user_id != skill.drafted_by:
                return _problem("forbidden", headers, request_id)

            if "if-match" not in headers:
                return self._deny("precondition_required", actor, now, action, headers, request_id, skill=skill)
            if headers["if-match"] != skill.etag:
                return self._deny("precondition_failed", actor, now, action, headers, request_id, skill=skill)
            if not _json_content(headers):
                return _problem("unsupported_media_type", headers, request_id)

            if subpath == "approve":
                if skill.status != "submitted":
                    code = "definition_immutable" if skill.status in ("approved", "retired") else "state_conflict"
                    return self._deny(code, actor, now, action, headers, request_id, skill=skill)
                try:
                    reason_code, reason_note = validate_decision_payload(body)
                except Rejected as error:
                    return self._deny(
                        error.code, actor, now, action, headers, request_id,
                        skill=skill, errors=error.errors,
                    )
                updated = replace(
                    skill,
                    version=skill.version + 1,
                    status="approved",
                    approved_by=actor.user_id,
                    content_sha256=fingerprint(skill.content),
                )
                event_type = "definition.approved"
            elif subpath == "submit":
                if skill.status != "draft":
                    code = "definition_immutable" if skill.status in ("approved", "retired") else "state_conflict"
                    return self._deny(code, actor, now, action, headers, request_id, skill=skill)
                try:
                    reason_code, reason_note = validate_decision_payload(body)
                except Rejected as error:
                    return self._deny(
                        error.code, actor, now, action, headers, request_id,
                        skill=skill, errors=error.errors,
                    )
                updated = replace(skill, version=skill.version + 1, status="submitted")
                event_type = "definition.submitted"
            else:
                if skill.status != "draft":
                    code = "definition_immutable" if skill.status in ("approved", "retired") else "state_conflict"
                    return self._deny(code, actor, now, action, headers, request_id, skill=skill)
                try:
                    new_content = validate_patch_payload(body)
                except Rejected as error:
                    return self._deny(
                        error.code, actor, now, action, headers, request_id,
                        skill=skill, errors=error.errors,
                    )
                reason_code = None
                reason_note = None
                updated = replace(skill, version=skill.version + 1, content=new_content)
                event_type = "definition.draft_updated"

            pub_fault = self._access.publication_failure(
                actor, scope=skill.scope, definition_id=skill.id, state=skill.status,
                drafter=skill.drafted_by, action=action, now=self._clock(),
            )
            if pub_fault:
                return _problem(pub_fault, headers, request_id)
            if reason_code is not None and not self._store.reason_allowed(updated.status, reason_code):
                return self._deny(
                    "validation_failed", actor, now, action, headers, request_id, skill=skill,
                    errors=[{"pointer": "/reason/code", "code": "invalid_value"}],
                )
            event = self._event(
                event_type, actor, now, action, request_id=request_id,
                skill=updated, reason=reason_code, previous=skill,
                has_justification=reason_note is not None,
            )
            post_fault = self._access.publication_failure(
                actor, scope=skill.scope, definition_id=skill.id, state=skill.status,
                drafter=skill.drafted_by, action=action, now=self._clock(),
            )
            if post_fault:
                return self._deny(post_fault, actor, self._clock(), action, headers, request_id, skill=skill)
            result = self._store.update(
                skill, updated, event,
                lambda item: self._record_write(item, actor, skill, action),
                reason_note=reason_note,
            )
            if result == "unavailable":
                return _problem("unavailable", headers, request_id)
            if result != "saved":
                return self._deny(
                    "precondition_failed", actor, now, action, headers, request_id, skill=skill,
                )
            self._check_publication(actor, skill, action, after_approval=action == "A")
            return _json(200, updated.projection(request_id), etag=updated.etag)


def create_definitions_handler(
    *,
    sessions,
    assignments,
    scopes,
    clock=lambda: datetime.now(timezone.utc),
    record_audit,
    replay_ttl=timedelta(minutes=5),
    store=None,
    reason_codes=(),
):
    """Compose the scoped L2 M04 skill definition handler (API-D-02 through D-06)."""
    access = create_skill_definition_access(
        sessions=sessions, assignments=assignments, record_event=record_audit,
    )
    return _DefinitionsHandler(
        access=access,
        scopes=scopes,
        clock=clock,
        record_audit=record_audit,
        replay_ttl=replay_ttl,
        store=store,
        reason_codes=reason_codes,
    )
