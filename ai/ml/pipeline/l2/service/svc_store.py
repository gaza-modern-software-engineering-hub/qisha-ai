"""PostgreSQL implementations of the two seams of the v1.21 platform: the hash-bound document store and the canonical record store.

The platform addresses documents by path, for example ("tenants", t, "models", "M-x-v1.json"). Each path family maps to a typed table. A document is stored as its canonical
JSON text with its SHA-256 and re-verified on every read, exactly like the file store."""
import json
import re

import psycopg

import svc_db as db
import svc_paths  # noqa: F401
import q21_base as bs
import canon_schema as cs
import canon_store as st

SINGLE = {"config.json": "institution_config", "rights.json": "rights_records", "revocations.json": "revocation_records", "registry.json": "model_registry"}
FOLDERS = {"datasets": ("dataset_versions",), "models": ("model_versions", "model_artifacts"), "evaluations": ("evaluation_decisions", "evaluation_reservations"),
           "requests": ("training_requests",), "events": ("lifecycle_events",), "monitoring": ("monitoring_reports",), "updates": ("update_comparisons",)}


class ArtifactError(RuntimeError):
    """The artifact directory cannot be written or read."""


def route(parts):
    """path parts -> (table, tenant or None, key). Unknown paths are refused, never stored somewhere generic."""
    for p in parts:
        if not isinstance(p, str) or not bs.SAFE.match(p):
            raise bs.Denied("path_component_invalid")
    if parts[0] != "tenants":
        if parts[0] in ("platform.json", "clock.json", "public"):
            return "platform_documents", None, "/".join(parts)
        raise bs.Denied("path_unknown")
    tenant = parts[1]
    if len(parts) == 3:
        if parts[2] == "identity.json":
            return "tenants", tenant, tenant
        if parts[2] in SINGLE:
            return SINGLE[parts[2]], tenant, parts[2]
    elif len(parts) == 4 and parts[2] in FOLDERS:
        folder, name = parts[2], parts[3]
        if folder == "models":
            if name.endswith(".artifact.json"):
                return "model_artifacts", tenant, name[: -len(".artifact.json")]
            return "model_versions", tenant, name[: -len(".json")]
        if folder == "evaluations":
            if name.endswith(".reservation.json"):
                return "evaluation_reservations", tenant, name[: -len(".reservation.json")]
            return "evaluation_decisions", tenant, name[: -len(".json")]
        return FOLDERS[folder][0], tenant, name[: -len(".json")]
    raise bs.Denied("path_unknown")


def _file_name(table, key):
    suffix = {"model_artifacts": ".artifact.json", "evaluation_reservations": ".reservation.json"}.get(table, ".json")
    return key + suffix


def _decode(table, key, payload, digest):
    try:
        obj = json.loads(payload)
        ok = bs.sha(obj) == digest
    except (ValueError, TypeError, bs.Refused):
        ok = False
    if not ok:
        raise bs.Refused("file_altered_or_corrupt:" + _file_name(table, key))
    return obj


def _poisoned(x):
    if isinstance(x, float):
        return x != x or x in (float("inf"), float("-inf"))
    if isinstance(x, str):
        return "\x00" in x
    if isinstance(x, dict):
        return any(_poisoned(k) or _poisoned(v) for k, v in x.items())
    if isinstance(x, (list, tuple)):
        return any(_poisoned(v) for v in x)
    return False


class DbStore:
    """Same interface as q21_base.FileStore. Artifact bodies may be kept in an ArtifactStore; the table then holds the reference and the fingerprint."""

    def __init__(self, conn, artifacts=None):
        self.conn, self.artifacts, self.root = conn, artifacts, None

    def transaction(self):
        return self.conn.transaction()

    def _select(self, parts):
        table, tenant, key = route(parts)
        if table == "platform_documents":
            row = self.conn.execute("SELECT payload, payload_sha256 FROM qisha_ml.platform_documents WHERE doc_key = %s", (key,)).fetchone()
        elif table == "tenants":
            row = self.conn.execute("SELECT payload, payload_sha256 FROM qisha_ml.tenants WHERE tenant_id = %s", (tenant,)).fetchone()
        else:
            row = self.conn.execute("SELECT payload, payload_sha256 FROM qisha_ml.%s WHERE tenant_id = %%s AND doc_key = %%s" % table, (tenant, key)).fetchone()
        return table, tenant, key, row

    def exists(self, *parts):
        return self._select(parts)[3] is not None

    def read(self, parts, default=None, required=False):
        table, tenant, key, row = self._select(parts)
        if row is None:
            if required:
                raise bs.Refused("missing:" + "/".join(parts[-2:]))
            return default
        obj = _decode(table, key, row[0], row[1])
        if table == "model_artifacts" and self.artifacts is not None:
            return self.artifacts.load(tenant, obj["artifact_sha256"])
        return obj

    fence = None  # set by a worker: called before every registry write; it raises if the worker no longer owns its job

    def write(self, parts, obj, exclusive=False):
        table, tenant, key = route(parts)
        if self.fence is not None:
            self.fence(table)
        if table == "model_artifacts" and self.artifacts is not None:
            obj = {"artifact_sha256": self.artifacts.save(tenant, obj), "format": "canonical-json"}
        payload, digest = bs.canon(obj), bs.sha(obj)
        if table == "platform_documents":
            cols, vals, conflict = ["doc_key"], [key], "doc_key"
        elif table == "tenants":
            cols, vals, conflict = ["tenant_id"], [tenant], "tenant_id"
        else:
            cols, vals, conflict = ["tenant_id", "doc_key"], [tenant, key], "tenant_id, doc_key"
        sql = "INSERT INTO qisha_ml.%s AS d (%s, payload, payload_sha256) VALUES (%s)" % (table, ", ".join(cols), ", ".join(["%s"] * (len(cols) + 2)))
        if not exclusive:  # an identical rewrite changes nothing, so immutable rows are not touched
            sql += " ON CONFLICT (%s) DO UPDATE SET payload = EXCLUDED.payload, payload_sha256 = EXCLUDED.payload_sha256 WHERE d.payload IS DISTINCT FROM EXCLUDED.payload" % conflict
        try:
            self.conn.execute(sql, (*vals, payload, digest))
        except psycopg.errors.UniqueViolation as err:
            if err.diag.constraint_name == "one_active_model_per_objective":
                raise bs.Refused("single_active_invariant_violated") from None
            raise FileExistsError("/".join(parts)) from None
        except psycopg.errors.IntegrityConstraintViolation as err:
            raise bs.Refused("database_integrity:" + (err.diag.message_primary or "")[:80]) from None

    def names(self, *parts):
        if len(parts) != 3 or parts[0] != "tenants" or parts[2] not in FOLDERS:
            raise bs.Denied("path_unknown")
        out = []
        for table in FOLDERS[parts[2]]:
            rows = self.conn.execute("SELECT doc_key FROM qisha_ml.%s WHERE tenant_id = %%s" % table, (parts[1],)).fetchall()
            out += [_file_name(table, r[0]) for r in rows]
        return sorted(out)


class DbLocks:
    def __init__(self, conn):
        self.conn = conn

    def get(self, tenant):
        return db.advisory_lock(self.conn, "tenant:" + tenant)


class DbCanonicalStore(st.CanonicalStore):
    """The v1.20 ingestion rules unchanged; accepted and quarantined records are persisted. Records are insert-only, so a reader catches up from a sequence watermark
    (ingestion for one tenant is serialised by the tenant lock, therefore sequence order is commit order within a tenant)."""

    def __init__(self, conn):
        super().__init__()
        self.conn = conn
        self._seq = {}
        self._epoch = {}

    def sync(self, tenant):
        """Catches up from the watermark. Returns True when a governed deletion happened since this unit last looked: everything cached for the tenant is then dropped first."""
        reset = False
        epoch = self.conn.execute("SELECT count(*) FROM qisha_ml.deletion_receipts WHERE tenant_id = %s", (tenant,)).fetchone()[0]
        if self._epoch.get(tenant, epoch) != epoch:
            self.forget(tenant)
            reset = True
        self._epoch[tenant] = epoch
        rows = self.conn.execute("SELECT entity, ingest_key, content_sha, payload, seq FROM qisha_ml.canonical_records WHERE tenant_id = %s AND seq > %s ORDER BY seq",
                                 (tenant, self._seq.get(tenant, 0))).fetchall()
        for entity, key, sha, payload, seq in rows:
            record = json.loads(payload)
            if cs.content_sha(record) != sha:
                raise bs.Refused("canonical_record_altered")
            self._records.setdefault((tenant, entity), {})[key] = record
            self._digest[key] = sha
            self._seq[tenant] = seq
        return reset

    def forget(self, tenant):
        """Drops the in-memory copy of one tenant (after a governed deletion, or a rolled-back transaction); the database is the only truth."""
        for key in [k for k in self._records if k[0] == tenant]:
            for ingest_key in self._records.pop(key):
                self._digest.pop(ingest_key, None)
        self._seq.pop(tenant, None)
        self.quarantine = [q for q in self.quarantine if q.get("tenant_id") != tenant]

    def ingest(self, entity, record, as_tenant):
        self.sync(as_tenant)
        before = len(self.quarantine)
        if isinstance(record, dict) and record.get("tenant_id") == as_tenant and _poisoned(record):
            self._quarantine(entity, record, "INVALID", ["non_finite_number_or_nul_character"])  # would make the stored text unusable for the database
            result = "INVALID_QUARANTINED"
        else:
            result = super().ingest(entity, record, as_tenant)
        if result == "INGESTED":
            key = cs.ingest_key(entity, record)
            self.conn.execute("INSERT INTO qisha_ml.canonical_records (tenant_id, entity, ingest_key, content_sha, payload) VALUES (%s, %s, %s, %s, %s)",
                              (as_tenant, entity, key, self._digest[key], cs.canonical_json(record)))
        for q in self.quarantine[before:]:
            entity_name = q["entity"] if isinstance(q["entity"], str) and re.match(r"\A[a-z_]{1,40}\Z", q["entity"]) else "unknown"
            self.conn.execute("INSERT INTO qisha_ml.quarantine (tenant_id, entity, reason, errors) VALUES (%s, %s, %s, %s)", (as_tenant, entity_name, q["reason"], json.dumps(q["errors"])[:2000]))
        del self.quarantine[before:]
        return result

    def view(self, tenant_id):
        self.sync(tenant_id)
        return super().view(tenant_id)

    def load_quarantine(self, tenant):
        rows = self.conn.execute("SELECT entity, reason FROM qisha_ml.quarantine WHERE tenant_id = %s ORDER BY seq", (tenant,)).fetchall()
        self.quarantine = [{"tenant_id": tenant, "entity": e, "reason": r, "errors": []} for e, r in rows]
