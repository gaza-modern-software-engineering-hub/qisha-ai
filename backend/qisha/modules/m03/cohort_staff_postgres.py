"""M03 staff-assignment routes and facts for the integrated PostgreSQL profile."""

from concurrent.futures import CancelledError
from contextlib import contextmanager
from datetime import timedelta
from re import fullmatch
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row, tuple_row

from qisha.modules.m02.ports import StaffAssignmentView, postgres_current_session, postgres_request_context
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome

from .cohort_staff_http import _JSON, _etag, _problem, _reason, _schema
from .cohort_staff_sqlite import STAFF_FIELDS, assignment_values, timestamp, utc_text
from .program_create_http import _Rejected, _uuid
from .program_create_postgres import _DATABASE, _DSN_KEYS, _LOGIN, _LOOPBACK, _StorageUnavailable, _verify_runtime
from .program_read_http import _page, _parse_query, _read_cursor


_COLLECTION = r"/api/v1/cohorts/([^/]+)/staff-assignments"
_REVOKE = r"/api/v1/staff-assignments/([^/]+)/revoke"
_DUTIES = frozenset({"manager", "trainer", "me", "reviewer", "assessor"})


def _staff_projection(row):
    projected = {name: row[name] for name in STAFF_FIELDS}
    for field in ("valid_from", "valid_to", "revoked_at"):
        if projected[field] is not None:
            projected[field] = utc_text(timestamp(projected[field]))
    if "group_id" in row:
        projected["group_id"] = row["group_id"]
    return projected


class PostgresStaffAssignmentReader:
    """Supply current staff duty facts for the session's own tenant and user."""

    def __init__(self, sql, session_proof):
        self._sql = sql
        self._session_proof = session_proof

    def assignments(self, *, tenant_id, user_id, as_of):
        with self._sql.cursor(row_factory=tuple_row) as cursor:
            rows = cursor.execute("SELECT * FROM app.int001_staff_assignments(%s)",
                                  (self._session_proof,)).fetchall()
        return tuple(
            StaffAssignmentView(tenant_id, user_id, str(program), str(cohort), duty, start, end,
                                revoked, group_id=str(group) if group else None)
            for tenant, user, program, cohort, duty, start, end, revoked, group in rows
            if (str(tenant), str(user)) == (tenant_id, user_id)
            and start <= as_of and (end is None or as_of < end)
        )


    def lock_current_manager_assignment(self, *, tenant_id, user_id, program_id, cohort_id):
        """Hold the exact manager duty against revocation through the private transaction."""
        with self._sql.cursor(row_factory=tuple_row) as cursor:
            cursor.execute("""
                SELECT id FROM core.staff_assignment
                WHERE (tenant_id, user_id, program_id, cohort_id) = (%s, %s, %s, %s)
                  AND duty = 'manager' AND group_id IS NULL AND revoked_at IS NULL
                  AND validity @> clock_timestamp()
                ORDER BY id
                FOR SHARE
                """, (tenant_id, user_id, program_id, cohort_id))
            return bool(cursor.fetchall())


class _PostgresCohortStaffHandler:
    def __init__(self, dsn, port, resolve_db_proof, session_policy, record_denial, clock, cursor_key, replay_ttl):
        self.dsn = dsn
        self.port = port
        self.resolve_db_proof = resolve_db_proof
        self.session_policy = session_policy
        self.record_denial = record_denial
        self.clock = clock
        self.cursor_key = cursor_key
        self.replay_ttl = replay_ttl

    @contextmanager
    def _bound(self, db_proof):
        with psycopg.connect(self.dsn, hostaddr=_LOOPBACK, row_factory=dict_row) as sql:
            sql.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _verify_runtime(sql, self.port)
            try:
                sql.execute("SELECT app.bind_session(%s)", (db_proof,))
            except psycopg.errors.InsufficientPrivilege:
                raise _Rejected("unauthenticated") from None
            yield sql

    def __call__(self, method, path, headers, body=None):
        headers, proof, csrf, policy_version = postgres_request_context(headers, self.session_policy)
        if headers is None or type(path) is not str or type(method) is not str:
            return _problem("malformed_request", headers or {})
        route, _, query = path.partition("?")
        revoke = fullmatch(_REVOKE, route)
        collection = fullmatch(_COLLECTION, route)
        match = revoke or collection
        if match is None:
            return _problem("not_found", headers)
        allowed = ("POST",) if revoke else ("GET", "POST")
        if method not in allowed:
            status, response_headers, problem = _problem("method_not_allowed", headers)
            return status, {**response_headers, "Allow": ", ".join(allowed)}, problem
        identity = None
        attempt = str(uuid4())
        operation = "P-14" if revoke else "P-12" if method == "GET" else "P-13"
        try:
            if not proof:
                raise _Rejected("unauthenticated")
            db_proof = self.resolve_db_proof(proof)
            if type(db_proof) is not str or not db_proof or len(db_proof) > 256 or "\x00" in db_proof:
                raise _Rejected("unauthenticated")
            # The preflight gives ordinary session errors priority over request
            # validation. Release its shared lock before taking the writer fence.
            with self._bound(db_proof) as sql:
                identity = postgres_current_session(sql, proof)
                if identity is None:
                    raise _Rejected("unauthenticated")
                identifier = _uuid(match[1])
                if identifier is None:
                    raise _Rejected("not_found")
                if method == "GET":
                    if body is not None:
                        raise _Rejected("malformed_request")
                    return self._list(sql, proof, identity, identifier, query, attempt, policy_version)
            if not csrf:
                raise _Rejected("csrf_rejected")
            if query:
                raise _Rejected("unknown_parameter")
            if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                raise _Rejected("unsupported_media_type")
            with self._bound(db_proof) as sql:
                row = (self._revoke(sql, proof, csrf, identifier, headers, body, attempt) if revoke
                       else self._create(sql, proof, csrf, identifier, headers, body, attempt))
                if code := row.get("code"):
                    raise _Rejected(code)
                projection = _staff_projection(row["row"])
                response_headers = {**_JSON, "ETag": _etag(projection)}
                if row["replayed"]:
                    response_headers["Idempotent-Replayed"] = "true"
            return 200 if revoke else 201, response_headers, projection
        except _Rejected as error:
            if identity is not None:
                try:
                    event = AuditEvent(event_id=attempt, occurred_at=self.clock(), event_type="cohort.access_denied",
                                       tenant_id=identity.tenant_id, actor_id=identity.user_id,
                                       actor_role=identity.role.value, resource_type="R04", resource_id=None,
                                       action=operation, outcome=AuditOutcome.DENIED, reason_code=error.code,
                                       policy_version=policy_version, reference=None, before_reference=None,
                                       after_reference=None, coi_result=None)
                    if self.record_denial(event) is False:
                        return _problem("unavailable", headers, attempt_id=attempt)
                except CancelledError:
                    raise
                except Exception:
                    return _problem("unavailable", headers, attempt_id=attempt)
            return _problem(error.code, headers, error.errors, attempt_id=attempt)
        except CancelledError:
            raise
        except (psycopg.Error, _StorageUnavailable, ValueError, OSError):
            # An interrupted COMMIT can already have persisted a success.
            # A P-13 retry is ordered by the durable scope-bound receipt.
            return _problem("unavailable", headers, attempt_id=attempt)

    def _list(self, sql, proof, identity, cohort, query, attempt, policy_version):
        binding = (identity.tenant_id, identity.user_id, identity.session_id, identity.auth_epoch,
                   identity.role.value, "P-12", cohort)
        try:
            limit, _, cursor = _parse_query(query, {"limit", "cursor"})
            after = _read_cursor(self.cursor_key, binding, cursor) if cursor is not None else None
        except KeyError:
            raise _Rejected("unknown_parameter") from None
        except ValueError:
            raise _Rejected("malformed_request") from None
        result = sql.execute("SELECT app.int001_list_staff(%s, %s, %s, %s) AS result",
                             (proof, cohort, after, limit + 1)).fetchone()["result"]
        if code := result.get("code"):
            raise _Rejected(code)
        rows = [_staff_projection(row) for row in result["rows"]]
        return _page(rows, limit=limit, key=self.cursor_key, binding=binding,
                     meta={"privacy_level": "L2", "synthetic": True, "request_id": attempt,
                           "policy_version": policy_version})

    def _create(self, sql, proof, csrf, cohort, headers, body, attempt):
        _schema(body, ("user_id", "duty", "valid_from"), ("valid_to", "group_id"))
        group = _uuid(body.get("group_id"))
        values = assignment_values(body, _DUTIES)
        if (values is None or ("valid_to" in body and body["valid_to"] is None)
                or ("group_id" in body and group is None)):
            raise _Rejected("validation_failed")
        key = _uuid(headers.get("idempotency-key"))
        if key is None:
            raise _Rejected("malformed_request")
        return sql.execute("""
            SELECT app.int001_create_staff(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) AS result
        """, (proof, csrf, cohort, group, values["user_id"], values["duty"], timestamp(values["valid_from"]),
              timestamp(values["valid_to"]), key, attempt, self.replay_ttl)).fetchone()["result"]

    @staticmethod
    def _revoke(sql, proof, csrf, identifier, headers, body, attempt):
        reason = _reason(body, {"admin_revoke"})
        etag = headers.get("if-match", "").strip()
        match = fullmatch(rf'"{identifier}:([1-9][0-9]{{0,9}})"', etag)
        version = int(match[1]) if match else -1 if etag else None
        if version is not None and version > 2147483647:
            version = -1
        return sql.execute("SELECT app.int001_revoke_staff(%s, %s, %s, %s, %s, %s, %s) AS result",
                           (proof, csrf, identifier, version, reason["code"], attempt, reason.get("note"))).fetchone()["result"]


def create_postgres_cohort_staff_handler(*, application_dsn, resolve_db_proof, session_policy,
                                         record_denial, clock, cursor_key, replay_ttl=timedelta(minutes=5)):
    """Compose the existing P-12, P-13 and P-14 routes for disposable L2 PostgreSQL."""
    settings = conninfo_to_dict(application_dsn)
    port = settings.get("port", "")
    if (settings.get("host") != _LOOPBACK or settings.get("dbname") != _DATABASE or settings.get("user") != _LOGIN
            or fullmatch(r"[0-9]{1,5}", port) is None or not 1 <= int(port) <= 65535 or int(port) == 5432
            or set(settings) - _DSN_KEYS):
        raise ValueError("Expected the disposable F05-03 application connection")
    if type(cursor_key) is not bytes or len(cursor_key) < 32 or not all(map(callable, (resolve_db_proof, record_denial, clock))):
        raise ValueError("A stable cursor key and trusted session, clock and audit ports are required")
    if not isinstance(replay_ttl, timedelta) or replay_ttl <= timedelta(0):
        raise ValueError("Local replay TTL must be positive")
    return _PostgresCohortStaffHandler(application_dsn, int(port), resolve_db_proof, session_policy,
                                      record_denial, clock, cursor_key, replay_ttl)
