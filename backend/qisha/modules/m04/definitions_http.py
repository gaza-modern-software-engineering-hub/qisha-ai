"""Local L2 HTTP binding for W04-03 section 7.6 skill definitions (D-02 through D-06)."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from re import fullmatch
from json import loads
from threading import RLock
from urllib.parse import parse_qs
from uuid import uuid4

from qisha.modules.m02.ports import create_skill_definition_access
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .measurement import check_links, overlaps, raw_snapshot, snapshot, validate
from .skill_definition import (
    content_text,
    Rejected, Skill, canonical, fingerprint, identifier, scope_json,
    validate_create_payload, validate_decision_payload, validate_patch_payload,
)


_ROUTE = (r"/api/v1/definitions/(skills|instruments|skill-maps|targets|attempt-policies|rubrics|assessment-occurrences)"
          r"(?:/([^/]+)(?:/(submit|approve|reject|retire|new-version|versions))?)?")


def serializer(kind):
    return content_text if kind == "skills" else lambda value: validate(kind, value)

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
        self.approval_times = {}
        self.reason_codes = frozenset(reason_codes)

    def reason_allowed(self, status, code, *, kind="skills"):
        if kind != "skills":
            raise _StoreUnavailable
        if not any(operation == status for operation, _ in self.reason_codes):
            raise _StoreUnavailable
        return (status, code) in self.reason_codes

    @contextmanager
    def request(self, actor):
        yield

    def rubric_approvable(self, skill):
        return False  # no synthetic registry or activation in memory: rubrics stay closed

    def rubric_approver_independent(self, skill, approver_id):
        return False  # no identity registry in memory

    def occurrence_approvable(self, skill):
        return False  # no synthetic registry or activation in memory: rubrics stay closed

    def rows(self, tenant, kind):
        return [s for s in self.skills.values() if s.tenant_id == tenant and s.kind == kind]

    def get(self, tenant_id, skill_id):
        return self.skills.get((tenant_id, skill_id))

    def approval_time(self, tenant_id, definition_id):
        return self.approval_times.get((tenant_id, definition_id))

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
        if updated.status == "approved":
            self.approval_times[(updated.tenant_id, updated.id)] = event.occurred_at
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
        self._lock = RLock()
        self._store = store if store is not None else _MemoryDefinitionStore(reason_codes)

    def __call__(self, method, path, headers, body=None):
        request_id = str(uuid4())
        headers = self._access.normalize_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", {}, request_id)
        route, _, query = path.partition("?")
        match = fullmatch(_ROUTE, route)
        if not match:
            return _problem("not_found", headers, request_id)
        kind, resource_id, subpath = match.groups()
        collection = resource_id is None
        if not collection:
            resource_id = identifier(resource_id)
            if resource_id is None:
                return _problem("not_found", headers, request_id)

        write = method not in ("GET", "HEAD")
        response = None
        try:
            with self._access.session(headers, write=write) as (actor, auth_failure):
                if auth_failure == "csrf_rejected" and actor is not None:
                    action = ("C" if collection or subpath == "new-version" else
                              "A" if subpath in ("approve", "reject", "retire") else "U")
                    response = self._deny(
                        auth_failure, actor, self._clock(), action, headers, request_id,
                          definition_kind=kind,
                    )
                elif auth_failure:
                    return _problem(auth_failure, headers, request_id)
                else:
                    with self._lock, self._store.request(actor):
                        if collection and method == "GET" and body is None:
                            response = self._list(kind, query, actor, headers, request_id)
                        elif collection:
                            response = self._handle_collection(
                                method, query, headers, body, actor, request_id, kind,
                            )
                        else:
                            response = self._handle_item(
                                method, resource_id, subpath, query, headers, body, actor, request_id, kind,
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

    def _record_write(self, event, actor, skill, action, *, review_operation="detail"):
        if not self._append_audit(event):
            return False
        self._check_publication(actor, skill, action, review_operation=review_operation)
        return True

    def _check_publication(self, actor, skill, action, *, after_approval=False, review_operation="detail"):
        fault = self._access.publication_failure(
            actor, kind=skill.kind, scope=skill.scope, definition_id=skill.id, state=skill.status,
            drafter=skill.drafted_by, action=action, now=self._clock(),
            after_approval=after_approval, review_operation=review_operation,
        )
        if fault == "unavailable":
            raise _StoreUnavailable
        if fault:
            raise _StoreForbidden

    def _event(
        self, kind, actor, now, action, *, request_id, skill=None,
        reason=None, previous=None, coi_result=None, has_justification=False, definition_kind="skills",
    ):
        event_id = str(uuid4())
        return AuditEvent(
            event_id=event_id,
            occurred_at=now,
            event_type=kind,
            tenant_id=actor.tenant_id,
            actor_id=actor.user_id,
            actor_role=actor.active_role.value,
            resource_type=self._access.resource_type((skill or previous).kind if skill or previous else definition_kind),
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

    def _deny(self, code, actor, now, action, headers, request_id, *, skill=None, errors=(), definition_kind="skills"):
        event = self._event(
            "definition.write_denied", actor, now, action,
            request_id=request_id, reason=code,
            previous=skill, definition_kind=definition_kind,
        )
        if not self._append_audit(event):
            return _problem("unavailable", headers, request_id)
        return _problem(code, headers, request_id, errors=errors)

    def import_snapshot(self, headers, target_id, policy_id, as_of, *, destination=None,
                        import_fields=False, definition_bundle=False, instrument_id=None):
        """Resolve approved versions and optionally project typed T-08 fields internally."""
        headers = self._access.normalize_headers(headers)
        raw_request = target_id is None and identifier(instrument_id)
        normalized_request = identifier(target_id) and instrument_id is None
        if headers is None or not (raw_request or normalized_request) or not identifier(policy_id):
            raise Rejected("malformed_request")
        try:
            with self._access.session(headers, write=False) as (actor, failure):
                if failure:
                    raise Rejected(failure)
                with self._lock, self._store.request(actor):
                    def read(key):
                        row = self._store.get(actor.tenant_id, key)
                        if row is None:
                            raise Rejected("not_found")
                        row_scope = (actor.tenant_id, *row.scope)
                        effective = row_scope if destination is None else destination
                        inherited = (len(effective) == 4 and effective[:3] == row_scope[:3]
                                     and row.scope[2] is None and effective[3] is not None)
                        if (row_scope not in self._scopes or effective not in self._scopes
                                or (effective != row_scope and not inherited)):
                            raise Rejected("not_found")
                        fault = self._access.fault(
                            actor, kind=row.kind, scope=effective[1:], definition_id=row.id,
                            state=row.status, drafter=row.drafted_by, action="R", now=self._clock(),
                            review_operation="snapshot",
                        )
                        if fault:
                            raise Rejected("unavailable" if fault == "unavailable" else "not_found")
                        return row

                    try:
                        versions = (raw_snapshot(instrument_id, policy_id, as_of, read) if raw_request
                                    else snapshot(target_id, policy_id, as_of, read))
                        if definition_bundle:
                            if destination is None:
                                raise Rejected("not_found")
                            rows = {kind: read(ref["id"]) for kind, ref in versions.items()}
                            policy_time = self._store.approval_time(actor.tenant_id, policy_id)
                            if policy_time is None:
                                raise Rejected("unavailable")
                            instrument = rows["instruments"]
                            return {"scope": destination, "versions": versions,
                                    "content": {kind: row.content for kind, row in rows.items()},
                                    "instrument": (instrument.code, instrument.def_version),
                                    "policy_approved_at": policy_time,
                                    "definition_scope": (actor.tenant_id, *rows["instruments" if raw_request else "targets"].scope),
                                    **({"measurement_mode": "raw_units"} if raw_request else {})}
                        if not import_fields:
                            return versions
                        if destination is None:
                            raise Rejected("not_found")
                        instrument = read(versions["instruments"]["id"])
                        content = loads(instrument.content)
                        if raw_request:
                            return versions, {
                                "instrument": [instrument.code, instrument.def_version],
                                "items": [item["item_version_id"] for item in content["items"]],
                                "bounds": None, "raw_unit": content["raw_unit"],
                                "measurement_mode": "raw_units",
                            }
                        return versions, {
                            "instrument": [instrument.code, instrument.def_version],
                            "items": [item["item_version_id"] for item in content["items"]],
                            "bounds": [content["scale_l"], content["scale_u"]],
                        }
                    except Rejected as error:
                        rejection = error
                raise rejection
        except _StoreUnavailable:
            raise Rejected("unavailable") from None
        except _StoreForbidden:
            raise Rejected("not_found") from None

    def _list(self, kind, query, actor, headers, request_id, source=None):
        try:
            params = parse_qs(query, strict_parsing=True, keep_blank_values=True, max_num_fields=3)
            if params.keys() - {"cursor", "limit", "status"} or any(len(v) != 1 for v in params.values()):
                raise ValueError
            limit = int(params.get("limit", ["50"])[0])
            cursor = params.get("cursor", [""])[0]
            status = params.get("status", [None])[0]
            if not 1 <= limit <= 200 or (cursor and not identifier(cursor)):
                raise ValueError
        except ValueError:
            return _problem("malformed_request", headers, request_id)
        for scope in self._scopes:
            if scope[0] != actor.tenant_id:
                continue
            fault = self._access.fault(
                actor, kind=kind, scope=scope[1:], definition_id=None,
                state="approved", drafter=None, action="R", now=self._clock(),
            )
            if fault == "unavailable":
                return _problem(fault, headers, request_id)
            if not fault:
                break
        else:
            return _problem("forbidden", headers, request_id)
        rows = self._store.rows(actor.tenant_id, kind)
        if source:
            family = {source.id}
            for _ in range(len(rows)):
                before = len(family)
                for row in rows:
                    if row.supersedes_id and (row.id in family or row.supersedes_id in family):
                        family.update((row.id, row.supersedes_id))
                if len(family) == before:
                    break
            rows = [r for r in rows if r.id in family]
        data = []
        for row in sorted(rows, key=lambda r: r.id):
            if (actor.tenant_id, *row.scope) not in self._scopes:
                continue
            if row.id <= cursor or (status and row.status != status):
                continue
            fault = self._access.fault(
                actor, kind=kind, scope=row.scope, definition_id=row.id, state=row.status,
                drafter=row.drafted_by, action="R", now=self._clock(), review_operation="list",
            )
            if fault == "unavailable":
                return _problem(fault, headers, request_id)
            if not fault:
                data.append(row.projection(request_id))
                if len(data) > limit:
                    break
        more = len(data) > limit
        return _json(200, {
            "data": data[:limit],
            "page": {"has_more": more, "next_cursor": data[limit-1]["id"] if more else None},
            "meta": {"privacy_level": "L2", "synthetic": True, "request_id": request_id},
        })

    def _handle_collection(self, method, query, headers, body, actor, request_id, kind, source=None):
        if method != "POST":
            return _problem("method_not_allowed", headers, request_id, allow="GET, POST")
        if query:
            return _problem("malformed_request", headers, request_id)
        if not source and not _json_content(headers):
            return _problem("unsupported_media_type", headers, request_id)
        now = self._clock()
        idem_key = identifier(headers.get("idempotency-key"))
        if idem_key is None:
            return self._deny(
                "validation_failed", actor, now, "C", headers, request_id, definition_kind=kind,
                errors=[{"pointer": "/Idempotency-Key", "code": "required"}],
            )
        try:
            validated = validate_create_payload(body, serializer(kind))
        except Rejected as error:
            return self._deny(
                error.code, actor, now, "C", headers, request_id, definition_kind=kind, errors=error.errors,
            )

        scope = validated["scope"]
        if scope is None:
            scope = self._access.default_scope(actor, now)
            if scope is None:
                return self._deny(
                    "validation_failed", actor, now, "C", headers, request_id, definition_kind=kind,
                    errors=[{"pointer": "/scope", "code": "required"}],
                )
        if (actor.tenant_id, *scope) not in self._scopes:
            return _problem("not_found", headers, request_id)

        visibility = self._access.fault(
            actor, kind=kind, scope=scope, definition_id=None, state="draft",
            drafter=actor.user_id, action="C" if kind == "instruments" else "R", now=now,
        )
        if visibility:
            code = "unavailable" if visibility == "unavailable" else "not_found"
            return _problem(code, headers, request_id)

        create_fault = self._access.fault(
            actor, kind=kind, scope=scope, definition_id=None, state="draft",
            drafter=actor.user_id, action="C", now=now,
        )
        if create_fault:
            return _problem(create_fault, headers, request_id)

        request_digest = sha256(canonical({
            **({"kind": kind, "source": source.id if source else None} if kind != "skills" or source else {}),
            "code": validated["code"],
            "namespace": validated["namespace"],
            "def_version": validated["def_version"],
            "scope": scope_json(scope),
            "content": validated["content"],
        })).hexdigest()
        replay_key = (actor.tenant_id, actor.user_id, actor.auth_epoch, "D-09" if source else "D-02", idem_key)
        natural_key = (
            actor.tenant_id, kind, scope, validated["namespace"],
            validated["code"], validated["def_version"],
        )

        with self._lock:
            now = self._clock()
            existing_replay = self._store.replay(replay_key, now)
            if existing_replay is not None:
                stored_digest, stored_id, expired = existing_replay
                if stored_digest != request_digest:
                    return self._deny("idempotency_key_reused", actor, now, "C", headers, request_id, definition_kind=kind)
                if expired:
                    return self._deny("state_conflict", actor, now, "C", headers, request_id,
                                      definition_kind=kind)
                skill = self._store.get(actor.tenant_id, stored_id)
                if (skill is None or skill.kind != kind or skill.scope != scope
                        or skill.drafted_by != actor.user_id
                        or skill.supersedes_id != (source.id if source else None)):
                    return _problem("unavailable", headers, request_id)
                # The matched receipt authenticates the submitted draft content.
                skill = replace(skill, content=validated["content"], version=1, status="draft",
                                approved_by=None, content_sha256=None)
                replay_action = "C" if kind == "instruments" else "R"
                pub_fault = self._access.publication_failure(
                    actor, kind=kind, scope=scope, definition_id=skill.id, state="draft",
                    drafter=skill.drafted_by, action=replay_action, now=now,
                )
                if pub_fault:
                    return _problem(pub_fault, headers, request_id)
                event = self._event(
                    "definition.replayed", actor, now, "R", request_id=request_id, skill=skill,
                )
                if not self._append_audit(event):
                    return _problem("unavailable", headers, request_id)
                self._check_publication(actor, skill, replay_action)
                return _json(201, skill.projection(request_id), etag=skill.etag, replay=True)

            if self._store.has_natural_key(natural_key):
                return self._deny("state_conflict", actor, now, "C", headers, request_id, definition_kind=kind)

            skill = Skill(
                kind=kind, supersedes_id=source.id if source else None,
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
                actor, kind=kind, scope=scope, definition_id=skill.id, state="draft",
                drafter=skill.drafted_by, action="C", now=now,
            )
            if pub_fault:
                return _problem(pub_fault, headers, request_id)
            event = self._event(
                "definition.drafted", actor, now, "C", request_id=request_id, skill=skill,
            )
            post_fault = self._access.publication_failure(
                actor, kind=kind, scope=scope, definition_id=skill.id, state="draft",
                drafter=skill.drafted_by, action="C", now=self._clock(),
            )
            if post_fault:
                return self._deny(post_fault, actor, self._clock(), "C", headers, request_id, definition_kind=kind)
            result = self._store.create(
                skill, natural_key, replay_key, request_digest,
                now + self._replay_ttl, event,
                lambda item: self._record_write(item, actor, skill, "C"),
            )
            if result == "unavailable":
                return _problem("unavailable", headers, request_id)
            if result != "saved":
                return self._deny("state_conflict", actor, now, "C", headers, request_id, definition_kind=kind)
            return _json(201, skill.projection(request_id), etag=skill.etag)

    def _handle_item(self, method, resource_id, subpath, query, headers, body, actor, request_id, kind):
        with self._lock:
            skill = self._store.get(actor.tenant_id, resource_id)
        if skill is None or skill.kind != kind or (actor.tenant_id, *skill.scope) not in self._scopes:
            return _problem("not_found", headers, request_id)

        if subpath == "new-version" and method == "POST":
            if body is not None or query:
                return _problem("malformed_request", headers, request_id)
            failure = self._access.fault(
                actor, kind=kind, scope=skill.scope, definition_id=skill.id, state="draft",
                drafter=actor.user_id, action="C", now=self._clock(),
            )
            if failure or (kind == "instruments" and skill.drafted_by != actor.user_id):
                return _problem("unavailable" if failure == "unavailable" else "not_found", headers, request_id)
            if skill.status != "approved":
                return _problem("state_conflict", headers, request_id)
            successor = {
                "namespace": skill.namespace, "code": skill.code, "scope": scope_json(skill.scope),
                "def_version": "v" + fingerprint(skill.id + headers.get("idempotency-key", ""))[:19], "content": loads(skill.content),
            }
            return self._handle_collection(method, query, headers, successor, actor, request_id, kind, skill)

        now = self._clock()
        decision = method == "POST" and subpath in ("approve", "reject", "retire")
        # Skill D-06 preserves the D-03 visibility check under its shared legacy grant.
        decision_visibility = decision and (
            kind in ("instruments", "attempt-policies", "assessment-occurrences")
            or (skill.scope[2] is not None and (kind != "skills" or subpath != "approve"))
        )
        visibility_operation = subpath if decision_visibility or not decision else "detail"
        visibility = self._access.fault(
            actor, kind=skill.kind, scope=skill.scope, definition_id=skill.id, state=skill.status,
            drafter=skill.drafted_by, action=(
                "A" if decision_visibility
                else "U" if kind == "instruments" and (subpath == "submit" or method == "PATCH")
                else "R"
            ), now=now, review_operation=visibility_operation or "detail",
        )
        if visibility:
            if visibility in ("reauth_required", "separation_of_duties", "definition_immutable",
                              "state_conflict", "unavailable"):
                return _problem(visibility, headers, request_id)
            return _problem("not_found", headers, request_id)

        if subpath in ("new-version", "versions"):
            if subpath == "versions" and method == "GET" and body is None:
                return self._list(kind, query, actor, headers, request_id, skill)
            return _problem("method_not_allowed", headers, request_id,
                            allow="GET" if subpath == "versions" else "POST")
        if subpath == "submit":
            allowed_methods = {"POST": "U"}
        elif subpath in ("approve", "reject", "retire"):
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

    def _check_items(self, skill):
        current = {i["item_version_id"]: i for i in loads(skill.content)["items"]}
        for row in self._store.rows(skill.tenant_id, skill.kind):
            if row.scope == skill.scope and row.status in ("approved", "retired"):
                for item in loads(row.content)["items"]:
                    if item["item_version_id"] in current and current[item["item_version_id"]] != item:
                        raise Rejected("state_conflict")

    def _write_item(self, method, resource_id, subpath, headers, body, actor, request_id, action):
        with self._lock:
            skill = self._store.get(actor.tenant_id, resource_id)
            if skill is None:
                return _problem("not_found", headers, request_id)
            now = self._clock()
            fault = self._access.fault(
                actor, kind=skill.kind, scope=skill.scope, definition_id=skill.id, state=skill.status,
                drafter=skill.drafted_by, action=action, now=now, review_operation=subpath,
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

            if subpath in ("approve", "reject", "retire"):
                if skill.status != ("approved" if subpath == "retire" else "submitted"):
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
                if subpath != "approve":
                    state = "retired" if subpath == "retire" else "rejected"
                    updated = replace(skill, version=skill.version + 1, status=state)
                    event_type = "definition." + state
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
                    new_content = validate_patch_payload(body, serializer(skill.kind))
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
                actor, kind=skill.kind, scope=skill.scope, definition_id=skill.id, state=skill.status,
                drafter=skill.drafted_by, action=action, now=self._clock(), review_operation=subpath,
            )
            if pub_fault:
                return _problem(pub_fault, headers, request_id)
            if reason_code is not None and not self._store.reason_allowed(updated.status, reason_code, kind=skill.kind):
                return self._deny(
                    "validation_failed", actor, now, action, headers, request_id, skill=skill,
                    errors=[{"pointer": "/reason/code", "code": "invalid_value"}],
                )
            if subpath in ("submit", "approve"):
                try:
                    check_links(skill, self._store.get)
                    if skill.kind == "instruments":
                        self._check_items(skill)
                except Rejected as error:
                    return self._deny(error.code, actor, now, action, headers, request_id,
                                      skill=skill, errors=error.errors)
                if subpath == "approve" and (
                        (skill.kind in ("targets", "rubrics")
                         and overlaps(skill, self._store.rows(actor.tenant_id, skill.kind)))
                        or (skill.kind == "rubrics" and not self._store.rubric_approvable(skill))
                        or (skill.kind == "assessment-occurrences"
                            and not self._store.occurrence_approvable(skill))):
                    return self._deny("state_conflict", actor, now, action, headers, request_id, skill=skill)
                if (subpath == "approve" and skill.kind == "rubrics"
                        and not self._store.rubric_approver_independent(skill, actor.user_id)):
                    return self._deny("separation_of_duties", actor, now, action, headers, request_id, skill=skill)
            event = self._event(
                event_type, actor, now, action, request_id=request_id,
                skill=updated, reason=reason_code, previous=skill,
                has_justification=reason_note is not None,
            )
            post_fault = self._access.publication_failure(
                actor, kind=skill.kind, scope=skill.scope, definition_id=skill.id, state=skill.status,
                drafter=skill.drafted_by, action=action, now=self._clock(), review_operation=subpath,
            )
            if post_fault:
                return self._deny(post_fault, actor, self._clock(), action, headers, request_id, skill=skill)
            result = self._store.update(
                skill, updated, event,
                lambda item: self._record_write(item, actor, skill, action, review_operation=subpath),
                reason_note=reason_note,
            )
            if result == "unavailable":
                return _problem("unavailable", headers, request_id)
            if result != "saved":
                return self._deny(
                    "precondition_failed", actor, now, action, headers, request_id, skill=skill,
                )
            self._check_publication(actor, skill, action, after_approval=action == "A", review_operation=subpath)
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
