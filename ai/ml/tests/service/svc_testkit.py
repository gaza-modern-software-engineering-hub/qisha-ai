"""Shared fixtures for the v1.22 service tests. SYNTHETIC data only. A throwaway PostgreSQL cluster is created once per test process.

Needs fastapi, psycopg, ... (the service environment) and PostgreSQL binaries (scripts/pg_local.py). Without them every service test is SKIPPED with the reason."""
import atexit
import itertools
import os
import secrets
import shutil
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", message=".*starlette.testclient.*")  # third-party deprecation notice that would print an absolute installation path into the logs
ROOT = Path(__file__).resolve().parents[2]
for sub in ("qale21", "canonical", "xai", "skill", "training", "service"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
sys.path.insert(0, str(ROOT / "scripts"))

import pg_local  # noqa: E402

try:
    import fastapi  # noqa: F401
    import psycopg
    from fastapi.testclient import TestClient
    MISSING = None if pg_local.bin_dir() else "PostgreSQL binaries not available"
except ImportError as err:
    MISSING = "service dependencies not installed: %s" % err.name

if not MISSING:
    import svc_admin
    import svc_api
    import svc_config
    import svc_db
    import svc_jobs
    import q21_sim as sim

WD = "WITHDRAWAL_RISK"
PART1 = {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}
SECRET = secrets.token_hex(32)  # per-run test signing key; the service under test receives it through ML_AUTH_DEV_SECRET
ALL_ROLES = ["institution_requester", "institution_reviewer", "platform_reviewer"]
_PASSWORDS = {"qisha_api_login": "api-test-pw", "qisha_worker_login": "worker-test-pw"}
_cluster = None
_counter = itertools.count()


def cluster():
    global _cluster
    if _cluster is None:
        base = tempfile.mkdtemp(prefix="qpg", dir=os.environ.get("QISHA_PG_WORK") or None)
        c = pg_local.Cluster(os.path.join(base, "data"))
        c.start()
        atexit.register(lambda: (c.stop(), shutil.rmtree(base, ignore_errors=True)))
        _cluster = c
    return _cluster


# A loaded development machine can take longer than the 5 s default to accept a connection; this changes only how long a test waits.
os.environ.setdefault("ML_DB_CONNECT_TIMEOUT_SECONDS", "60")


class Env:
    """One migrated database, its own artifact directory, settings and tokens."""

    def __init__(self, serving="synthetic_demo", policy=None, migrate=True, clock=395, **extra):
        c = cluster()
        self.name = "t%d_%d" % (os.getpid(), next(_counter))
        with psycopg.connect(c.url(), autocommit=True) as conn:
            conn.execute("CREATE DATABASE " + self.name)
        self.admin_url = c.url(self.name)
        self.api_url = c.url(self.name, "qisha_api_login", _PASSWORDS["qisha_api_login"])
        self.worker_url = c.url(self.name, "qisha_worker_login", _PASSWORDS["qisha_worker_login"])
        self.tmp = tempfile.mkdtemp(prefix="qsvc")
        self.vars = {"ML_ENV": "test", "ML_DATABASE_URL": self.api_url, "ML_ARTIFACT_ROOT": os.path.join(self.tmp, "artifacts"), "ML_AUTH_ISSUER": "https://issuer.test",
                     "ML_AUTH_AUDIENCE": "qisha-ml", "ML_AUTH_MODE": "dev", "ML_AUTH_DEV_SECRET": SECRET, "ML_SERVING_MODE": serving}
        self.vars.update(extra)
        self.policy_overrides = dict(min_labelled=40, min_positives=8, min_negatives=8, min_new_mature_labels=30, min_eval_labelled=30, min_eval_positives=6, min_eval_negatives=6,
                                     bootstrap_resamples=40, drift_null_repeats=20, min_distinct_periods=1)
        self.policy_overrides.update(policy or {})
        self.settings = self.load()
        if migrate:
            svc_db.migrate(self.admin_url)
            svc_admin.create_logins(self.admin_url, _PASSWORDS)
            svc_admin.platform(self.admin_url, self.settings).conn.close()
            if clock is not None:
                svc_admin.set_clock(self.admin_url, self.settings, clock)
        self._apps = []

    def load(self, **override):
        import dataclasses
        s = svc_config.load(dict(self.vars, **override))
        return dataclasses.replace(s, policy=dict(s.policy, **self.policy_overrides))

    def worker_settings(self):
        import dataclasses
        return dataclasses.replace(self.settings, database_url=self.worker_url)

    def tenant(self, name, rights="SYNTHETIC_ONLY"):
        svc_admin.register_tenant(self.admin_url, self.settings, name, rights)
        return name

    def token(self, tenant, subject=None, roles=("institution_requester",), **kw):
        return svc_admin.dev_token(self.settings, tenant, subject or tenant + "-req", roles, **kw)

    def headers(self, tenant, subject=None, roles=("institution_requester",), **kw):
        return {"Authorization": "Bearer " + self.token(tenant, subject, roles, **kw)}

    def client(self, settings=None):
        app = svc_api.create_app(settings or self.settings)
        cl = TestClient(app)
        cl.__enter__()
        self._apps.append(cl)
        return cl

    def worker(self, **kw):
        w = svc_jobs.Worker(self.worker_url, self.worker_settings(), **kw)
        self._apps.append(w)
        return w

    def sql(self, query, params=(), url=None, tenant=None):
        with psycopg.connect(url or self.admin_url, autocommit=True) as conn:
            if tenant is not None:
                conn.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant,))
            cur = conn.execute(query, params)
            return cur.fetchall() if cur.description else cur.rowcount

    def close(self):
        for a in self._apps:
            if hasattr(a, "__exit__"):
                a.__exit__(None, None, None)
            else:
                a.close()
        self._apps = []
        shutil.rmtree(self.tmp, ignore_errors=True)


class Institution:
    """A fictional institution driven only through HTTP."""

    def __init__(self, env, client, tenant="T-A", sizes=(40, 40, 90), seed=3, register=True, load=True):
        self.env, self.client, self.T, self.seed = env, client, tenant, seed
        if register:
            env.tenant(tenant)
        self.req = env.headers(tenant)
        self.rev = env.headers(tenant, tenant + "-rev", ["institution_reviewer"])
        self.sp = sim.spec(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25)
        self.base = "/v121/tenants/" + tenant
        self.ids = {}
        if load:
            self.ok("PUT", "/config", {"domains": ["ONLINE"], "objectives": [WD], "prediction_offset_days": 14.0})
            self.send(sim.institution_records(tenant, ["ONLINE"]))
            for p, n in zip((1, 2, 3), sizes):
                recs, self.ids[p] = sim.cohort_records(tenant, p, n, seed, self.sp)
                self.send(recs)

    def call(self, method, path, body=None, headers=None, **kw):
        return self.client.request(method, self.base + path, json=body, headers=headers or self.req, **kw)

    def ok(self, method, path, body=None, headers=None, **kw):
        r = self.call(method, path, body, headers, **kw)
        if r.status_code >= 300:
            raise AssertionError("%s %s -> %d %s" % (method, path, r.status_code, r.text[:600]))
        return r.json()

    def send(self, records):
        out = {}
        for i in range(0, len(records), 2000):
            got = self.ok("POST", "/record-batches", {"items": [{"entity": e, "record": r} for e, r in records[i:i + 2000]]})
            for k, v in got["counts"].items():
                out[k] = out.get(k, 0) + v
        return out

    def dataset(self):
        return self.ok("POST", "/objectives/%s/datasets" % WD, {})["manifest"]["dataset_id"]

    def submit(self, ds, **over):
        body = {"dataset_ids": [ds], "strategy": "B_INSTITUTION_ONLY", "partition": PART1, "reason": "test"}
        body.update(over)
        return self.call("POST", "/objectives/%s/training-requests" % WD, body)

    def train(self, worker, ds=None, **over):
        r = self.submit(ds or self.dataset(), **over)
        if r.status_code != 202:
            raise AssertionError(r.text)
        worker.run_once()
        return self.ok("GET", "/training-requests/" + r.json()["job_id"])

    def review(self, version, decision, headers=None):
        return self.call("POST", "/models/%s/review" % version, {"decision": decision, "note": "t"}, headers or self.rev)

    def activate(self, version):
        for d in ("APPROVE", "ACTIVATE"):
            r = self.review(version, d)
            if r.status_code != 200:
                raise AssertionError(r.text)

    def predict(self, learner=None, period=3, as_of=320.0):
        return self.ok("POST", "/objectives/%s/predictions" % WD, {"learner_id": learner or self.ids[period][0], "course_id": "C-%s-%d" % (self.T, period), "as_of": as_of})


@unittest.skipIf(MISSING, MISSING or "")
class Base(unittest.TestCase):
    pass
