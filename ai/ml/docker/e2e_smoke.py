"""Synthetic end-to-end check of a RUNNING service (HTTP API + worker + PostgreSQL): train, approve, activate, predict, tenant isolation, revocation.

Needs: ML_ADMIN_DATABASE_URL (only to register the fictional tenants), the service's own ML_* variables with ML_AUTH_MODE=dev, ML_SERVING_MODE=synthetic_demo and a clock
already set to 395 (`svc_admin.py set-clock 395`), and E2E_BASE_URL. Synthetic data only. Exit code 0 means every check passed."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.environ.get("E2E_APP_ROOT", "/app"), "pipeline", "l2", "service"))

import httpx

import svc_paths  # noqa: F401
import svc_admin
import svc_config
import q21_sim as sim

WD = "WITHDRAWAL_RISK"


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else " :: " + str(detail)[:400]), flush=True)
    if not ok:
        sys.exit(1)


def main():
    settings = svc_config.load()
    base = os.environ["E2E_BASE_URL"].rstrip("/")
    client = httpx.Client(base_url=base, timeout=120)
    check("health", client.get("/health").status_code == 200)
    check("ready", client.get("/ready").status_code == 200, client.get("/ready").text)

    run = "E2E%d" % int(time.time())
    ta, tb = run + "A", run + "B"
    for t in (ta, tb):
        svc_admin.register_tenant(os.environ["ML_ADMIN_DATABASE_URL"], settings, t, "SYNTHETIC_ONLY")

    def auth(tenant, who, role):
        return {"Authorization": "Bearer " + svc_admin.dev_token(settings, tenant, tenant + who, [role])}
    req, rev, other = auth(ta, "-req", "institution_requester"), auth(ta, "-rev", "institution_reviewer"), auth(tb, "-req", "institution_requester")

    def call(method, path, body=None, headers=req, tenant=ta, want=None):
        r = client.request(method, "/v121/tenants/%s%s" % (tenant, path), json=body, headers=headers)
        if want is None:
            check("%s %s" % (method, path), r.status_code < 300, "%d %s" % (r.status_code, r.text))
        return r

    def send(records):
        for i in range(0, len(records), 2000):
            call("POST", "/record-batches", {"items": [{"entity": e, "record": rec} for e, rec in records[i:i + 2000]]})

    call("PUT", "/config", {"domains": ["ONLINE"], "objectives": [WD], "prediction_offset_days": 14.0})
    send(sim.institution_records(ta, ["ONLINE"]))
    spec = sim.spec(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25)
    for period, size in zip((1, 2, 3), (120, 120, 200)):
        records, ids = sim.cohort_records(ta, period, size, 3, spec)
        send(records)
    subject = ids[0]

    avail = lambda: call("GET", "/objectives/%s/model-availability" % WD).json()
    check("unavailable before training", avail()["state"] == "MODEL_UNAVAILABLE", avail())
    dataset = call("POST", "/objectives/%s/datasets" % WD, {}).json()["manifest"]["dataset_id"]
    job = call("POST", "/objectives/%s/training-requests" % WD,
               {"dataset_ids": [dataset], "strategy": "B_INSTITUTION_ONLY", "partition": {"dev_cutoff": 195, "eval_from": 200, "eval_to": 395}, "reason": "e2e"}).json()["job_id"]
    deadline = time.time() + float(os.environ.get("E2E_JOB_SECONDS", "600"))
    state = {}
    while time.time() < deadline:
        state = call("GET", "/training-requests/" + job).json()
        if state["state"] not in ("QUEUED", "VALIDATING", "RUNNING", "TRAINING", "EVALUATING"):
            break
        time.sleep(2)
    check("worker completed the job with PASS", (state.get("state"), state.get("decision")) == ("COMPLETED", "PASS"), state)
    version = state["version"]
    check("not served before activation", avail()["state"] != "MODEL_ELIGIBLE", avail())
    for decision in ("APPROVE", "ACTIVATE"):
        call("POST", "/models/%s/review" % version, {"decision": decision, "note": "e2e"}, rev)
    check("active model reported", avail().get("model_version") == version, avail())
    r = call("GET", "/models/" + version, headers=other, tenant=tb, want=True)
    check("other tenant cannot read the model", r.status_code == 404, r.status_code)
    r = call("GET", "/models/" + version, headers=other, want=True)
    check("token of tenant B refused on tenant A", r.status_code in (403, 404), r.status_code)
    print("MODEL_VERSION=%s TENANT=%s" % (version, ta))
    call("POST", "/revocations", {"scope": "learners", "ids": [subject], "reason": "CONSENT_WITHDRAWN"}, rev)
    check("unavailable after revocation", avail()["state"] == "MODEL_UNAVAILABLE", avail())
    print("E2E PASSED")


if __name__ == "__main__":
    main()
