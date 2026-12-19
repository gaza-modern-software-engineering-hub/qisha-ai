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
from hashlib import sha256
from json import dumps

from qisha.modules.m02.ports import import_access
from qisha.modules.m06.ports import ingest_committed
from qisha.modules.m12.ports import append_import_event

from .destination import resolve_destination
from .http import application
from .storage import Store
from .validation import validate_observation
from .worker import perform


def destination_snapshot(actor, scope, definitions, roster_snapshot, headers,
                         target, policy, as_of, *, validation):
    """Resolve and freeze the destination persisted on the batch."""
    versions, roster = resolve_destination(
        actor, scope, definitions, roster_snapshot, headers, target, policy, as_of)
    snapshot = {
        "scope": dict(scope),
        "target": target,
        "policy": policy,
        "versions": versions,
        "roster_status": roster.get("status"),
        "validation": validation,
    }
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
    findings = [
        validate_observation(
            row,
            eligible=spec["eligible"],
            instrument=tuple(spec["instrument"]),
            occurrences=spec["occurrences"],
            items=set(spec["items"]),
            assessors=set(spec["assessors"]),
            bounds=tuple(spec["bounds"]),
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
                  "diagnostics": "read", "quarantine": "read", "file": "upload"}.get(action, action)
        return store if access.permit(scope, mapped) else None
    return authenticate


def create_import_profile(*, connect, authority, current, authenticate,
                          resolve_scope, upload_context, parse_number,
                          resolve_destination=None):
    """Return (store, wsgi_app, run_worker) wired end to end."""
    store = Store(connect, authority, append_import_event, current)
    app = application(authenticate, resolve_scope, upload_context,
                      resolve_destination=resolve_destination)

    def run_worker(db, proof, job, worker_current):
        return perform(db, proof, job, worker_current, make_validate_rows(parse_number),
                       ingest_committed, append_import_event)

    return store, app, run_worker


__all__ = ["authenticate_from_access", "create_import_profile",
           "destination_snapshot", "make_validate_rows",
           "import_access"]
