"""Runtime verification of the ML service: lifecycle, security, tenant context, reliability, restore, TLS, performance. SYNTHETIC data only.

    python docker/verify/verify.py --stack compose --out <dir>      real containers (Linux with Docker)
    python docker/verify/verify.py --stack local --out <dir>        processes on a portable PostgreSQL: checks the probes, not Docker

Every check is PASS, FAIL or NOT_RUN. Exit 1 when anything FAILED, or when a secret value would have entered the evidence."""
import argparse
import concurrent.futures
import json
import os
import platform
import re
import secrets
import statistics
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ML = HERE.parents[1]
for p in [HERE] + [ML / "pipeline" / "l2" / s for s in ("qale21", "canonical", "xai", "skill", "training", "service")]:
    sys.path.insert(0, str(p))

import httpx  # noqa: E402
import jwt  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

import q21_sim as sim  # noqa: E402
import stack as stacks  # noqa: E402
from redact import redact  # noqa: E402

WD = "WITHDRAWAL_RISK"
ISSUER, AUDIENCE = "https://issuer.verify.test", "qisha-ml"
ACTIVE = ("QUEUED", "VALIDATING", "RUNNING", "TRAINING", "EVALUATING")
PARTITION = {"dev_cutoff": 195, "eval_from": 200, "eval_to": 395}
SPEC = dict(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25)

results, measurements = [], {}


class Verify:
    def __init__(self, s, work):
        self.s, self.work = s, Path(work)
        self.gate, self.run = "D", "V" + uuid.uuid4().hex[:6].upper()
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.client = httpx.Client(base_url=s.base_url, timeout=300)

    # ---------------------------------------------------------------- recording
    def check(self, name, ok, detail=""):
        status = "NOT_RUN" if ok is None else ("PASS" if ok else "FAIL")
        detail = "" if status == "PASS" else str(detail)[:600]
        results.append({"gate": self.gate, "check": name, "status": status, "detail": detail})
        print("%-7s [%s] %s%s" % (status, self.gate, name, " :: " + detail if detail else ""), flush=True)
        return bool(ok)

    def section(self, gate, name, fn):
        self.gate = gate
        print("== " + name, flush=True)
        try:
            fn()
        except Exception as err:  # noqa: BLE001 (one broken section must not hide the others)
            self.check(name + ": section completed", False, "%s: %s | %s" % (type(err).__name__, err, traceback.format_exc()[-400:]))

    # ---------------------------------------------------------------- identity and requests
    def token(self, tenant, roles=("institution_requester",), seconds=600, issued_ago=0, audience=AUDIENCE, subject=None, key=None):
        now = int(time.time()) - issued_ago
        t = jwt.encode({"iss": ISSUER, "aud": audience, "sub": subject or tenant + "-" + roles[0], "tenant_id": tenant, "roles": list(roles), "iat": now, "exp": now + seconds},
                       key or self.key, algorithm="RS256")
        self.s.secrets.append(t)
        return t

    def call(self, tenant, method, path, body=None, roles=("institution_requester",), token_tenant=None, ok=False, **kw):
        headers = dict(kw.pop("headers", {}), Authorization="Bearer " + self.token(token_tenant or tenant, roles))
        r = self.client.request(method, "/v121/tenants/%s%s" % (tenant, path), json=body, headers=headers, **kw)
        if ok and r.status_code >= 300:
            raise RuntimeError("%s %s -> %d %s" % (method, path, r.status_code, r.text[:300]))
        return r

    def tenant(self, suffix):
        t = self.run + suffix
        self.s.admin("register-tenant", t, "--rights", "SYNTHETIC_ONLY")
        return t

    def load(self, t, sizes=(120, 120, 200), seed=3):
        self.call(t, "PUT", "/config", {"domains": ["ONLINE"], "objectives": [WD], "prediction_offset_days": 14.0}, ok=True)
        records = sim.institution_records(t, ["ONLINE"])
        ids = {}
        for period, size in zip((1, 2, 3), sizes):
            more, ids[period] = sim.cohort_records(t, period, size, seed, sim.spec(**SPEC))
            records += more
        for i in range(0, len(records), 2000):
            self.call(t, "POST", "/record-batches", {"items": [{"entity": e, "record": r} for e, r in records[i:i + 2000]]}, ok=True)
        return ids, len(records)

    def submit(self, t, reason="verification"):
        dataset = self.call(t, "POST", "/objectives/%s/datasets" % WD, {}, ok=True).json()["manifest"]["dataset_id"]
        body = {"dataset_ids": [dataset], "strategy": "B_INSTITUTION_ONLY", "partition": PARTITION, "reason": reason}
        return self.call(t, "POST", "/objectives/%s/training-requests" % WD, body, ok=True).json()["job_id"]

    def job(self, t, job_id, seconds=900, until=None):
        deadline, state = time.time() + seconds, {}
        while time.time() < deadline:
            state = self.call(t, "GET", "/training-requests/" + job_id, ok=True).json()
            if (until and state["state"] in until) or state["state"] not in ACTIVE:
                return state
            time.sleep(0.2 if until else 2)
        return state

    def availability(self, t):
        return self.call(t, "GET", "/objectives/%s/model-availability" % WD, ok=True).json()

    def activate(self, t, version):
        for decision in ("APPROVE", "ACTIVATE"):
            self.call(t, "POST", "/models/%s/review" % version, {"decision": decision, "note": "verification"}, roles=("institution_reviewer",), ok=True)

    # ---------------------------------------------------------------- sections
    def lifecycle(self):
        t = self.tenant("A")
        self.a = t
        started = time.time()
        ids, n = self.load(t)
        self.ids = ids
        measurements["ingest"] = {"records": n, "seconds": round(time.time() - started, 2)}
        self.check("synthetic ingestion", True)
        self.check("data quality report", self.call(t, "GET", "/data-quality").status_code == 200)
        self.check("model unavailable before training", self.availability(t)["state"] == "MODEL_UNAVAILABLE")
        started = time.time()
        job = self.submit(t)
        state = self.job(t, job)
        measurements["training_job_seconds"] = round(time.time() - started, 2)
        if not self.check("durable job trained and evaluated with PASS", (state.get("state"), state.get("decision")) == ("COMPLETED", "PASS"), state):
            return
        v = self.version = state["version"]
        self.check("model not served before approval", self.availability(t)["state"] != "MODEL_ELIGIBLE")
        r = self.call(t, "POST", "/models/%s/review" % v, {"decision": "ACTIVATE", "note": "skip"}, roles=("institution_reviewer",))
        self.check("activation without approval refused", r.status_code == 409, r.status_code)
        r = self.call(t, "POST", "/models/%s/review" % v, {"decision": "APPROVE", "note": "self"})
        self.check("requester role cannot approve", r.status_code == 403, r.status_code)
        self.activate(t, v)
        self.check("approved model is served (synthetic_demo)", self.availability(t).get("model_version") == v, self.availability(t))
        body = {"learner_id": ids[3][0], "course_id": "C-%s-3" % t, "as_of": 320.0}
        r = self.call(t, "POST", "/objectives/%s/predictions" % WD, body)
        self.check("prediction with model version", r.status_code == 200 and r.json().get("model_version") == v, r.text[:300])
        self.check("monitoring and drift report", self.call(t, "GET", "/objectives/%s/monitoring" % WD).status_code == 200)
        self.check("experiments registered", self.call(t, "GET", "/experiments").status_code == 200)
        self.check("lifecycle events", self.call(t, "GET", "/lifecycle-events").status_code == 200)
        other = self.tenant("B")
        self.b = other
        self.load(other, sizes=(10, 10, 10))
        self.check("token of another tenant refused", self.call(t, "GET", "/config", token_tenant=other).status_code in (403, 404))
        self.check("model of another tenant invisible", self.call(other, "GET", "/models/" + v).status_code == 404)

    def revocation_and_deletion(self):
        t = self.tenant("R")
        ids, _ = self.load(t)
        state = self.job(t, self.submit(t))
        if not self.check("second tenant trained", state.get("decision") == "PASS", state):
            return
        self.activate(t, state["version"])
        r = self.call(t, "POST", "/revocations", {"scope": "learners", "ids": ids[3][:1], "reason": "CONSENT_WITHDRAWN"}, roles=("institution_reviewer",))
        self.check("consent revocation accepted", r.status_code == 200, r.text[:300])
        self.check("affected model no longer served", self.availability(t)["state"] == "MODEL_UNAVAILABLE", self.availability(t))
        r = self.call(t, "POST", "/retention/deletions", {"category": "ml.learner_data", "job_id": "J1", "schedule_version_ref": "SCHED-v1"}, roles=("platform_reviewer",))
        self.check("governed learner-data deletion", r.status_code == 200, r.text[:300])
        left = self.s.sql("SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = '%s'" % t)[0][0]
        self.check("no canonical records left after deletion", left == "0", left)

    def security(self):
        """Production settings: JWT, real serving, small limits so the boundaries can be reached."""
        c, a = self.client, self.a
        path = "/v121/tenants/%s/config" % a
        get = lambda **h: c.get(path, headers=h).status_code
        self.check("no token -> 401", get() == 401, get())
        self.check("garbage token -> 401", get(Authorization="Bearer x.y.z") == 401)
        bad = lambda **kw: get(Authorization="Bearer " + self.token(a, **kw))
        self.check("expired token -> 401", bad(seconds=60, issued_ago=600) == 401)
        self.check("token living longer than one hour -> 401", bad(seconds=3700) == 401)
        self.check("token of one hour accepted", bad(seconds=3600) == 200)
        self.check("wrong audience -> 401", bad(audience="other") == 401)
        foreign = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.check("foreign signing key -> 401", bad(key=foreign) == 401)
        hs = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "tenant_id": a, "roles": ["institution_requester"], "iat": int(time.time()), "exp": int(time.time()) + 60}, "k" * 40, algorithm="HS256")
        self.check("shared-secret token refused in production", get(Authorization="Bearer " + hs) == 401)
        for p in ("/docs", "/redoc", "/openapi.json"):
            self.check("%s not served in production" % p, c.get(p).status_code == 404)
        r = self.call(a, "GET", "/config")
        h = {k.lower(): v for k, v in r.headers.items()}
        self.check("no-store and nosniff headers", h.get("cache-control") == "no-store" and h.get("x-content-type-options") == "nosniff", h)
        r = c.options(path, headers={"Origin": "https://attacker.test", "Access-Control-Request-Method": "GET"})
        self.check("no CORS grant to a foreign origin", "access-control-allow-origin" not in r.headers, dict(r.headers))
        self.check("metrics need their token", c.get("/metrics").status_code in (401, 403, 404))
        self.check("health and readiness", c.get("/health").status_code == 200 and c.get("/ready").status_code == 200, c.get("/ready").text)
        self.check("synthetic model is not served in real mode", self.availability(a)["state"] == "MODEL_UNAVAILABLE", self.availability(a))
        stored = lambda: self.s.sql("SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = '%s'" % a)[0][0]
        before = stored()
        auth = {"Authorization": "Bearer " + self.token(a), "Content-Type": "application/json"}
        big = {"entity": "learner", "record": {"x": "y" * 3_000_000}}
        cut = 0
        for label, send in (("oversized body", lambda: self.call(a, "POST", "/records", big)),
                            ("oversized chunked body", lambda: c.post("/v121/tenants/%s/records" % a, headers=auth, content=(b"x" * 100_000 for _ in range(40))))):
            try:
                code = send().status_code
            except httpx.TransportError:  # the server answers 413 and closes while the client is still sending; the answer can be lost
                code, cut = 413, cut + 1
            self.check(label + " refused (413 or closed connection)", code == 413 and c.get("/health").status_code == 200, code)
        measurements["oversized_requests_that_saw_a_closed_connection_instead_of_413"] = cut
        self.check("nothing from the oversized requests was stored", stored() == before)
        r = c.post("/v121/tenants/%s/records" % a, headers=auth, content=b'{"entity": "learner", "record": {"tenant_id": NaN}}')
        self.check("non-finite JSON refused without a server error", 400 <= r.status_code < 500, r.status_code)
        r = self.call(a, "GET", "/models/..%2f..%2fetc")
        self.check("path tricks give no server error", r.status_code < 500, r.status_code)
        self.check("errors do not echo input or paths", "/var/lib" not in r.text and "Traceback" not in r.text, r.text[:200])

    def limits(self):
        q = self.tenant("Q")
        learner = lambda n: {"entity": "learner", "record": dict(sim._env(q, "sis"), learner_id="L%d" % n)}
        self.call(q, "PUT", "/config", {"domains": ["ONLINE"], "objectives": [WD], "prediction_offset_days": 14.0}, ok=True)
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            codes = list(ex.map(lambda n: self.call(q, "POST", "/records", learner(n)).status_code, range(40)))
        stored = int(self.s.sql("SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = '%s'" % q)[0][0])
        measurements["quota"] = {"limit": 20, "stored_after_40_concurrent_writes": stored}
        self.check("storage quota refuses above the limit", codes.count(409) >= 1 and stored < 40, (stored, codes))
        self.check("storage quota holds exactly under concurrency", stored <= 20, "stored %d with limit 20 (concurrent requests each see the count before the others commit)" % stored)
        r = self.tenant("L")
        codes = []
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            codes = list(ex.map(lambda n: self.call(r, "GET", "/config").status_code, range(150)))
        limited = self.call(r, "GET", "/config")
        self.check("rate limit answers 429 with Retry-After", codes.count(429) >= 20 and limited.status_code == 429 and limited.headers.get("retry-after", "").isdigit(), (codes.count(429), limited.status_code))
        measurements["rate_limit"] = {"limit_per_minute": 100, "sent": 150, "refused": codes.count(429)}
        self.check("another tenant is not rate limited", self.call(self.b, "GET", "/config").status_code == 200)

    def queue_cap(self):
        t = self.tenant("C")
        self.load(t)
        self.s.stop_workers()
        try:
            codes = []
            dataset = self.call(t, "POST", "/objectives/%s/datasets" % WD, {}, ok=True).json()["manifest"]["dataset_id"]
            for n in range(4):
                body = {"dataset_ids": [dataset], "strategy": "B_INSTITUTION_ONLY", "partition": dict(PARTITION, eval_to=395 - n), "reason": "queue %d" % n}
                r = self.call(t, "POST", "/objectives/%s/training-requests" % WD, body)
                codes.append(r.status_code)
                if n == 0:
                    again = self.call(t, "POST", "/objectives/%s/training-requests" % WD, body)
                    self.check("a repeated request is the same job", again.status_code < 300 and again.json()["job_id"] == r.json()["job_id"], again.text[:200])
            self.check("queue cap of 2 pending jobs", codes[:2] == [202, 202] and codes[2:] == [429, 429] or (all(c < 300 for c in codes[:2]) and codes[2:] == [429, 429]), codes)
            self.s.sql("UPDATE qisha_ml.jobs SET state = 'CANCELLED' WHERE tenant_id = '%s'" % t)
        finally:
            self.s.start_workers(1)

    def credentials_and_roles(self):
        rows = self.s.sql("SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname LIKE 'qisha%' ORDER BY 1")
        self.check("application roles are not superuser, cannot bypass RLS or create roles", bool(rows) and all(v in ("False", "f") for row in rows for v in row[1:]), rows)
        measurements["database_roles"] = rows
        for role in ("api", "worker"):
            for name, statement in (("alter schema", "ALTER TABLE qisha_ml.jobs ADD COLUMN probe int"), ("create role", "CREATE ROLE verify_probe"),
                                    ("disable RLS", "ALTER TABLE qisha_ml.canonical_records DISABLE ROW LEVEL SECURITY"), ("read password hashes", "SELECT rolpassword FROM pg_authid")):
                try:
                    self.s.sql(statement, role=role)
                    self.check("%s login cannot %s" % (role, name), False, "statement succeeded")
                except Exception:  # noqa: BLE001 (refusal is the expected outcome)
                    self.check("%s login cannot %s" % (role, name), True)

    def tenant_context(self):
        count = "SELECT count(*) FROM qisha_ml.canonical_records"
        a = self.a
        before = self.s.sql(count, role="api", tenant=a)[-1][0]
        self.check("default mode: the API password alone reads any tenant (known OPEN-01)", int(before) > 0, before)
        key = self.s.path("keys", "context.key")
        self.s.admin("generate-context-key", key)
        self.s.secret(self.s.read_secret(key))  # so that the log and evidence scan looks for it too
        self.check("an existing context key is never overwritten", self.s.admin("generate-context-key", key, check=False).returncode != 0)
        self.s.admin("enable-tenant-context", key)
        try:
            for label, value, code in (("without a key", None, "tenant_context_key_required"), ("with a missing key file", self.s.path("keys", "missing.key"), "tenant_context_key_invalid")):
                if value:
                    self.s.env["ML_TENANT_CONTEXT_KEY_FILE"] = value
                self.s.restart(workers=0)
                ready, request = self.client.get("/ready"), self.call(a, "GET", "/config")
                self.check("API %s is not ready and serves nothing" % label, (ready.status_code, request.status_code) == (503, 503) and code in request.text, (ready.text[:200], request.status_code))
            self.s.env["ML_TENANT_CONTEXT_KEY_FILE"] = key
            self.s.restart()
            for role in ("api", "worker"):
                seen = self.s.sql(count, role=role, tenant=a)[-1][0]
                self.check("signed mode: stolen %s password reads nothing" % role, seen == "0", seen)
            changed = self.s.sql("WITH u AS (UPDATE qisha_ml.model_versions SET payload = payload RETURNING 1) SELECT count(*) FROM u", role="api", tenant=a)[-1][0]
            self.check("signed mode: stolen password cannot change model state", changed == "0", changed)
            try:
                self.s.sql("SELECT * FROM qisha_ml.context_keys", role="api")
                self.check("signed mode: the keys are unreadable by the API login", False, "readable")
            except Exception:  # noqa: BLE001
                self.check("signed mode: the keys are unreadable by the API login", True)
            forged = self.s.sql("SELECT set_config('app.tenant_sig', '9999999999:%s', false); %s" % ("0" * 64, count), role="api", tenant=a)[-1][0]
            self.check("signed mode: a forged signature reads nothing", forged == "0", forged)
            jobs = self.s.sql("SELECT count(DISTINCT tenant_id) FROM qisha_ml.jobs", role="worker")[-1][0]
            measurements["residual_worker_sees_job_rows_of_tenants"] = int(jobs)
            t = self.tenant("S")
            ids, _ = self.load(t)
            state = self.job(t, self.submit(t))
            self.check("signed mode: ingest, train and evaluate work", state.get("decision") == "PASS", state)
            mine = {x: self.call(x, "GET", "/data-quality").json() for x in (a, t)}  # parsed: key order is not promised
            with concurrent.futures.ThreadPoolExecutor(8) as ex:
                mixed = list(ex.map(lambda x: (x, self.call(x, "GET", "/data-quality").json()), [a, t] * 30))
            differing = [(x, text) for x, text in mixed if text != mine[x]]
            self.check("signed mode: the two tenants give different answers (so a mix-up would show)", mine[a] != mine[t])
            self.check("signed mode: 60 concurrent requests keep their tenant", not differing, "%d differ; first: %s got %s, alone %s" % (
                len(differing), differing[0][0], str(differing[0][1])[:250], str(mine[differing[0][0]])[:250]) if differing else "")
            r = self.call(t, "POST", "/retention/deletions", {"category": "ml.learner_data", "job_id": "JS", "schedule_version_ref": "SCHED-v1"}, roles=("platform_reviewer",))
            self.check("signed mode: deletion works", r.status_code == 200, r.text[:300])
        finally:
            self.s.env.pop("ML_TENANT_CONTEXT_KEY_FILE", None)
            self.s.admin("disable-tenant-context")
            self.s.restart()

    def reliability(self):
        t = self.tenant("K")
        self.load(t)
        self.s.stop_workers()
        job = self.submit(t)
        self.s.start_workers(1)
        state = self.job(t, job, seconds=120, until=("RUNNING", "TRAINING", "EVALUATING"))
        if state.get("state") in ("RUNNING", "TRAINING", "EVALUATING", "VALIDATING"):
            self.s.stop_workers(kill=True)
            killed = time.time()
            self.s.start_workers(1)
            state = self.job(t, job)
            measurements["recovery_after_worker_kill_seconds"] = round(time.time() - killed, 1)
            self.check("killed worker: the job is recovered", state.get("state") == "COMPLETED", state)
        else:
            self.check("killed worker: the job is recovered", None, "job ended before the worker could be killed: %s" % state.get("state"))
            self.job(t, job)
        count = lambda x: int(self.s.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE tenant_id = '%s'" % x)[0][0])
        self.check("exactly one model version after recovery", count(t) == 1, count(t))
        self.s.stop_workers()
        tenants = [self.tenant("M%d" % n) for n in range(3)]
        for x in tenants:
            self.load(x)
        jobs = {x: self.submit(x) for x in tenants}
        started = time.time()
        self.s.start_workers(2)
        states = {x: self.job(x, j) for x, j in jobs.items()}
        measurements["three_jobs_two_workers_seconds"] = round(time.time() - started, 1)
        self.check("two workers: every job completes once", all(s.get("state") == "COMPLETED" for s in states.values()) and all(count(x) == 1 for x in tenants), states)
        self.s.restart_db()
        deadline, ready = time.time() + 90, 0
        while time.time() < deadline:
            ready = self.client.get("/ready").status_code
            if ready == 200 and self.call(t, "GET", "/config").status_code == 200:
                break
            time.sleep(1)
        self.check("service recovers after a database restart", ready == 200, ready)
        self.s.restart()
        u = self.tenant("W")
        self.load(u)
        job = self.submit(u)
        state = self.job(u, job)
        self.check("worker works after the database restart", state.get("state") == "COMPLETED", state)
        if "chmod" not in self.s.capabilities:
            self.check("artifact storage failure fails the job cleanly", None, "file permissions cannot be removed on this host")
            return
        x = self.tenant("F")
        self.load(x)
        self.s.set_artifacts_writable(False)
        try:
            job = self.submit(x)
            state = self.job(x, job, seconds=300)
            self.check("artifact storage failure fails the job cleanly", state.get("state") == "FAILED" and count(x) == 0, state)
        finally:
            self.s.set_artifacts_writable(True)
        state = self.job(x, self.submit(x, "after storage repair"))
        self.check("job succeeds after storage is repaired", state.get("state") == "COMPLETED", state)

    def restore(self):
        ledger = self.s.path("ledger", "deletions.jsonl")
        self.s.env["ML_DELETION_LEDGER_FILE"] = ledger
        self.s.admin("init-ledger")
        self.s.restart()
        t = self.tenant("D")
        ids, _ = self.load(t)
        other = self.tenant("E")
        self.load(other, sizes=(10, 10, 10))
        self.s.backup()
        self.call(t, "POST", "/revocations", {"scope": "learners", "ids": ids[1][:2], "reason": "CONSENT_WITHDRAWN"}, roles=("institution_reviewer",), ok=True)
        self.call(t, "POST", "/retention/deletions", {"category": "ml.learner_data", "job_id": "J9", "schedule_version_ref": "SCHED-v1"}, roles=("platform_reviewer",), ok=True)
        self.s.restore()
        self.s.restart()
        back = int(self.s.sql("SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = '%s'" % t)[0][0])
        self.check("the older backup really brought the data back", back > 0, back)
        r = self.call(t, "GET", "/data-quality")
        self.check("restored tenant is blocked before reconciliation", r.status_code == 503 and "restore_reconciliation_required" in r.text, (r.status_code, r.text[:200]))
        self.check("readiness reports the pending reconciliation", self.client.get("/ready").status_code == 503)
        self.check("another tenant is not held back", self.call(other, "GET", "/data-quality").status_code == 200)
        self.s.admin("reconcile-restore", service="api")
        left = int(self.s.sql("SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = '%s'" % t)[0][0])
        self.check("reconciliation removes the deleted records again", left == 0, left)
        self.check("tenant served again after reconciliation", self.call(t, "GET", "/data-quality").status_code == 200)
        again = self.s.admin("reconcile-restore", service="api").stdout
        self.check("repeated reconciliation changes nothing", '"deletion": 0' in again and '"revocation": 0' in again, again[-300:])
        self.s.env.pop("ML_DELETION_LEDGER_FILE")
        self.s.restart()

    def persistence(self):
        if not hasattr(self.s, "down_up"):
            self.check("state survives removing and recreating the containers", None, "containers only")
            return
        before = self.call(self.a, "GET", "/models/" + self.version, roles=("institution_reviewer",)).json()
        started = time.time()
        self.s.down_up()
        measurements["restart_to_healthy_seconds"] = round(time.time() - started, 1)
        after = self.call(self.a, "GET", "/models/" + self.version, roles=("institution_reviewer",))
        self.check("state survives removing and recreating the containers", after.status_code == 200 and after.json().get("state") == before.get("state"), after.text[:300])

    def performance(self):
        def measure(name, fn, n=300, workers=8):
            def one(_):
                started = time.perf_counter()
                code = fn()
                return (time.perf_counter() - started) * 1000, code
            started = time.perf_counter()
            with concurrent.futures.ThreadPoolExecutor(workers) as ex:
                out = list(ex.map(one, range(n)))
            wall = time.perf_counter() - started
            ms = sorted(m for m, _ in out)
            measurements["latency_" + name] = {"requests": n, "concurrency": workers, "median_ms": round(statistics.median(ms), 1), "p95_ms": round(ms[int(n * 0.95) - 1], 1),
                                               "p99_ms": round(ms[int(n * 0.99) - 1], 1), "per_second": round(n / wall, 1), "errors": sum(c >= 400 for _, c in out)}
            self.check("performance sample without errors: " + name, all(c < 400 for _, c in out), measurements["latency_" + name])
        measure("health", lambda: self.client.get("/health").status_code)
        measure("availability", lambda: self.call(self.a, "GET", "/objectives/%s/model-availability" % WD).status_code)
        body = {"learner_id": self.ids[3][1], "course_id": "C-%s-3" % self.a, "as_of": 320.0}
        measure("prediction", lambda: self.call(self.a, "POST", "/objectives/%s/predictions" % WD, body).status_code, n=200)
        measurements["database_connections"] = int(self.s.sql("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")[0][0])

    def logs_are_clean(self):
        logs = self.s.logs()
        text = "\n".join(logs.values())
        leaked = [i for i, v in enumerate(self.s.secrets) if v and v in text]
        self.check("no password, key or token in service logs", not leaked, "%d secret values found" % len(leaked))
        ids = sorted({i for ids in getattr(self, "ids", {}).values() for i in ids})
        seen = [i for i in ids if re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(i), text)]
        self.check("no learner identifier in service logs", not seen, "%d identifiers" % len(seen))


def settings(v, environment, **extra):
    env = {"ML_ENV": environment, "ML_AUTH_MODE": "jwt", "ML_AUTH_ISSUER": ISSUER, "ML_AUTH_AUDIENCE": AUDIENCE, "ML_AUTH_PUBLIC_KEY_FILE": v.s.path("keys", "jwt.pub"),
           "ML_POLICY_FILE": v.s.path("keys", "policy.json"), "ML_SERVING_MODE": "synthetic_demo" if environment != "production" else "real"}
    env.update(extra)
    return env


def write_shared(s, name, text):
    """A non-secret file the services read."""
    target = s.host_path("keys", name) if hasattr(s, "host_path") else Path(s.path("keys", name))
    if hasattr(s, "host_path"):
        import subprocess
        subprocess.run(["sudo", "tee", str(target)], input=text, text=True, stdout=subprocess.DEVNULL, check=True)
        subprocess.run(["sudo", "chmod", "0644", str(target)], check=True)
    else:
        target.write_text(text, encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stack", choices=("compose", "local"), required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="comma separated section names")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = tempfile.mkdtemp(prefix="qverify")
    s = stacks.ComposeStack(work) if a.stack == "compose" else stacks.LocalStack(work)
    v = Verify(s, work)
    public = v.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    dev = settings(v, "development", ML_METRICS_TOKEN=s.secret(secrets.token_hex(16)))
    started = time.time()
    try:
        s.env = dict(dev)
        # the files must exist before the first start; keys/ belongs to the service user afterwards
        write_shared(s, "jwt.pub", public)
        write_shared(s, "policy.json", json.dumps(sim.POLICY))
        s.setup()
        s.admin("set-clock", "395")
        s.restart()
        measurements["first_start_seconds"] = round(time.time() - started, 1)
        plan = [("F", "lifecycle", v.lifecycle), ("F", "revocation_and_deletion", v.revocation_and_deletion), ("E", "credentials_and_roles", v.credentials_and_roles),
                ("E", "tenant_context", v.tenant_context), ("G", "performance", v.performance), ("G", "reliability", v.reliability), ("E", "restore", v.restore), ("D", "persistence", v.persistence)]
        only = {x for x in a.only.split(",") if x}
        for gate, name, fn in plan:
            if not only or name in only:
                v.section(gate, name, fn)
        if not only or only & {"security", "limits", "queue_cap"}:
            s.env = settings(v, "production", ML_METRICS_TOKEN=dev["ML_METRICS_TOKEN"], ML_RATE_LIMIT_PER_MINUTE="100", ML_MAX_QUEUED_JOBS_PER_TENANT="2", ML_MAX_RECORDS_PER_TENANT="20")
            v.section("E", "production settings start", s.restart)
            v.section("E", "security", v.security)
            v.section("E", "limits", v.limits)
            s.env = settings(v, "production", ML_METRICS_TOKEN=dev["ML_METRICS_TOKEN"], ML_MAX_QUEUED_JOBS_PER_TENANT="2")
            v.section("E", "production settings without small quota", s.restart)
            v.section("E", "queue_cap", v.queue_cap)
        if hasattr(s, "down_up"):
            import containers
            s.env = dict(dev)
            v.section("E", "container inspection", lambda: (s.restart(), containers.inspect(v, measurements)))
            v.section("E", "tls", lambda: containers.tls(v, settings, dev))
        v.section("E", "logs_are_clean", v.logs_are_clean)
    except Exception as err:  # noqa: BLE001
        v.gate = "D"
        v.check("stack setup", False, "%s: %s" % (type(err).__name__, err))
    finally:
        try:
            write_evidence(out, s, started)
        finally:
            s.teardown()
    failed = sum(r["status"] == "FAIL" for r in results)
    print("checks=%d pass=%d fail=%d not_run=%d" % (len(results), sum(r["status"] == "PASS" for r in results), failed, sum(r["status"] == "NOT_RUN" for r in results)))
    return 1 if failed else 0


def write_evidence(out, s, started):
    record = {"stack": s.name, "platform": platform.platform(), "python": platform.python_version(), "commit": os.environ.get("GITHUB_SHA", ""), "run_id": os.environ.get("GITHUB_RUN_ID", ""),
              "seconds": round(time.time() - started, 1), "data": "SYNTHETIC", "model_status_of_the_project": "MODEL_UNAVAILABLE", "results": results, "measurements": measurements}
    (out / "results.json").write_text(redact(json.dumps(record, indent=1), s.secrets) + "\n", encoding="utf-8")
    try:
        for name, text in s.logs().items():
            (out / name).write_text(redact(text, s.secrets)[-400_000:], encoding="utf-8")
    except Exception as err:  # noqa: BLE001 (logs are best effort; the results are already written)
        (out / "logs-unavailable.txt").write_text(type(err).__name__, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
