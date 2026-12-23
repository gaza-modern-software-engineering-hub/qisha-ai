"""Artifact reconciliation (operator action, not reachable through HTTP).

Why it is needed: a model artifact is written to the filesystem BEFORE its database row is committed. The two are not atomic. If the transaction rolls back or the process dies in
between, an unreferenced ("orphan") file remains. It is harmless to serving (everything is looked up through the database) but it accumulates, and a naive cleaner could delete a
file that a concurrent publication is about to reference. This module never claims cross-system atomicity; it makes the leftover state safe to clean up.

Rules:
  * dry run is the default; nothing changes without execute=True;
  * a file referenced by a model_artifacts row is NEVER moved or deleted; a referenced file whose content no longer matches its name is reported (corrupt), never touched;
  * an unreferenced file younger than `grace_seconds` is left alone (it may belong to a publication in flight; save() refreshes the file time when it re-uses an existing file);
  * an old unreferenced file is QUARANTINED (moved to <tenant>/.quarantine/), not deleted. If a row referencing it appears later, the next run restores it; quarantined files that stay
    unreferenced for `purge_after_seconds` are then deleted. The reference is re-checked immediately before every move or delete;
  * leftover temporary files older than the grace period are removed;
  * one run at a time (database advisory lock); repeated runs are idempotent;
  * every tenant gets an audit_log row (dry run or executed) with counts and digests; tenants are processed one at a time and only that tenant's directory and rows are read."""
import json
import os
import re
import time
import uuid

import svc_paths  # noqa: F401
import svc_db as db
import q21_base as bs

DIGEST_FILE = re.compile(r"^[0-9a-f]{64}\.json$")
TMP_FILE = re.compile(r"^[0-9a-f]{64}\.json\.tmp-[0-9a-f]+$")
QUARANTINE = ".quarantine"


def _references(conn, tenant):
    out = set()
    for (payload,) in conn.execute("SELECT payload FROM qisha_ml.model_artifacts WHERE tenant_id = %s", (tenant,)).fetchall():
        try:
            out.add(json.loads(payload)["artifact_sha256"])
        except (ValueError, KeyError, TypeError):
            continue  # a malformed reference row is not a reason to delete anything; it is simply not counted
    return out


def _intact(path, digest):
    try:
        with open(path, encoding="utf-8") as f:
            return bs.sha(json.load(f)) == digest
    except (OSError, ValueError):
        return False


def _tenant(conn, root, tenant, execute, grace, purge_after, now):
    db.set_tenant(conn, tenant)
    refs = _references(conn, tenant)
    tdir = os.path.join(root, tenant)
    qdir = os.path.join(tdir, QUARANTINE)
    rep = {"tenant": tenant, "referenced_ok": 0, "referenced_corrupt": [], "referenced_missing": [], "in_grace": 0, "orphans": [], "quarantined": [], "restored": [], "purged": [],
           "tmp_removed": [], "errors": []}
    present = set()
    if os.path.isdir(tdir):
        for entry in os.scandir(tdir):
            if entry.is_symlink() or not entry.is_file():
                continue
            name, age = entry.name, now - entry.stat().st_mtime
            if TMP_FILE.match(name):
                if age >= grace:
                    rep["tmp_removed"].append(name)
                    if execute:
                        _safe(rep, os.remove, entry.path)
            elif DIGEST_FILE.match(name):
                digest = name[:-5]
                present.add(digest)
                if digest in refs:
                    if _intact(entry.path, digest):
                        rep["referenced_ok"] += 1
                    else:
                        rep["referenced_corrupt"].append(digest)
                elif age < grace:
                    rep["in_grace"] += 1
                else:
                    rep["orphans"].append(digest)
                    if execute and digest not in _references(conn, tenant) and _still_old(entry.path, now, grace):  # re-check reference AND age right before acting
                        os.makedirs(qdir, exist_ok=True)
                        if _safe(rep, os.replace, entry.path, os.path.join(qdir, name)):
                            _safe(rep, os.utime, os.path.join(qdir, name), (now, now))  # the quarantine clock starts now
                            rep["quarantined"].append(digest)
    if os.path.isdir(qdir):
        for entry in os.scandir(qdir):
            if entry.is_symlink() or not entry.is_file() or not DIGEST_FILE.match(entry.name):
                continue
            digest = entry.name[:-5]
            if digest in refs:  # a later publication referenced it: bring it back
                present.add(digest)
                if execute and not os.path.exists(os.path.join(tdir, entry.name)) and _safe(rep, os.replace, entry.path, os.path.join(tdir, entry.name)):
                    rep["restored"].append(digest)
            elif now - entry.stat().st_mtime >= purge_after:
                if execute and digest not in _references(conn, tenant) and _safe(rep, os.remove, entry.path):
                    rep["purged"].append(digest)
    rep["referenced_missing"] = sorted(refs - present)
    audit = {k: (len(v) if isinstance(v, list) else v) for k, v in rep.items() if k != "tenant"}
    audit.update({k: rep[k][:50] for k in ("referenced_corrupt", "referenced_missing", "orphans", "quarantined", "restored", "purged")})
    conn.execute("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id, detail) VALUES (%s, %s, %s, %s, %s, %s)",
                 (tenant, "operator:reconcile", "artifact_reconcile", "executed" if execute else "dry_run", uuid.uuid4().hex, bs.canon(audit)))
    return rep


def _still_old(path, now, grace):
    """A publication that re-uses this file refreshes its time after the directory was listed; such a file must stay."""
    try:
        return now - os.stat(path).st_mtime >= grace
    except OSError:
        return False


def _safe(rep, fn, *args):
    try:
        fn(*args)
        return True
    except OSError as err:
        rep["errors"].append("%s:%s" % (getattr(fn, "__name__", "op"), type(err).__name__))
        return False


def reconcile(conn, artifact_root, tenant=None, execute=False, grace_seconds=3600, purge_after_seconds=7 * 86400, clock=time.time):
    root = os.path.abspath(artifact_root)
    with db.try_advisory_lock(conn, "artifact-reconcile") as got:
        if not got:
            return {"status": "busy", "tenants": []}
        names = [tenant] if tenant else [r[0] for r in conn.execute("SELECT tenant_id FROM qisha_ml.tenants ORDER BY tenant_id").fetchall()]
        for n in names:
            if not isinstance(n, str) or not bs.SAFE.match(n):
                raise bs.Denied("tenant_invalid")
        now = clock()
        return {"status": "executed" if execute else "dry_run", "tenants": [_tenant(conn, root, n, execute, grace_seconds, purge_after_seconds, now) for n in names]}
