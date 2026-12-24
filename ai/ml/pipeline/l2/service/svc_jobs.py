"""Database-backed training jobs and the worker that runs them.

States: QUEUED -> VALIDATING -> RUNNING -> EVALUATING -> COMPLETED | FAILED; QUEUED -> CANCELLED; an interrupted job whose evaluation cohort was already reserved becomes
RECOVERY_REQUIRED (never retried automatically). A worker holds a lease and renews it from its own connection; an expired lease means the worker is gone.

    python -I -B pipeline/l2/service/svc_jobs.py [--once] [--worker-id ID]
"""
import argparse
import json
import os
import signal
import sys
import threading
import time
import uuid

import psycopg

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import svc_paths  # noqa: E402,F401
import svc_config  # noqa: E402
import svc_db as db  # noqa: E402
import svc_obs as obs  # noqa: E402
import q21_base as bs  # noqa: E402
from svc_limits import TooManyRequests  # noqa: E402
from svc_platform import ServicePlatform  # noqa: E402

ACTIVE = ("VALIDATING", "RUNNING", "EVALUATING")
LEASE_SECONDS = 30
COLUMNS = "job_id, tenant_id, kind, state, attempts, max_attempts, failure_reason, result, correlation_id, payload, principal, roles, request_id"


class LeaseLost(Exception):
    """This worker no longer owns the job (its lease expired or another worker took over). It must stop and change nothing."""


def _job(row):
    if row is None:
        return None
    j = dict(zip([c.strip() for c in COLUMNS.split(",")], row))
    j["result"] = json.loads(j["result"]) if j["result"] else None
    j["payload"] = json.loads(j["payload"])
    j["roles"] = json.loads(j["roles"])
    return j


def public(job):
    res = job["result"] or {}
    return {"job_id": job["job_id"], "kind": job["kind"], "state": job["state"], "attempts": job["attempts"], "failure_reason": job["failure_reason"], "request_id": res.get("request_id"),
            "version": res.get("version"), "decision": res.get("decision"), "result_status": res.get("status"), "objective": job["payload"].get("objective")}


def get(conn, job_id):
    return _job(conn.execute("SELECT " + COLUMNS + " FROM qisha_ml.jobs WHERE job_id = %s", (job_id,)).fetchone())


def enqueue(conn, tenant, kind, payload, identity, correlation_id, max_attempts=3, max_pending=0):
    """Idempotent: an identical request with a live or completed job returns that job. Returns (job, created)."""
    key = bs.sha({"kind": kind, "payload": payload})
    job_id = "J-" + uuid.uuid4().hex[:20]
    with conn.transaction():
        if max_pending:  # one tenant must not fill the shared queue; a repeated request is not a new job
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("queue:" + tenant,))
            known, pending = conn.execute("SELECT count(*) FILTER (WHERE idempotency_key = %s AND state NOT IN ('FAILED', 'CANCELLED', 'RECOVERY_REQUIRED')), "
                                          "count(*) FILTER (WHERE state IN ('QUEUED', 'VALIDATING', 'RUNNING', 'EVALUATING')) FROM qisha_ml.jobs WHERE tenant_id = %s", (key, tenant)).fetchone()
            if not known and pending >= max_pending:
                raise TooManyRequests("training_queue_full", 60)
        return _insert(conn, job_id, tenant, kind, key, payload, identity, correlation_id, max_attempts)


def _insert(conn, job_id, tenant, kind, key, payload, identity, correlation_id, max_attempts):
    for _ in range(3):
        row = conn.execute("INSERT INTO qisha_ml.jobs (job_id, tenant_id, kind, idempotency_key, payload, principal, roles, correlation_id, state, max_attempts) "
                           "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'QUEUED', %s) ON CONFLICT (tenant_id, idempotency_key) WHERE state NOT IN ('FAILED', 'CANCELLED', 'RECOVERY_REQUIRED') DO NOTHING RETURNING " + COLUMNS,
                           (job_id, tenant, kind, key, json.dumps(payload, sort_keys=True), identity.subject, json.dumps(list(identity.roles)), correlation_id, max_attempts)).fetchone()
        if row:
            return _job(row), True
        row = conn.execute("SELECT " + COLUMNS + " FROM qisha_ml.jobs WHERE tenant_id = %s AND idempotency_key = %s AND state NOT IN ('FAILED', 'CANCELLED', 'RECOVERY_REQUIRED')", (tenant, key)).fetchone()
        if row:
            return _job(row), False
    raise db.Unavailable("job_queue_contention")


def cancel(conn, job_id):
    """Only a job that no worker has claimed can be cancelled."""
    row = conn.execute("UPDATE qisha_ml.jobs SET state = 'CANCELLED', updated_at = now() WHERE job_id = %s AND state = 'QUEUED' RETURNING " + COLUMNS, (job_id,)).fetchone()
    if row:
        return _job(row)
    job = get(conn, job_id)
    if job is None:
        raise bs.Refused("missing:job")
    raise bs.Refused("cancel_not_allowed_in_state:" + job["state"])


class Worker:
    def __init__(self, url, settings, worker_id=None, lease_seconds=LEASE_SECONDS):
        self.url, self.settings, self.lease = url, settings, lease_seconds
        self.id = worker_id or "w-%d-%s" % (os.getpid(), uuid.uuid4().hex[:6])
        self.conn = db.connect(url, lock_timeout_ms=120000)
        second = None
        try:
            db.assert_restricted(self.conn)
            second = db.connect(url, lock_timeout_ms=120000)
            self.platform = ServicePlatform(second, settings)
        except BaseException:  # nothing may stay open when the worker cannot be built (for example an unusable artifact store)
            self.conn.close()
            if second is not None:
                second.close()
            raise
        self.stopping = threading.Event()

    def close(self):
        self.conn.close()
        self.platform.conn.close()

    def beat(self, conn=None):
        (conn or self.conn).execute("INSERT INTO qisha_ml.worker_heartbeats (worker_id) VALUES (%s) ON CONFLICT (worker_id) DO UPDATE SET seen_at = now()", (self.id,))

    def claim(self):
        row = self.conn.execute(
            "UPDATE qisha_ml.jobs SET state = 'VALIDATING', attempts = attempts + 1, lease_owner = %s, lease_expires_at = now() + make_interval(secs => %s), updated_at = now() "
            "WHERE job_id = (SELECT j.job_id FROM qisha_ml.jobs j WHERE j.state = 'QUEUED' AND NOT EXISTS (SELECT 1 FROM qisha_ml.jobs a WHERE a.tenant_id = j.tenant_id AND a.state IN ('VALIDATING', 'RUNNING', 'EVALUATING')) ORDER BY created_at, job_id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING " + COLUMNS, (self.id, self.lease)).fetchone()
        return _job(row)

    def _set(self, conn, job_id, state, **fields):
        """Only the lease owner may move a job; a worker that lost its lease changes nothing."""
        sets = ["state = %s", "updated_at = now()"] + ["%s = %%s" % k for k in fields]
        cur = conn.execute("UPDATE qisha_ml.jobs SET " + ", ".join(sets) + " WHERE job_id = %s AND lease_owner = %s AND state = ANY(%s) AND lease_expires_at > now()",
                           (state, *fields.values(), job_id, self.id, list(ACTIVE)))
        return cur.rowcount == 1

    # ---------------------------------------------------------------------------------------------------------------- recovery of jobs whose worker disappeared
    def reap(self):
        done = []
        rows = self.conn.execute("SELECT job_id, tenant_id FROM qisha_ml.jobs WHERE state = ANY(%s) AND lease_expires_at < now()", (list(ACTIVE),)).fetchall()
        for job_id, tenant in rows:
            p = self.platform
            with p.session(tenant):
                with db.try_advisory_lock(p.conn, "tenant:" + tenant) as got:  # a live holder means the work is still running: skip, never recover under its feet
                    if not got:
                        continue
                    job = get(self.conn, job_id)
                    if job["state"] not in ACTIVE:
                        continue
                    expired = self.conn.execute("SELECT lease_expires_at < now() FROM qisha_ml.jobs WHERE job_id = %s", (job_id,)).fetchone()[0]
                    if not expired:
                        continue
                    p._recover_locked(tenant)
                    state, why = self._after_interruption(job, tenant, "worker_lost")
                    self.conn.execute("UPDATE qisha_ml.jobs SET state = %s, failure_reason = %s, lease_owner = NULL, lease_expires_at = NULL, updated_at = now() WHERE job_id = %s", (state, why, job_id))
                    obs.event("job_recovered", job_id=job_id, job_state=state, worker_id=self.id)
                    done.append((job_id, state))
        return done

    def _after_interruption(self, job, tenant, why):
        """Decided from what the database holds, not from what a recovery call returned: another job's recovery may already have consumed the reservation."""
        consumed = self.platform.conn.execute("SELECT 1 FROM qisha_ml.evaluation_reservations WHERE tenant_id = %s AND payload::jsonb ->> 'status' = 'CONSUMED_INTERRUPTED' AND candidate IN "
                                     "(SELECT doc_key FROM qisha_ml.model_versions WHERE tenant_id = %s AND (payload::jsonb ->> 'request_id' = %s OR doc_key = %s)) LIMIT 1",
                                     (tenant, tenant, job.get("request_id") or "-", job["payload"].get("version") or "-")).fetchone()
        registered = job.get("request_id") and self.platform.conn.execute("SELECT 1 FROM qisha_ml.model_versions WHERE tenant_id = %s AND payload::jsonb ->> 'request_id' = %s", (tenant, job["request_id"])).fetchone()
        if consumed or registered:
            return "RECOVERY_REQUIRED", why + ":after_candidate_registration_or_evaluation_reservation"
        if job["attempts"] >= job["max_attempts"]:
            return "FAILED", why + ":retry_limit_reached"
        return "QUEUED", why + ":requeued"

    # ---------------------------------------------------------------------------------------------------------------- execution
    def _heartbeat(self, job_id, stop, lost=None):
        conn = None
        while not stop.wait(self.lease / 3.0):
            try:
                if conn is None or conn.closed:
                    conn = db.connect(self.url)
                    db.set_tenant(conn, "")
                self.beat(conn)
                renewed = conn.execute("UPDATE qisha_ml.jobs SET lease_expires_at = now() + make_interval(secs => %s) WHERE job_id = %s AND lease_owner = %s AND state = ANY(%s)",
                                       (self.lease, job_id, self.id, list(ACTIVE))).rowcount
                if renewed != 1:
                    obs.event("lease_lost", job_id=job_id, worker_id=self.id)
                    if lost is not None:
                        lost.set()
                    break
            except Exception as err:  # a database blip must not silently end the heartbeat
                obs.event("heartbeat_error", job_id=job_id, exception_type=type(err).__name__, worker_id=self.id)
                conn = None
        if conn is not None and not conn.closed:
            conn.close()

    def execute(self, job):
        p, job_id, tenant, args = self.platform, job["job_id"], job["tenant_id"], dict(job["payload"])
        stop, lost = threading.Event(), threading.Event()
        hb = threading.Thread(target=self._heartbeat, args=(job_id, stop, lost), daemon=True)
        hb.start()

        def fence(table):
            """Authoritative ownership check before any registry write: the job row must still name this worker and its lease must be live."""
            if lost.is_set() or self.conn.execute("SELECT 1 FROM qisha_ml.jobs WHERE job_id = %s AND lease_owner = %s AND state = ANY(%s) AND lease_expires_at > now()",
                                                  (job_id, self.id, list(ACTIVE))).fetchone() is None:
                lost.set()
                raise LeaseLost(job_id)
        p.db_store.fence = fence

        def progress(etype, fields):
            state = {"TRAINING_REQUESTED": "RUNNING", "CANDIDATE_REGISTERED": "EVALUATING"}.get(etype)
            if state:
                self._set(self.conn, job_id, state)
            if etype == "TRAINING_REQUESTED":
                self.conn.execute("UPDATE qisha_ml.jobs SET request_id = %s WHERE job_id = %s AND lease_owner = %s", (fields.get("request_id"), job_id, self.id))

        p.on_event = progress
        try:
            with p.session(tenant):
                db.set_tenant(self.conn, tenant)
                ctx = p.context(tenant, job["principal"], job["roles"])
                if job["kind"] == "train":
                    result = p.request_training(ctx, args["objective"], args["dataset_ids"], args["strategy"], args["partition"], args["reason"], args["kind"], tuple(args["baseline_ids"]))
                else:
                    self._set(self.conn, job_id, "EVALUATING")
                    result = p.evaluate_candidate(ctx, args["version"], args["dataset_ids"], args["partition"])
                failed = result.get("status_of_request") == "REFUSED"
                self._record_experiment(ctx, job, result)
                if not self._set(self.conn, job_id, "FAILED" if failed else "COMPLETED", result=json.dumps(result, sort_keys=True), failure_reason=result.get("status") if failed else None,
                                 lease_expires_at=None):
                    obs.event("lease_lost_final_update_ignored", job_id=job_id, worker_id=self.id, correlation_id=job["correlation_id"])
                    self._audit_lease_lost(tenant, job)
        except LeaseLost:  # nothing is published, no job state is touched and no recovery runs under the new owner's feet; only an append-only audit row records it
            obs.event("lease_lost_abort", job_id=job_id, worker_id=self.id, correlation_id=job["correlation_id"])
            self._audit_lease_lost(tenant, job)
        except (bs.Refused, bs.Denied) as err:  # a gate said no: final, not retried
            self._fail(job_id, tenant, str(err)[:300])
        except Exception as err:  # infrastructure or defect: the platform state is reconciled first, retry only if nothing was consumed
            obs.event("job_error", job_id=job_id, exception_type=type(err).__name__, worker_id=self.id)
            self._interrupted(job, tenant, type(err).__name__)
        finally:
            p.on_event = None
            p.db_store.fence = None
            stop.set()
            hb.join(timeout=5)
            if not self.conn.closed:
                db.set_tenant(self.conn, "")
        out = get(self.conn, job_id) if not self.conn.closed else None
        if out:
            obs.event("job_finished", job_id=job_id, job_state=out["state"], worker_id=self.id, correlation_id=job["correlation_id"], attempt=out["attempts"])
        return out

    def _audit_lease_lost(self, tenant, job):
        try:
            db.set_tenant(self.conn, tenant)
            self.conn.execute("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id, detail) VALUES (%s, %s, 'worker_lease_lost', 'aborted', %s, %s)",
                              (tenant, "worker:" + self.id, job["correlation_id"], json.dumps({"job_id": job["job_id"]})))
        except psycopg.Error as err:
            obs.event("audit_failed", worker_id=self.id, exception_type=type(err).__name__)

    def _fail(self, job_id, tenant, reason):
        db.set_tenant(self.conn, tenant)
        self._set(self.conn, job_id, "FAILED", failure_reason=reason, lease_expires_at=None)

    def _interrupted(self, job, tenant, reason):
        p = self.platform
        with p.session(tenant):
            db.set_tenant(self.conn, tenant)
            with p._locks.get(tenant):
                p._recover_locked(tenant)
                job = get(self.conn, job["job_id"])
                state, why = self._after_interruption(job, tenant, "interrupted:" + reason)
            self._set(self.conn, job["job_id"], state, failure_reason=why, lease_expires_at=None)

    def _record_experiment(self, ctx, job, result):
        """Experiment record for reproducibility. Evidence here is synthetic or development data: it never states research or production eligibility."""
        rid = result.get("request_id") or ((self.platform._rec(ctx.tenant, result["version"]) or {}).get("request_id") if result.get("version") else None)
        if not rid:
            rid = self.platform._rec(ctx.tenant, job["payload"]["version"])["request_id"]
        ev = self.platform.mlops_evidence(ctx, rid)
        ev.pop("lifecycle_events", None)
        version = result.get("version") or job["payload"].get("version")
        record = dict(ev, experiment_type="SYNTHETIC_EXPERIMENT", research_eligibility="NOT_ELIGIBLE_AS_PUBLIC_BASELINE", service_version=svc_config.SERVICE_VERSION, job_id=job["job_id"])
        if version:
            rec = self.platform._rec(ctx.tenant, version)
            record.update(model_version=version, target_id=rec["target_id"], training_config=rec["training_config"], known_limitations=rec["limitations"], partition=rec["training_partition"])
            if rec["evaluation"]:
                record["metrics"] = self.platform.candidate_comparison(ctx, version)["metrics"]
        exp_id = "X-" + bs.sha([job["job_id"], rid])[:20]
        self.conn.execute("INSERT INTO qisha_ml.experiments (tenant_id, experiment_id, job_id, request_id, model_version, payload) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                          (ctx.tenant, exp_id, job["job_id"], rid, version, bs.canon(record)))

    def run_once(self):
        self.beat()
        self.reap()
        job = self.claim()
        return self.execute(job) if job else None

    def reconnect(self):
        """Replace both database connections after the database restarted or cut them off."""
        for c in (self.conn, getattr(self.platform, "conn", None)):
            try:
                if c is not None and not c.closed:
                    c.close()
            except psycopg.Error:
                pass
        self.conn = db.connect(self.url, lock_timeout_ms=120000)
        second = db.connect(self.url, lock_timeout_ms=120000)
        self.platform = ServicePlatform(second, self.settings)

    def run(self, poll_seconds=1.0, max_backoff=30.0):
        obs.event("worker_started", worker_id=self.id)
        backoff = poll_seconds
        while not self.stopping.is_set():
            try:
                if self.run_once() is None:
                    self.stopping.wait(poll_seconds)
                backoff = poll_seconds
            except (db.Unavailable, psycopg.Error, OSError) as err:  # database restarted or unreachable: wait, reconnect, never die and never publish anything meanwhile
                obs.event("worker_waiting", worker_id=self.id, error_code=type(err).__name__)
                self.stopping.wait(backoff)
                backoff = min(backoff * 2, max_backoff)
                try:
                    self.reconnect()
                except (db.Unavailable, psycopg.Error, OSError):
                    pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--worker-id")
    a = ap.parse_args(argv)
    obs.setup()
    settings = svc_config.load()
    w = Worker(settings.database_url, settings, a.worker_id, lease_seconds=float(os.environ.get("ML_LEASE_SECONDS", LEASE_SECONDS)))
    signal.signal(signal.SIGINT, lambda *x: w.stopping.set())
    signal.signal(signal.SIGTERM, lambda *x: w.stopping.set())
    if a.once:
        w.run_once()
    else:
        w.run()
    w.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
