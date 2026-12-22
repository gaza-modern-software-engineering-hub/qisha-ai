"""M02's existing role-assignment and grant routes for PostgreSQL authority."""

from concurrent.futures import CancelledError
from datetime import timedelta
from hmac import compare_digest, digest
from http.cookies import SimpleCookie
from json import dumps
from re import fullmatch
from urllib.parse import parse_qs

import psycopg
from psycopg.rows import tuple_row

from qisha.modules.m01.contracts import RequestProof, Role

from .grants_http import _FLAGS, _PURPOSE, _grant_payload, _meta, _REQUESTABLE_GRANTS, _request_response, _response_list, _scope, _tag, _utc
from .http_request import normalized_headers, session_id
from .policy import Action, Decision, Grant, GrantScope, GrantStatus, GrantType, Principal, Resource, authorize
from .postgres_authority import current_session, request_context
from .recovery_http import _approval, _json, _problem, _reason, _uuid
from .role_assignments_http import _representation


def _query(sql, text, parameters):
    with sql.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute(text, parameters).fetchall()


def _audit_denial(open_application, headers, response, operation):
    status, _, body = response
    if not 400 <= status < 500 or not isinstance(body, dict):
        return response
    headers = normalized_headers(headers) or {}
    proof = session_id(headers.get("cookie", ""))
    if not proof:
        return response
    try:
        with open_application(proof) as sql:
            recorded, = _query(sql, "SELECT app.int001_record_authority_denial(%s,%s,%s)",
                               (proof, operation, body["code"]))[0]
        if recorded or status in (401, 404):
            return response
    except CancelledError:
        raise
    except (psycopg.Error, OSError, ValueError):
        if status in (401, 404):
            return response
    return _problem("unavailable", headers)


def current_grant(sql, proof, grant_id):
    """Return policy evidence whose current approval resolved under the fence."""
    rows = _query(sql, "SELECT * FROM app.int001_current_grant(%s,%s)", (proof, grant_id))
    return _policy_grant(rows[0]) if rows else None


def _policy_grant(row):
    (identifier, tenant, grant_type, subject, role, requester, approver, program, cohort, group,
     purpose, reason, begins, ends, approval) = row
    return Grant(str(identifier), str(tenant), GrantType(grant_type), str(subject), Role(role), str(requester),
                 Role.ORG_ADMIN, str(approver), GrantScope(frozenset({str(program)}),
                     frozenset({str(cohort)}) if cohort else frozenset(),
                     frozenset({str(group)}) if group else frozenset()), purpose, str(reason), begins, ends,
                 GrantStatus.ACTIVE, str(approval))


class PostgresGovernanceHandler:
    """Use the existing HTTP contracts with normal PostgreSQL policy writers."""

    def __init__(self, *, open_application, session_policy, cursor_key, reason_codes, sessions=None):
        if not callable(open_application) or type(cursor_key) is not bytes or len(cursor_key) < 32:
            raise ValueError("Expected the bound PostgreSQL transaction factory and a stable cursor key")
        self.open_application = open_application
        self.session_policy = session_policy
        self.cursor_key = cursor_key
        self.reason_codes = frozenset(reason_codes)
        self.sessions = sessions

    def __call__(self, method, path, headers, body=None):
        return _audit_denial(self.open_application, headers, self._handle(method, path, headers, body), "role_or_grant")

    def _handle(self, method, path, headers, body):
        headers = normalized_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        if route == "/api/v1/session/role-switch" and self.sessions is not None:
            try:
                return self._switch_role(method, headers, body, query)
            except CancelledError:
                raise
            except (psycopg.Error, OSError, ValueError):
                return _problem("unavailable", headers)
        match = fullmatch(r"/api/v1/(role-assignments|grants)(?:/([^/]+)(?:/(approve|reject|revoke))?)?", route)
        if not match:
            return _problem("not_found", headers)
        name, identifier, action = match.groups()
        target = _uuid(identifier)
        if identifier is not None and target is None:
            return _problem("not_found", headers)
        kind = "role" if name == "role-assignments" else "grant"
        proof = session_id(headers.get("cookie", ""))
        if not proof:
            return _problem("unauthenticated", headers)
        try:
            if method == "GET" and action is None:
                if body is not None:
                    return _problem("malformed_request", headers)
                return self._read(headers, proof, kind, target, query)
            if method != "POST" or (target is not None and action is None):
                return _problem("not_found", headers)
            if query:
                return _problem("unknown_parameter", headers)
            _, _, csrf, _ = request_context(headers, self.session_policy)
            if action is None:
                result = self._request(headers, proof, csrf, kind, body)
            else:
                reason = _reason(body.get("reason"), self.reason_codes) if isinstance(body, dict) and set(body) == {"reason"} else None
                if reason is None:
                    return _problem("validation_failed", headers)
                with self.open_application(proof) as sql:
                    result, = _query(sql, "SELECT app.int001_authority_decide(%s,%s,%s,%s,%s,%s,%s,%s)",
                                     (proof, csrf, kind, target, action, headers.get("if-match"), *reason))[0]
            if code := result.get("code"):
                return _problem(code, headers)
            row, state = self._project(result)
            if kind == "grant" and action is None:
                return _request_response(row, state, replayed=result.get("replayed", False))
            if kind == "role" and action is None:
                replay = {"Idempotent-Replayed": "true"} if result.get("replayed") else {}
                return _json(201, _representation(row, state), ETag=_tag(row, state), **replay)
            body = _representation(row, state) if kind == "role" else _grant_payload(row, state)
            return _json(200, body, ETag=_tag(row, state))
        except CancelledError:
            raise
        except (psycopg.Error, OSError, ValueError):
            # A storage failure after COMMIT is indeterminate. The request
            # replay key and the current ETag are durable on the authority path.
            return _problem("unavailable", headers)

    def _switch_role(self, method, headers, body, query):
        if method != "POST" or query:
            return _problem("malformed_request", headers)
        proof = session_id(headers.get("cookie", ""))
        if not proof:
            return _problem("unauthenticated", headers)
        if not isinstance(body, dict) or set(body) != {"role"} or body["role"] not in [role.value for role in Role]:
            return _problem("validation_failed", headers)
        with self.open_application(proof) as sql:
            if current_session(sql, proof) is None:
                return _problem("unauthenticated", headers)
        result = self.sessions.switch_role(proof, Role(body["role"]), RequestProof(
            headers.get("x-csrf-token"), headers.get("origin"), headers.get("referer"), headers.get("sec-fetch-site"),
        ))
        if result.session is None:
            code = {"mfa_rejected": "reauth_required", "reauth_rejected": "reauth_required",
                    "audit_unavailable": "unavailable", "csrf_rejected": "csrf_rejected"}
            return _problem(code.get(result.reason_code.value, "forbidden"), headers)
        issued = result.session
        cookie = SimpleCookie()
        cookie[issued.cookie.name] = issued.identifier
        value = cookie[issued.cookie.name]
        for name, attribute in (("path", issued.cookie.path), ("secure", issued.cookie.secure),
                                ("httponly", issued.cookie.http_only), ("samesite", issued.cookie.same_site)):
            value[name] = attribute
        return _json(200, {"state": "active", "user_id": result.identity.user_id,
            "active_role": result.identity.role.value, "csrf_token": issued.csrf_token}, **{"Set-Cookie": value.OutputString()})

    def _request(self, headers, proof, csrf, kind, body):
        if not isinstance(body, dict):
            return {"code": "validation_failed"}
        fields = {"scope", "reason"}
        if kind == "role":
            fields |= {"subject_user_id", "role", "scope_level"}
            if not fields <= body.keys() <= fields | {"valid_from", "valid_to"} or body["scope_level"] != "S":
                return {"code": "validation_failed"}
            subject = _uuid(body["subject_user_id"])
            requested_role, grant_type = body["role"], None
            if not isinstance(requested_role, str):
                return {"code": "validation_failed"}
        else:
            fields |= {"grant_type", "grantee_user_id", "valid_from", "valid_to"}
            if body.keys() != fields or not isinstance(body["grant_type"], str):
                return {"code": "validation_failed"}
            if body["grant_type"] == "SENSITIVE_ROLE":
                return {"code": "forbidden"}
            grant = _REQUESTABLE_GRANTS.get(body["grant_type"])
            if grant is None:
                return {"code": "validation_failed"}
            subject = _uuid(body["grantee_user_id"])
            requested_role, grant_type = None, grant.value
        scope = _scope(body["scope"])
        key = _uuid(headers.get("idempotency-key"))
        reason = _reason(body["reason"], self.reason_codes)
        begins, ends = _utc(body.get("valid_from")), _utc(body.get("valid_to"))
        if (None in (subject, scope, key, reason) or ("valid_from" in body and begins is None)
                or ("valid_to" in body and ends is None)):
            return {"code": "validation_failed"}
        with self.open_application(proof) as sql:
            result, = _query(sql, "SELECT app.int001_authority_request(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                             (proof, csrf, kind, subject, requested_role, grant_type, *scope, begins, ends, key, *reason))[0]
        return result

    @staticmethod
    def _project(result):
        row = {**result, "scope": dumps(result["scope"]), "grantee_id": result["subject_id"],
               "grantee_role": result["role"], "starts_at": result["starts_at"].replace("+00:00", "Z"),
               "valid_to": result["ends_at"].replace("+00:00", "Z") if result["ends_at"] else None}
        return row, GrantStatus(result["state"])

    def _cursor(self, binding, last):
        message = dumps((*binding, last), separators=(",", ":")).encode()
        return f"{last}.{digest(self.cursor_key, message, 'sha256').hex()}"

    def _read(self, headers, proof, kind, target, query):
        filters = parse_qs(query, keep_blank_values=True)
        subject_field = "subject_user_id" if kind == "role" else "grantee_user_id"
        allowed = {subject_field, "state", "limit", "cursor"} | ({"grant_type"} if kind == "grant" else set())
        if filters.keys() - allowed or any(len(values) != 1 for values in filters.values()) or (target and filters):
            return _problem("unknown_parameter", headers)
        filters = {name: values[0] for name, values in filters.items()}
        limit = filters.pop("limit", "50")
        cursor = filters.pop("cursor", None)
        state = filters.get("state", "").lower()
        grant_type = filters.get("grant_type")
        subject = filters.get(subject_field)
        if (not fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= 200
                or ("state" in filters and state not in {item.value for item in GrantStatus})
                or (grant_type is not None and grant_type not in _REQUESTABLE_GRANTS)
                or (subject is not None and _uuid(subject) is None)):
            return _problem("malformed_request", headers)
        with self.open_application(proof) as sql:
            actor = current_session(sql, proof)
            if actor is None:
                return _problem("unauthenticated", headers)
            binding = (actor.tenant_id, actor.user_id, actor.session_id, actor.auth_epoch, actor.role.value,
                       kind, sorted(filters.items()))
            after = ""
            if cursor is not None:
                match = fullmatch(r"([0-9a-f-]{36})\.([0-9a-f]{64})", cursor)
                if match is None or _uuid(match[1]) is None or not compare_digest(cursor, self._cursor(binding, match[1])):
                    return _problem("malformed_request", headers)
                after = match[1]
            results = _query(sql, "SELECT * FROM app.int001_authority_list(%s,%s,%s)", (proof, kind, target))
            visible = [self._project(result) for result, in results if result["id"] > after
                       and (not state or state == result["state"])
                       and (subject is None or subject == result["subject_id"])
                       and (grant_type is None or _REQUESTABLE_GRANTS[grant_type].value == result["grant_type"])]
        project = _representation if kind == "role" else _grant_payload
        if target:
            if not visible:
                return _problem("not_found", headers)
            row, current_state = visible[0]
            return _json(200, project(row, current_state), ETag=_tag(row, current_state))
        limit = int(limit)
        data = [project(row, current_state) for row, current_state in visible[:limit]]
        more = len(visible) > limit
        return _json(200, {"data": data, "page": {"has_more": more,
                     "next_cursor": self._cursor(binding, data[-1]["id"]) if more else None}, "meta": _meta()})


class PostgresAccountStateHandler:
    """A-04, A-17 and A-23 with the durable M01 account security effect."""

    def __init__(self, *, open_application, session_policy, reason_codes, request_lifetime):
        if not callable(open_application) or not isinstance(request_lifetime, timedelta) or request_lifetime <= timedelta(0):
            raise ValueError("The account state routes require trusted transactions and a positive request lifetime")
        self.open_application = open_application
        self.session_policy = session_policy
        self.reason_codes = frozenset(reason_codes)
        self.request_lifetime = request_lifetime

    def __call__(self, method, path, headers, body=None):
        return _audit_denial(self.open_application, headers, self._handle(method, path, headers, body), "account_state")

    def _handle(self, method, path, headers, body):
        headers, proof, csrf, _ = request_context(headers, self.session_policy)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        subject = fullmatch(r"/api/v1/users/([^/]+)", route) if method == "PATCH" else None
        receipt = fullmatch(r"/api/v1/account-state-requests/([^/]+)(/decision)?", route)
        if not subject and (not receipt or method != ("POST" if receipt[2] else "GET")):
            return _problem("not_found", headers)
        target = _uuid((subject or receipt)[1])
        if target is None:
            return _problem("not_found", headers)
        if not proof:
            return _problem("unauthenticated", headers)
        if query:
            return _problem("unknown_parameter", headers)
        try:
            if subject:
                if not isinstance(body, dict) or set(body) != {"requested_transition", "reason"}:
                    return _problem("validation_failed", headers)
                action = body["requested_transition"]
                reason = _reason(body["reason"], self.reason_codes)
                if action not in ("suspend", "reactivate") or reason is None:
                    return _problem("validation_failed", headers)
                statement = "SELECT app.int001_request_account_state(%s,%s,%s,%s,%s,%s,%s,%s)"
                parameters = (proof, csrf, target, action, headers.get("if-match"), *reason, self.request_lifetime)
            elif receipt[2]:
                decision = _approval(body, self.reason_codes)
                if decision is None:
                    return _problem("validation_failed", headers)
                statement = "SELECT app.int001_decide_account_state(%s,%s,%s,%s,%s,%s,%s)"
                parameters = (proof, csrf, target, headers.get("if-match"), *decision)
            else:
                if body is not None:
                    return _problem("malformed_request", headers)
                statement, parameters = "SELECT app.int001_account_state_detail(%s,%s)", (proof, target)
            with self.open_application(proof) as sql:
                result, = _query(sql, statement, parameters)[0]
            if code := result.get("code"):
                return _problem(code, headers)
            etag = result.pop("etag", None)
            return _json(202 if subject else 200, result, **({"ETag": etag} if etag else {}))
        except CancelledError:
            raise
        except (psycopg.Error, OSError, ValueError):
            return _problem("unavailable", headers)


class PostgresTeachResultsHandler:
    """Existing TEACH projection with an audited, transaction-fenced grant read."""

    def __init__(self, *, open_application, read_run, staff_reader):
        if not all(map(callable, (open_application, read_run, staff_reader))):
            raise ValueError("Expected bound authority transactions and the existing run and duty readers")
        self.open_application = open_application
        self.read_run = read_run
        self.staff_reader = staff_reader

    def __call__(self, method, path, headers, body=None):
        return _audit_denial(self.open_application, headers, self._handle(method, path, headers, body), "teach_results")

    def _handle(self, method, path, headers, body):
        headers = normalized_headers(headers)
        if headers is None or not isinstance(path, str):
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        match = fullmatch(r"/api/v1/calculation-runs/([^/]+)/individual-results", route)
        run_id = _uuid(match[1]) if match else None
        if method != "GET" or run_id is None:
            return _problem("not_found", headers)
        if query or body is not None:
            return _problem("malformed_request", headers)
        proof = session_id(headers.get("cookie", ""))
        if not proof:
            return _problem("unauthenticated", headers)
        try:
            with self.open_application(proof) as sql:
                return self._read(sql, proof, run_id, headers)
        except CancelledError:
            raise
        except (psycopg.Error, OSError, ValueError):
            return _problem("unavailable", headers)

    def _read(self, sql, proof, run_id, headers):
        identity = current_session(sql, proof)
        if identity is None:
            return _problem("unauthenticated", headers)
        run = self.read_run(sql, identity.tenant_id, run_id)
        scope = _scope(run.get("scope")) if isinstance(run, dict) else None
        if (scope is None or run.get("data_level") != "L2" or identity.role is not Role.TRAINER
                or not identity.covers(scope)):
            return _problem("not_found", headers)
        rows = _query(sql, "SELECT * FROM app.int001_current_grant(%s,NULL)", (proof,))
        actor = Principal(identity.tenant_id, identity.user_id, identity.role, identity.session_id, identity.auth_epoch)
        resource = Resource(identity.tenant_id, "R12", run_id, scope[0], scope[1], None, "approved", "L2", group_id=scope[2])
        decisions = []
        now, = _query(sql, "SELECT clock_timestamp()", ())[0]
        for row in rows:
            grant = _policy_grant(row)
            if grant.grant_type is not GrantType.TEACH:
                continue
            result = authorize(principal=actor, resource=resource, action=Action.READ, purpose=_PURPOSE,
                as_of=now, features=_FLAGS, assignments=self.staff_reader(sql, proof), assignment_duty="trainer",
                grant=grant, resolve_audit_reference=lambda tenant, audit_ref, grant_ref: (
                    (tenant, audit_ref, grant_ref) == (grant.tenant_id, grant.audit_ref, grant.grant_id)),
                fresh_step_up=False, authority_current=None, artifact_parties=frozenset(),
                eligible_reviewers=frozenset(), record_event=decisions.append, individual=True)
            if result.decision is Decision.PERMIT and result.obligations.projection_profile == "P-TEACH-MIN":
                break
        else:
            return _problem("not_found", headers)
        results = run.get("results")
        if not isinstance(results, (list, tuple)):
            return _problem("unavailable", headers)
        projected = []
        for stored in results:
            membership = _uuid(stored.get("membership_id")) if isinstance(stored, dict) else None
            if membership is None:
                return _problem("unavailable", headers)
            row = {"membership_id": membership, "projection": "P-TEACH-MIN"}
            row.update({key: stored[key] for key in ("in_E", "in_K", "in_V", "attained") if type(stored.get(key)) is bool})
            projected.append(row)
        audited, = _query(sql, "SELECT app.int001_audit_teach_view(%s,%s,%s,%s,%s,%s)",
                          (proof, grant.grant_id, run_id, *scope))[0]
        return _response_list(projected) if audited else _problem("not_found", headers)


def current_grants(sql, proof):
    """Return session grants backed by a current governed approval."""
    return tuple(_policy_grant(row) for row in _query(
        sql, "SELECT * FROM app.int001_current_grant(%s,NULL)", (proof,),
    ))