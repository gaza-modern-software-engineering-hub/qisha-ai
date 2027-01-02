"""Composition root for S1-BL-025 secure import.

Wires the R10 access adapter, destination resolution (M04 snapshot + M03
frozen roster), T-08 business validation, transactional storage, the HTTP
adapter and the lease-bound worker so no part of the slice is dead code.
The resolved destination is persisted on the batch at creation; the worker
validates against that persisted destination, never a re-resolved one.

Scope limit (documented decision): M06 commit performs the secure linkage
of committed rows only. Writing detailed measurement values is outside
S1-BL-025.
"""
from contextvars import ContextVar
from datetime import date
from hashlib import sha256
from json import dumps

from qisha.modules.m02.ports import (
    ImportRequestRejected, bind_postgres_import_request, import_access, postgres_request_context,
)
from qisha.modules.m06.ports import ingest_committed
from qisha.modules.m12.ports import append_import_event

from .destination import resolve_destination
from .http import application
from .quarantine import QuarantineError, parse_quarantine_command
from .storage import Store
from .validation import validate_observation
from .worker import perform


def destination_snapshot(actor, scope, definitions, roster_snapshot, headers,
                         target, policy, as_of, *, resolve_assessment_context, instrument_id=None):
    """Resolve and freeze the destination persisted on the batch."""
    versions, validation = resolve_destination(
        actor, scope, definitions, roster_snapshot, headers, target, policy, as_of, instrument_id=instrument_id)
    context = resolve_assessment_context(actor, scope, versions, as_of)
    if not isinstance(context, dict) or set(context) != {"occurrences", "assessors", "separator"}:
        raise PermissionError
    snapshot = {
        "scope": dict(scope),
        "target": target,
        "policy": policy,
        "versions": versions,
        "as_of": as_of.isoformat(),
        "validation": {**validation, **context},
    }
    if validation.get("measurement_mode") == "raw_units":
        snapshot.pop("target")
        snapshot.update(instrument=instrument_id, measurement_mode="raw_units")
    # Fail closed unless the whole destination is canonical JSON: what is
    # persisted and digested must be exactly what the worker later reads.
    dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return snapshot


def make_validate_rows(parse_number):
    """Bind the exact-number parser (M15 port) into the worker validator."""
    return lambda db, batch, rows, destination: _validate_rows(
        parse_number, db, batch, rows, destination)


def _validate_rows(parse_number, db, batch, rows, destination):
    """Worker validation port bound to the persisted destination."""
    if not isinstance(destination, dict) or "validation" not in destination:
        raise PermissionError("batch has no persisted destination")
    spec = destination["validation"]
    if spec.get("bounds") is None and (spec.get("measurement_mode") != "raw_units"
            or not isinstance(spec.get("raw_unit"), str) or not spec["raw_unit"].strip()):
        raise PermissionError("approved_raw_unit_required")
    findings = [
        validate_observation(
            row,
            eligible=spec["eligible"],
            instrument=tuple(spec["instrument"]),
            occurrences=spec["occurrences"],
            items=set(spec["items"]),
            assessors=set(spec["assessors"]),
            bounds=tuple(spec["bounds"]) if spec["bounds"] is not None else None,
            **({"raw_unit": spec.get("raw_unit")} if spec["bounds"] is None
               and spec.get("measurement_mode") == "raw_units" else {}),
            parse=parse_number,
            separator=spec.get("separator", "."),
        )
        for row in rows
    ]
    digest = sha256(dumps(destination, sort_keys=True,
                          separators=(",", ":")).encode()).hexdigest()
    return findings, {"destination_digest": digest}


def authenticate_from_access(access_factory, store, resolve_scope):
    """Adapt the M02 R10 access adapter to the HTTP authenticate port.

    ``access_factory(env)`` builds an ``import_access`` adapter for the
    request; the store is handed to the HTTP layer only when the adapter
    permits the action in the resolved scope.
    """
    def authenticate(env, action, batch):
        access = access_factory(env)
        scope = resolve_scope(env, batch)
        mapped = {"summary": "read", "records": "read",
                  "diagnostics": "read", "job": "read", "file": "upload"}.get(action, action)
        return store if access.permit(scope, mapped) else None
    return authenticate


def create_import_profile(*, connect, authority, current, authenticate,
                          resolve_scope, upload_context, parse_number, session_policy,
                          resolve_destination, destination_authorities,
                          quarantine_access_factory=None):
    """Compose HTTP and worker with transaction-bound M04/M03 authority readers.

    The destination resolver selects IDs and the effective date. The authority
    binding supplies the actor, M04 and M03 readers, and assessment context on
    the caller's transaction. The profile computes the validation fields.
    I-13 is opt-in for the guarded PostgreSQL reference profile. Its access
    factory must create the current M01/M02 import adapter for each request.
    """
    request = ContextVar("import_request")

    def bind(db, scope, action):
        actor = authority(db, scope, action)
        env = request.get(None)
        if env is None or not bind_postgres_import_request(db, env, session_policy):
            return None
        return actor

    def verify_destination(db, tenant, actor, selection):
        if not isinstance(selection, dict):
            raise PermissionError
        try:
            scope = selection["scope"]
            if scope["tenant_id"] != tenant:
                raise PermissionError
            bindings = destination_authorities(db, tenant, actor)
            return destination_snapshot(
                scope=scope, target=selection.get("target"), policy=selection["policy"],
                instrument_id=selection.get("instrument"),
                as_of=date.fromisoformat(selection["as_of"]), **bindings,
            )
        except (KeyError, ValueError, TypeError) as error:
            raise PermissionError from error

    store = Store(connect, bind, append_import_event, current,
                  verify_destination=verify_destination)
    def authorized_store(env, action, batch):
        return store if authenticate(env, action, batch) else None

    def escalate_case(env, case):
        headers = {name: env[key] for name, key in (
            ("cookie", "HTTP_COOKIE"), ("origin", "HTTP_ORIGIN"),
            ("referer", "HTTP_REFERER"), ("sec-fetch-site", "HTTP_SEC_FETCH_SITE"),
            ("x-csrf-token", "HTTP_X_CSRF_TOKEN"),
        ) if key in env}
        _, proof, csrf, _ = postgres_request_context(headers, session_policy)
        if not proof:
            raise QuarantineError(401, "unauthenticated")
        try:
            access = quarantine_access_factory(env)
        except ImportRequestRejected as error:
            raise QuarantineError(403 if error.code == "csrf_rejected" else 401, error.code) from None
        if not csrf:
            raise QuarantineError(403, "csrf_rejected")
        scope = resolve_scope(env, case)
        if not access.permit_quarantine_escalation(scope, case):
            raise PermissionError
        command = parse_quarantine_command(env, "escalate")
        return store.escalate_case(scope, case, command, proof=proof, csrf=csrf)

    dispatch = application(
        authorized_store, resolve_scope, upload_context, resolve_destination=resolve_destination,
        escalate_case=escalate_case if quarantine_access_factory is not None else None,
    )

    def app(env, start_response):
        token = request.set(env)
        try:
            return dispatch(env, start_response)
        finally:
            request.reset(token)

    def run_worker(db, proof, job, worker_current):
        return perform(db, proof, job, worker_current, make_validate_rows(parse_number),
                       ingest_committed, append_import_event, verify_destination=verify_destination)

    return store, app, run_worker


__all__ = ["authenticate_from_access", "create_import_profile",
           "destination_snapshot", "make_validate_rows",
           "import_access"]
