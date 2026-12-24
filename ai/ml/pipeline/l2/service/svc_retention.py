"""Scheduled removal of model artifacts that lost their lineage (deleted or revoked data). Operator action, not reachable through HTTP; dry run unless execute=True.

Nothing happens without a policy file. A policy is TEST_ONLY (development and test) or APPROVED with an approval reference; the periods are the institution's decision, this
module invents none. An eligible artifact is first moved to <tenant>/.retention/ and deleted only after delete_after_seconds (null: never). A file referenced by any version that
is not revoked for lineage is left alone. Removing a model file is not machine unlearning: metrics, fingerprints and other derived records remain."""
import json
import os
import time
import uuid

import svc_paths  # noqa: F401
import svc_db as db
import q21_base as bs

SCHEMA = "qisha-ml-retention/1"
FOLDER = ".retention"


def check_policy(doc, environment):
    try:
        status, after = doc["status"], doc["revoked_artifacts"]["delete_after_seconds"]
        ok = doc["schema"] == SCHEMA and (after is None or (isinstance(after, int) and not isinstance(after, bool) and after >= 0))
        ok = ok and ((status == "APPROVED" and bool(doc.get("approval_ref"))) or (status == "TEST_ONLY" and environment != "production"))
    except (KeyError, TypeError):
        ok = False
    if not ok:
        raise bs.Refused("retention_policy_invalid_or_not_approved")
    return doc


def load_policy(path, environment):
    with open(path, encoding="utf-8") as f:
        return check_policy(json.load(f), environment)


def _revoked_for_lineage(record):
    return record.get("state") == "REVOKED" and any(h.get("to") == "REVOKED" and h.get("why") == "lineage_revoked" for h in record.get("state_history", []))


def _tenant(conn, root, tenant, after, execute, now):
    db.set_tenant(conn, tenant)
    versions = {k: json.loads(p) for k, p in conn.execute("SELECT doc_key, payload FROM qisha_ml.model_versions WHERE tenant_id = %s", (tenant,)).fetchall()}
    gone, kept = set(), set()
    for key, payload in conn.execute("SELECT doc_key, payload FROM qisha_ml.model_artifacts WHERE tenant_id = %s", (tenant,)).fetchall():
        digest = json.loads(payload)["artifact_sha256"]
        (gone if key in versions and _revoked_for_lineage(versions[key]) else kept).add(digest)
    tdir = os.path.join(root, tenant)
    held = os.path.join(tdir, FOLDER)
    rep = {"to_quarantine": [], "to_delete": [], "errors": []}
    for digest in sorted(gone - kept):
        source, target = os.path.join(tdir, digest + ".json"), os.path.join(held, digest + ".json")
        try:
            if os.path.isfile(source):
                rep["to_quarantine"].append(digest)
                if execute:
                    os.makedirs(held, exist_ok=True)
                    os.replace(source, target)
                    os.utime(target, (now, now))  # the retention clock starts at quarantine
            elif os.path.isfile(target) and after is not None and now - os.stat(target).st_mtime >= after:
                rep["to_delete"].append(digest)
                if execute:
                    os.remove(target)
        except OSError as err:
            rep["errors"].append(type(err).__name__)
    if any(rep.values()):
        conn.execute("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id, detail) VALUES (%s, 'operator:retention', 'artifact_retention', %s, %s, %s)",
                     (tenant, "executed" if execute else "dry_run", uuid.uuid4().hex, bs.canon({k: v[:50] for k, v in rep.items()})))
    return rep


def run(conn, artifact_root, policy, execute=False, now=None):
    now = time.time() if now is None else now
    out = {"status": "executed" if execute else "dry_run", "tenants": {}}
    names = [r[0] for r in conn.execute("SELECT tenant_id FROM qisha_ml.tenants ORDER BY tenant_id").fetchall()]
    for tenant in names:
        with db.advisory_lock(conn, "tenant:" + tenant):  # no publication of this tenant runs meanwhile
            out["tenants"][tenant] = _tenant(conn, os.path.abspath(artifact_root), tenant, policy["revoked_artifacts"]["delete_after_seconds"], execute, now)
    db.set_tenant(conn, "")
    return out
