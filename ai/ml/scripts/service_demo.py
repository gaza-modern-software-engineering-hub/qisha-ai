"""End-to-end demonstration with FICTIONAL institutions over real HTTP, a real worker process and PostgreSQL. All data are synthetic; every approval is SIMULATED.

    <service-venv>/python -I -B scripts/service_demo.py [--record FILE]
Starts a throwaway database, the API (uvicorn) and a worker, runs the story, restarts the API, verifies persistence and isolation, then stops everything it started.
--record writes each HTTP exchange (tokens removed, long lists shortened) so it can be replayed by hand."""
import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "pipeline" / "l2" / "service"
for sub in ("qale21", "canonical", "service"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
sys.path.insert(0, str(ROOT / "scripts"))

import httpx  # noqa: E402
import pg_local  # noqa: E402
import psycopg  # noqa: E402

import svc_admin  # noqa: E402
import svc_config  # noqa: E402
import svc_db  # noqa: E402
import q21_sim as sim  # noqa: E402

WD = "WITHDRAWAL_RISK"
TENANT = "T-DEMO"


def short(x):
    if isinstance(x, dict):
        return {k: short(v) for k, v in x.items()}
    if isinstance(x, list) and len(x) > 4:
        return [short(v) for v in x[:2]] + ["... %d more items omitted" % (len(x) - 2)]
    if isinstance(x, list):
        return [short(v) for v in x]
    return x


class Demo:
    def __init__(self, base_dir):
        self.dir = base_dir
        self.record, self.procs = [], []
        self.cluster = pg_local.Cluster(os.path.join(base_dir, "pg"))
        self.port = pg_local.free_port()
        self.url = "http://127.0.0.1:%d" % self.port
        self.step_no = 0

    def step(self, text):
        self.step_no += 1
        print("%2d. %s" % (self.step_no, text), flush=True)

    def check(self, condition, what):
        if not condition:
            raise SystemExit("DEMONSTRATION FAILED: " + what)

    # -- infrastructure ----------------------------------------------------------------------------------------------------------------------------------------------
    def database(self):
        self.cluster.start()
        with psycopg.connect(self.cluster.url(), autocommit=True) as c:
            c.execute("CREATE DATABASE qisha_demo")
        admin = self.cluster.url("qisha_demo")
        pw = {"qisha_api_login": secrets.token_hex(12), "qisha_worker_login": secrets.token_hex(12)}
        svc_db.migrate(admin)
        svc_admin.create_logins(admin, pw)
        policy = dict(svc_config.load(dict(ML_ENV="test", ML_DATABASE_URL="x", ML_ARTIFACT_ROOT="x", ML_AUTH_ISSUER="x", ML_AUTH_AUDIENCE="x", ML_AUTH_MODE="dev", ML_AUTH_DEV_SECRET="0" * 40)).policy,
                      min_labelled=40, min_positives=8, min_negatives=8, min_new_mature_labels=30, min_eval_labelled=30, min_eval_positives=6, min_eval_negatives=6, bootstrap_resamples=40,
                      drift_null_repeats=20, min_distinct_periods=1)  # small fictional cohorts: SYNTHETIC policy values, not business rules
        policy_file = os.path.join(self.dir, "demo-policy.json")
        Path(policy_file).write_text(json.dumps(policy), encoding="utf-8")
        self.env = dict(os.environ, ML_POLICY_FILE=policy_file, ML_ENV="development", ML_DATABASE_URL=self.cluster.url("qisha_demo", "qisha_api_login", pw["qisha_api_login"]),
                        ML_ARTIFACT_ROOT=os.path.join(self.dir, "artifacts"), ML_AUTH_ISSUER="https://demo.invalid", ML_AUTH_AUDIENCE="qisha-ml", ML_AUTH_MODE="dev",
                        ML_AUTH_DEV_SECRET=secrets.token_hex(32), ML_SERVING_MODE="synthetic_demo")
        self.worker_env = dict(self.env, ML_DATABASE_URL=self.cluster.url("qisha_demo", "qisha_worker_login", pw["qisha_worker_login"]))
        self.settings = svc_config.load(self.env)
        self.admin = admin
        svc_admin.platform(admin, self.settings).conn.close()

    def spawn(self, args, env, log):
        f = open(os.path.join(self.dir, log), "a", encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-I", "-B", *args], env=env, stdout=f, stderr=f)
        self.procs.append((p, f))
        return p

    def start_api(self, env=None):
        code = "import sys,uvicorn; sys.path.insert(0, sys.argv[1]); import svc_api; uvicorn.run(svc_api.create_app(), host='127.0.0.1', port=int(sys.argv[2]), log_level='warning')"
        self.api = self.spawn(["-c", code, str(SERVICE), str(self.port)], env or self.env, "api.log")
        for _ in range(120):
            try:
                if httpx.get(self.url + "/ready", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise SystemExit("API did not become ready; see api.log")

    def stop(self, proc):
        proc.terminate()
        proc.wait(30)

    def close(self):
        for p, f in self.procs:
            if p.poll() is None:
                self.stop(p)
            f.close()
        self.cluster.stop()

    # -- HTTP -----------------------------------------------------------------------------------------------------------------------------------------------------------
    def token(self, tenant, subject, role):
        return svc_admin.dev_token(self.settings, tenant, subject, [role])

    def call(self, method, path, body=None, role="institution_requester", tenant=TENANT, expect=(200, 202), note=None, record=True):
        subject = tenant + ("-rev" if role != "institution_requester" else "-req")
        full = "/v121/tenants/%s%s" % (tenant, path) if not path.startswith("//") else path[1:]
        r = httpx.request(method, self.url + full, json=body, headers={"Authorization": "Bearer " + self.token(tenant, subject, role)}, timeout=120)
        out = r.json()
        self.check(r.status_code in expect, "%s %s -> %d %s" % (method, full, r.status_code, str(out)[:300]))
        if record:
            self.record.append({"note": note, "request": {"method": method, "path": full, "role": role, "body": short(body)}, "status": r.status_code, "response": short(out)})
        return out

    def send(self, records, record=False):
        return self.call("POST", "/record-batches", {"items": [{"entity": e, "record": r} for e, r in records]}, record=record)["counts"]

    def wait(self, job_id):
        for _ in range(600):
            j = self.call("GET", "/training-requests/" + job_id, record=False)
            if j["state"] not in ("QUEUED", "VALIDATING", "RUNNING", "EVALUATING"):
                return self.call("GET", "/training-requests/" + job_id, note="job finished")
            time.sleep(0.5)
        raise SystemExit("job did not finish; see worker.log")

    def train(self, datasets, partition, kind="initial"):
        j = self.call("POST", "/objectives/%s/training-requests" % WD, {"dataset_ids": datasets, "strategy": "B_INSTITUTION_ONLY", "partition": partition, "reason": "demonstration", "kind": kind},
                      note="returns at once; a separate worker process does the training")
        return self.wait(j["job_id"])

    def activate(self, version):
        for d in ("APPROVE", "ACTIVATE"):
            out = self.call("POST", "/models/%s/review" % version, {"decision": d, "note": "simulated"}, role="institution_reviewer", note="SIMULATED " + d.lower())
        return out

    # -- the story ------------------------------------------------------------------------------------------------------------------------------------------------------
    def run(self):
        self.step("start PostgreSQL, migrate from empty, create restricted logins")
        self.database()
        svc_admin.register_tenant(self.admin, self.settings, TENANT, "SYNTHETIC_ONLY")
        svc_admin.register_tenant(self.admin, self.settings, "T-OTHER", "SYNTHETIC_ONLY")
        svc_admin.set_clock(self.admin, self.settings, 395)
        self.step("start the API and a worker process")
        self.start_api()
        self.spawn([str(SERVICE / "svc_jobs.py")], self.worker_env, "worker.log")
        self.step("authenticate the fictional tenant and configure it")
        self.call("PUT", "/config", {"domains": ["ONLINE"], "objectives": [WD], "prediction_offset_days": 14.0})
        self.step("submit canonical institutional data (synthetic)")
        sp = sim.spec(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25)
        print("    ", self.send(sim.institution_records(TENANT, ["ONLINE"])))
        ids = {}
        for p, n in ((1, 40), (2, 40), (3, 90)):
            recs, ids[p] = sim.cohort_records(TENANT, p, n, 3, sp)
            print("    ", self.send(recs))
        self.step("validate feature compatibility")
        self.call("GET", "/feature-compatibility")
        self.step("build the dataset (immutable feature snapshots, mature observed outcomes)")
        ds1 = self.call("POST", "/objectives/%s/datasets" % WD, {})["manifest"]["dataset_id"]
        self.check(self.call("GET", "/datasets/%s/readiness" % ds1)["supports_training"], "dataset not ready")
        self.step("train in the worker, register and evaluate a synthetic candidate")
        job = self.train([ds1], {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395})
        self.check(job["decision"] == "PASS", "candidate did not pass: %s" % job)
        v1 = job["version"]
        self.call("GET", "/models/%s/comparison" % v1)
        self.step("controlled SIMULATED activation")
        self.activate(v1)
        self.step("predict with explanation")
        q = {"learner_id": ids[3][0], "course_id": "C-%s-3" % TENANT, "as_of": 320.0}
        out = self.call("POST", "/objectives/%s/predictions" % WD, q)
        self.check(out["model_version"] == v1 and out["prediction"]["score"] is not None and out["prediction"]["explanation"], "no scored, explained prediction")
        self.step("later cohort behaves differently: monitoring detects drift")
        drifted = sim.spec(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25, theta_shift=-0.8)  # a stronger shift (with a changed label rate) correctly makes the retraining quality gate refuse: too many unknown values
        recs, ids[4] = sim.cohort_records(TENANT, 4, 90, 3, drifted)
        self.send(recs)
        svc_admin.set_clock(self.admin, self.settings, 495)
        rep = self.call("GET", "/objectives/%s/monitoring" % WD, role="institution_reviewer", note="distribution and performance findings are separate; nothing acts automatically")
        print("     recommendation:", rep["recommendation"]["action"], "| distribution flags:", len(rep["distribution"].get("flags", [])))
        self.check(rep["distribution"].get("flags"), "no drift detected")
        self.step("controlled retraining on new mature outcomes")
        ds2 = self.call("POST", "/objectives/%s/datasets" % WD, {})["manifest"]["dataset_id"]
        el = self.call("GET", "/objectives/%s/retraining-eligibility?dataset_id=%s" % (WD, ds2))
        self.check(el["eligible"], "retraining not eligible: %s" % el["reasons"])
        job2 = self.train([ds2], {"dev_cutoff": 395, "eval_from": 400, "eval_to": 495}, "retraining")
        v2 = job2["version"]
        print("     candidate", v2, "decision", job2["decision"])
        self.step("rollback: activate the newer version when it qualifies, then return to the first")
        if job2["decision"] == "PASS":
            self.activate(v2)
            self.call("POST", "/models/%s/review" % v1, {"decision": "ROLLBACK", "note": "simulated"}, role="institution_reviewer", expect=(200, 409), note="SIMULATED rollback")
        else:
            print("     the retrained candidate did not qualify, so the active model is unchanged (no rollback needed); it is shown by the service tests")
        print("     availability:", self.call("GET", "/objectives/%s/model-availability" % WD)["state"])
        self.step("restart the API: state persists")
        before = self.call("GET", "/objectives/%s/models" % WD, record=False)
        self.stop(self.api)
        self.start_api()
        self.check(self.call("GET", "/objectives/%s/models" % WD, note="after restart") == before, "state changed across the restart")
        self.step("tenant isolation")
        self.call("GET", "/objectives/%s/models" % WD, tenant="T-OTHER", note="another tenant sees nothing of T-DEMO")
        r = httpx.get(self.url + "/v121/tenants/%s/lifecycle-events" % TENANT, headers={"Authorization": "Bearer " + self.token("T-OTHER", "x", "institution_requester")}, timeout=30)
        self.check(r.status_code == 403, "cross-tenant request was not denied")
        self.step("revocation stops serving")
        self.call("POST", "/revocations", {"scope": "learners", "ids": ids[1][:2], "reason": "CONSENT_WITHDRAWN"}, role="institution_reviewer")
        out = self.call("POST", "/objectives/%s/predictions" % WD, q, note="after revocation")
        print("     model version after revocation:", out["model_version"])
        self.step("real serving mode: no qualified model exists, so prediction is unavailable")
        self.stop(self.api)
        self.start_api(dict(self.env, ML_SERVING_MODE="real"))
        out = self.call("POST", "/objectives/%s/predictions" % WD, q, note="ML_SERVING_MODE=real")
        self.check(out["model_version"] is None and out["prediction"].get("score") is None, "a real-mode prediction returned a score")
        print("     state:", out["readiness_state"])
        print("DEMONSTRATION COMPLETED (synthetic data only; no claim about real learners)")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--record")
    a = ap.parse_args(argv)
    base = tempfile.mkdtemp(prefix="qdemo")
    demo = Demo(base)
    ok = False
    try:
        demo.run()
        ok = True
    finally:
        demo.close()
        if a.record:
            Path(a.record).write_text(json.dumps({"label": "SYNTHETIC_SIMULATED", "exchanges": demo.record}, indent=1) + "\n", encoding="utf-8", newline="\n")
        if ok:
            shutil.rmtree(base, ignore_errors=True)
        else:
            print("logs kept in", base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
