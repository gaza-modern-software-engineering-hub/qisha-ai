"""The v1.21 platform on PostgreSQL. Domain rules are inherited; this class only adds: the persistent seams, the real-serving guard, deferred denial audit and job hooks."""
import time
import contextlib
import json
import os

import svc_db as db
import svc_obs as obs
import svc_paths  # noqa: F401
import q21_base as bs
import q21_refs
import svc_ledger
import q21_platform as pl
from svc_artifacts import LocalArtifactStore
from svc_store import DbCanonicalStore, DbLocks, DbStore

SYNTHETIC_BLOCK = "synthetic_evidence_model_not_servable_in_real_mode"

QUOTA_RECOUNT = 60.0
_QUOTA = {}  # (database, tenant) -> (upper estimate of stored rows, when they were last counted); shared by the pool of one process


class ServicePlatform(pl.Platform):
    def __init__(self, conn, settings):
        self.conn, self.settings = conn, settings
        self.denials = []
        self.on_event = None
        store = self.db_store = DbStore(conn, LocalArtifactStore(settings.artifact_root))
        super().__init__(None, settings.policy, store=store, canon=DbCanonicalStore(conn), locks=DbLocks(conn))
        self.refs = q21_refs.load(os.environ.get("ML_LEARNER_REF_KEY_FILE"))  # PROPOSAL: unset means disabled
        self.ledger = svc_ledger.Ledger.from_env()  # unset means disabled
        self._exempt = 0
        self._batch = False

    # -- restore gate and deletion ledger -----------------------------------------------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def _ungated(self):
        """For the operations that bring a restored database up to date."""
        self._exempt += 1
        try:
            yield
        finally:
            self._exempt -= 1

    def _auth(self, ctx, tenant_id=None, roles=None):
        t = super()._auth(ctx, tenant_id, roles)
        if self.ledger is not None and not self._exempt and self.pending(t):
            raise db.Unavailable("restore_reconciliation_required")
        return t

    def _entries(self, t=None):
        try:
            return self.ledger.entries(t)
        except bs.Refused as err:
            raise db.Unavailable(str(err)) from None

    def _record(self, entry):
        """Written before the database commits: a crash leaves at worst an entry to be applied again, never a deletion the ledger does not know."""
        if self.ledger is None:
            return
        with db.advisory_lock(self.conn, "deletion-ledger"):
            if any(all(e.get(k) == v for k, v in entry.items()) for e in self._entries(entry["tenant"])):
                return
            try:
                self.ledger.append(entry)
            except (OSError, bs.Refused):
                raise db.Unavailable(svc_ledger.UNAVAILABLE) from None

    def pending(self, t):
        """Ledger entries of this tenant that the database does not show."""
        out, doc = [], None
        for e in self._entries(t):
            if e["kind"] == "deletion":
                done = self.conn.execute("SELECT 1 FROM qisha_ml.deletion_receipts WHERE tenant_id = %s AND category = %s AND job_id = %s AND schedule_version_ref = %s",
                                         (t, e["category"], e["job_id"], e["schedule_version_ref"])).fetchone() is not None
            else:
                doc = self._revocations(t) if doc is None else doc
                held = set(doc[e["scope"]])
                done = all(i in held or (e["scope"] == "learners" and not i.startswith(q21_refs.MARKS) and held & set(self._candidates(t, i))) for i in e["ids"])
            if not done:
                out.append(e)
        return out

    def apply(self, t, e):
        with self._ungated():
            if e["kind"] == "deletion":
                self.delete_learner_data(self.context(t, "operator-restore", [pl.PLAT_REV]), e["category"], e["job_id"], e["schedule_version_ref"])
                return
            rv = self._revocations(t)
            rv[e["scope"]] = sorted(set(rv[e["scope"]]) | set(e["ids"]))
            rv["log"].append({"scope": e["scope"], "ids": sorted(e["ids"]), "reason": "REAPPLIED_AFTER_RESTORE", "tick": self.clock(), "by": "operator-restore"})
            self.fs.write(("tenants", t, "revocations.json"), rv)
            self._event(t, "REVOCATION", actor_role="platform_operator", scope=e["scope"], count=len(e["ids"]), reason="REAPPLIED_AFTER_RESTORE")
            self._propagate_revocation(t)

    def revoke(self, ctx, scope, ids, reason, tenant_id=None):
        with self._ungated():
            out = super().revoke(ctx, scope, ids, reason, tenant_id)
        t = ctx.tenant
        self._record({"tenant": t, "kind": "revocation", "scope": scope, "ids": sorted(self._learner_ref(t, i) for i in ids) if scope == "learners" else sorted(ids)})
        return out

    # -- serving guard ----------------------------------------------------------------------------------------------------------------------------------------------
    def _gates(self, t, rec, activation=False):
        why, pipe, el = super()._gates(t, rec, activation)
        if self.settings.serving_mode != "synthetic_demo" and rec.get("simulated", True):
            why = sorted(set(why) | {SYNTHETIC_BLOCK})
        return why, pipe, el

    def readiness(self, ctx, objective_name, tenant_id=None):
        r = super().readiness(ctx, objective_name, tenant_id)
        if self.settings.serving_mode != "synthetic_demo" and r.get("state") == "MODEL_ELIGIBLE":
            r = dict(r, state="MODEL_UNAVAILABLE", reasons=sorted(set(r.get("reasons", [])) | {SYNTHETIC_BLOCK}), model_version=None)
        return r

    # -- persistence details ----------------------------------------------------------------------------------------------------------------------------------------
    def _log_prediction(self, t, objective_name, key, score, threshold):
        """Append-only and without the tenant lock, so that a running training job never blocks a prediction. It does share one lock with governed deletion: a row is
        written only while no deletion is running, and only if none has committed since this prediction read its data."""
        with self.conn.transaction():
            self.conn.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", ("erase:" + t,))
            if self.conn.execute("SELECT count(*) FROM qisha_ml.deletion_receipts WHERE tenant_id = %s", (t,)).fetchone()[0] != self.canon._epoch.get(t):
                raise db.Unavailable("learner_data_deleted_retry")
            self.conn.execute("INSERT INTO qisha_ml.prediction_log (tenant_id, objective, learner_id, course_id, as_of, model_version, score, threshold, tick) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", (t, objective_name, *key, score, threshold, self.clock()))

    def _logged_predictions(self, t, objective_name):
        rows = self.conn.execute("SELECT learner_id, course_id, as_of, model_version, score, threshold, tick FROM qisha_ml.prediction_log WHERE tenant_id = %s AND objective = %s ORDER BY seq",
                                 (t, objective_name)).fetchall()
        return [list(r) for r in rows]

    def quarantine_summary(self, ctx):
        self.canon.load_quarantine(self._auth(ctx))
        return super().quarantine_summary(ctx)

    def _audit_denial(self, tenant, reason, claimed=None):
        self.denials.append((tenant, reason, claimed))  # written after the operation's transaction has ended, so a rollback cannot erase it

    def flush_denials(self):
        while self.denials:
            tenant, reason, claimed = self.denials.pop(0)
            try:
                with self._locks.get(tenant):
                    super()._audit_denial(tenant, reason, claimed)
            except db.Unavailable:  # never replace the original error with a lock timeout
                obs.event("denial_audit_deferred_lock_busy", category="audit")
                self.denials.clear()

    def reset_caches(self):
        self.canon._records.clear()
        self.canon._digest.clear()
        self.canon._seq.clear()
        self.canon.quarantine.clear()
        self._vc.clear()

    def _count_records(self, t):
        return self.conn.execute("SELECT (SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = %s) + (SELECT count(*) FROM qisha_ml.quarantine WHERE tenant_id = %s)",
                                 (t, t)).fetchone()[0]

    def _within_quota(self, t, written):
        """Checked inside the ingestion transaction, after writing: going over rolls the whole request back.
        Counting a large tenant is slow, so an upper estimate is kept and the rows are counted only when it passes the limit or is older than QUOTA_RECOUNT seconds.
        With several processes a tenant can pass the limit by what the others wrote within that time."""
        limit = self.settings.max_records
        if not limit:
            return
        key = (self.conn.info.host, self.conn.info.port, self.conn.info.dbname, t)
        estimate, counted_at = _QUOTA.get(key, (limit, 0.0))
        estimate += written
        if estimate > limit or time.monotonic() - counted_at > QUOTA_RECOUNT:
            estimate, counted_at = self._count_records(t), time.monotonic()
        _QUOTA[key] = (estimate, counted_at)
        if estimate > limit:
            raise bs.Refused("tenant_storage_quota")

    def ingest(self, ctx, entity, record, tenant_id=None):
        out = super().ingest(ctx, entity, record, tenant_id)
        if not self._batch:
            self._within_quota(ctx.tenant, 1)
        return out

    def ingest_many(self, ctx, items, tenant_id=None):
        self._batch = True  # one count for the whole batch, not one per row
        try:
            out = super().ingest_many(ctx, items, tenant_id)
        finally:
            self._batch = False
        self._within_quota(ctx.tenant, sum(out.values()))
        return out

    def _view(self, t):
        if self.canon.sync(t):  # another unit or process may have ingested, or deleted learner data, since this unit last looked
            self._vc.clear()
        return super()._view(t)

    # -- governed deletion (the ML side of a retention-and-rights hook) --------------------------------------------------------------------------------------------
    DELETION_CATEGORIES = ("ml.learner_data",)

    def delete_learner_data(self, ctx, category, job_id, schedule_version_ref, tenant_id=None):
        """Deletes the tenant's learner-level data (canonical records, quarantine, prediction log, dataset snapshots) and returns a verifiable receipt; a replay of the same
        (category, job, schedule) returns the same receipt. Whether the deletion is AUTHORISED (an approved retention schedule, who may ask) is the caller's decision: this
        only verifies the caller's tenant and role. Models trained on the deleted datasets lose their lineage and are revoked."""
        with self._ungated():
            t = self._auth(ctx, tenant_id, (pl.PLAT_REV,))
        if category not in self.DELETION_CATEGORIES:
            raise bs.Refused("deletion_category_unsupported")
        bs.safe_id(job_id, "job_id")
        bs.safe_id(schedule_version_ref, "schedule_version_ref")
        with self._locks.get(t), self.conn.transaction():
            self.conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("erase:" + t,))  # waits for prediction rows being written
            replay = self.conn.execute("SELECT 1 FROM qisha_ml.deletion_receipts WHERE tenant_id = %s AND category = %s AND job_id = %s AND schedule_version_ref = %s",
                                       (t, category, job_id, schedule_version_ref)).fetchone() is not None
            body = self.conn.execute("SELECT qisha_ml.delete_learner_data(%s, %s, %s)", (t, job_id, schedule_version_ref)).fetchone()[0]
            receipt = json.loads(body)
            self._record({"tenant": t, "kind": "deletion", "category": category, "job_id": job_id, "schedule_version_ref": schedule_version_ref})
            models = self._propagate_revocation(t)
            if not replay:
                self._event(t, "LEARNER_DATA_DELETED", job_id=job_id, verification_ref=receipt["verification_ref"], models_revoked=models)
        self.reset_caches()
        return dict(receipt, replayed=replay, models_revoked=models)

    def _event(self, tenant, etype, **f):
        out = super()._event(tenant, etype, **f)
        if self.on_event:
            self.on_event(etype, f)
        return out

    # -- one authenticated operation --------------------------------------------------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def session(self, tenant, atomic=False):
        """Scope the connection to the authenticated tenant. atomic=True: tenant lock plus one transaction (everything or nothing)."""
        db.set_tenant(self.conn, tenant)
        try:
            if atomic:
                with self._locks.get(tenant), self.conn.transaction():
                    yield self
            else:
                yield self
        except BaseException:
            self.reset_caches()  # a rollback must not leave rows in memory that the database no longer has
            raise
        finally:
            try:
                self.flush_denials()
            finally:
                if not self.conn.closed:
                    db.set_tenant(self.conn, "")

    def context(self, tenant, principal, roles):
        """A platform context for an identity that the token layer has already verified."""
        db.set_tenant(self.conn, tenant)
        try:
            return self.issue_context(tenant, principal, roles)
        except bs.Refused as err:
            raise bs.Denied(str(err)) from None
