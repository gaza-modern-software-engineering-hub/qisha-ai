"""Operator actions on keyed learner references (not reachable through HTTP): what is stored under which key, and upgrading unkeyed references. Never prints a key."""
import json
import os
import uuid

import svc_paths  # noqa: F401
import svc_db as db
import q21_base as bs
import q21_refs

TABLES = (("revocation_records", ("learners",)), ("evaluation_reservations", ("member_keys",)))


def admin_connection(url):
    return db.connect(url)


def _rows(conn, table):
    return [(t, k, json.loads(p)) for t, k, p in conn.execute("SELECT tenant_id, doc_key, payload FROM qisha_ml.%s ORDER BY tenant_id, doc_key" % table).fetchall()]


def _kind(ref):
    return ref.split(":")[1] if ref.startswith(q21_refs.MARKS) else "unkeyed"


def status(url, settings):
    ring = q21_refs.load(os.environ.get("ML_LEARNER_REF_KEY_FILE"))
    counts = {}
    with db.connect(url) as conn:
        for table, fields in TABLES:
            for _, _, doc in _rows(conn, table):
                for field in fields:
                    for ref in doc.get(field, []):
                        counts[_kind(ref)] = counts.get(_kind(ref), 0) + 1
    return {"configured_key_ids": sorted(ring.ids()) if ring else [], "active_key_id": ring.active if ring else None, "references": counts}


def upgrade_refs(url, settings):
    """Wraps every unkeyed reference with the active key. One transaction. Needs the schema owner or an administrator: consumed reservations are otherwise final.
    Stop the API and the workers first."""
    import svc_admin
    p = svc_admin.platform(url, settings)
    conn, done = p.conn, 0
    try:
        if p.refs is None or not p._usable(p.refs.active):
            raise bs.Refused(q21_refs.UNAVAILABLE)
        rls = ("tenants",) + tuple(t for t, _ in TABLES)
        with conn.transaction():
            for t in rls:
                conn.execute("ALTER TABLE qisha_ml.%s NO FORCE ROW LEVEL SECURITY" % t)
            conn.execute("ALTER TABLE qisha_ml.evaluation_reservations DISABLE TRIGGER evaluation_reservations_final")
            per_tenant = {}
            for table, _ in TABLES:
                for tenant, key, doc in _rows(conn, table):
                    changed = []

                    def wrap(ref):
                        if ref.startswith(q21_refs.MARKS):
                            return ref
                        changed.append(ref)
                        return p.refs.keyed(p.refs.active, tenant, ref)

                    if table == "revocation_records":
                        log = [dict(e, ids=sorted(map(wrap, e["ids"]))) if e.get("scope") == "learners" else e for e in doc.get("log", [])]
                        before = len(changed)
                        new = dict(doc, learners=sorted(map(wrap, doc.get("learners", []))), log=log)
                        counted = len(changed) - before
                    else:
                        new = dict(doc, member_keys=sorted(map(wrap, doc.get("member_keys", []))))
                        counted = len(changed)
                    if changed:
                        conn.execute("UPDATE qisha_ml.%s SET payload = %%s, payload_sha256 = %%s WHERE tenant_id = %%s AND doc_key = %%s" % table, (bs.canon(new), bs.sha(new), tenant, key))
                        per_tenant[tenant] = per_tenant.get(tenant, 0) + counted
                        done += counted
            for tenant, n in per_tenant.items():
                db.set_tenant(conn, tenant)
                conn.execute("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id, detail) VALUES (%s, 'operator:keys', 'upgradeLearnerRefs', "
                             "'executed', %s, %s)", (tenant, uuid.uuid4().hex, bs.canon({"references": n, "key_id": p.refs.active})))
            conn.execute("ALTER TABLE qisha_ml.evaluation_reservations ENABLE TRIGGER evaluation_reservations_final")
            for t in rls:
                conn.execute("ALTER TABLE qisha_ml.%s FORCE ROW LEVEL SECURITY" % t)
        return {"upgraded": done}
    finally:
        conn.close()
