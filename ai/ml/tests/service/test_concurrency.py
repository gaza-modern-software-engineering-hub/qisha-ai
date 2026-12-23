"""Genuinely separate processes: workers, a killed worker, concurrent ingestion and lifecycle changes."""
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

import svc_testkit as kit

if not kit.MISSING:
    import svc_jobs

SERVICE = Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "service"
# A worker process that stops itself at a named point inside training, standing for a power cut.
CRASHING = """
import os, sys, json, dataclasses
sys.path.insert(0, sys.argv[1])
import svc_paths, svc_config, svc_jobs, svc_platform
import q21_platform as pl
url, point = sys.argv[2], sys.argv[3]
settings = dataclasses.replace(svc_config.load(), policy=json.loads(os.environ["T_POLICY"]), database_url=url)
w = svc_jobs.Worker(url, settings, "crasher", lease_seconds=2)
class Cut(str):
    def __eq__(self, other):
        if other == point:
            os._exit(77)
        return False
    __hash__ = str.__hash__
w.platform._fault = Cut()
w.run_once()
"""


class Workers(kit.Base):
    def setUp(self):
        self.env = kit.Env()
        self.addCleanup(self.env.close)
        self.client = self.env.client()
        self.a = kit.Institution(self.env, self.client)
        self.ds = self.a.dataset()

    def process_env(self):
        import json
        e = dict(os.environ, **self.env.vars)
        e.update(ML_DATABASE_URL=self.env.worker_url, T_POLICY=json.dumps(self.env.settings.policy))
        return e

    def crash_at(self, point):
        p = subprocess.run([sys.executable, "-I", "-B", "-c", CRASHING, str(SERVICE), self.env.worker_url, point], env=self.process_env(), capture_output=True, text=True, timeout=180)
        self.assertEqual(p.returncode, 77, p.stderr[-2000:])
        time.sleep(2.5)  # the dead worker's lease expires

    def test_a_worker_killed_after_reserving_the_evaluation_cohort_is_never_retried(self):
        job = self.a.submit(self.ds).json()
        self.crash_at("after_reservation")
        self.assertIn(self.a.ok("GET", "/training-requests/" + job["job_id"])["state"], svc_jobs.ACTIVE)
        healthy = self.env.worker()
        self.assertIsNone(healthy.run_once())
        self.assertEqual(self.a.ok("GET", "/training-requests/" + job["job_id"])["state"], "RECOVERY_REQUIRED")
        status = self.env.sql("SELECT payload::jsonb ->> 'status' FROM qisha_ml.evaluation_reservations")
        self.assertEqual(status, [("CONSUMED_INTERRUPTED",)])
        r = self.a.submit(self.ds, reason="again")
        healthy.run_once()
        again = self.a.ok("GET", "/training-requests/" + r.json()["job_id"])
        self.assertEqual(again["state"], "FAILED", again)
        self.assertIn("evaluation", again["failure_reason"])

    def test_a_worker_killed_before_anything_was_consumed_is_retried_once_by_another(self):
        job = self.a.submit(self.ds).json()
        self.crash_at("after_journal")
        healthy = self.env.worker()
        healthy.run_once()
        done = self.a.ok("GET", "/training-requests/" + job["job_id"])
        self.assertEqual((done["state"], done["attempts"], done["decision"]), ("COMPLETED", 2, "PASS"), done)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions")[0][0], 1)

    def test_two_worker_processes_run_one_job_once(self):
        job = self.a.submit(self.ds).json()
        cmd = [sys.executable, "-I", "-B", "-c", "import sys,os,json,dataclasses; sys.path.insert(0, sys.argv[1]); import svc_paths, svc_config, svc_jobs; "
               "s=dataclasses.replace(svc_config.load(), policy=json.loads(os.environ['T_POLICY'])); svc_jobs.Worker(s.database_url, s).run_once()", str(SERVICE)]
        procs = [subprocess.Popen(cmd, env=self.process_env(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) for _ in range(3)]
        for p in procs:
            err = p.communicate(timeout=600)[1]
            self.assertEqual(p.returncode, 0, err[-2000:])
        self.assertEqual(self.a.ok("GET", "/training-requests/" + job["job_id"])["attempts"], 1)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions")[0][0], 1)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.experiments")[0][0], 1)

    def test_only_a_queued_job_can_be_cancelled(self):
        job = self.a.submit(self.ds).json()
        r = self.a.call("POST", "/training-requests/%s/cancel" % job["job_id"])
        self.assertEqual((r.status_code, r.json()["state"]), (200, "CANCELLED"), r.text)
        self.assertIsNone(self.env.worker().run_once())
        self.assertEqual(self.a.call("POST", "/training-requests/%s/cancel" % job["job_id"]).status_code, 409)
        self.assertEqual(self.a.submit(self.ds).json()["replayed"], False)

    def test_concurrent_identical_requests_and_records_do_not_duplicate(self):
        results, errors = [], []
        clients = [self.env.client() for _ in range(4)]
        import q21_sim as sim
        recs, _ = sim.cohort_records("T-A", 4, 10, 3, self.a.sp)

        def go(client):
            try:
                twin = kit.Institution(self.env, client, register=False, load=False)
                results.append((twin.submit(self.ds).json()["job_id"], twin.send(recs).get("INGESTED", 0)))
            except Exception as err:  # pragma: no cover - reported below
                errors.append(repr(err))

        threads = [threading.Thread(target=go, args=(c,)) for c in clients]
        [t.start() for t in threads]
        [t.join(120) for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(len({r[0] for r in results}), 1)
        self.assertEqual(sum(r[1] for r in results), len(recs))

    def test_concurrent_reviews_keep_exactly_one_active_model(self):
        worker = self.env.worker()
        v1 = self.a.train(worker, self.ds)["version"]
        self.a.review(v1, "APPROVE")
        codes = []
        clients = [self.env.client() for _ in range(3)]

        def go(client, decision):
            twin = kit.Institution(self.env, client, register=False, load=False)
            codes.append(twin.review(v1, decision).status_code)

        for decision, expected_ok in (("ACTIVATE", 1), ("REVOKE", 1)):
            codes.clear()
            threads = [threading.Thread(target=go, args=(c, decision)) for c in clients]
            [t.start() for t in threads]
            [t.join(120) for t in threads]
            self.assertEqual(sorted(codes), [200] * expected_ok + [409] * (3 - expected_ok), decision)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE state = 'ACTIVE'")[0][0], 0)
        self.assertIsNone(self.a.predict()["model_version"])

    def test_an_unwritable_artifact_store_fails_without_registering_a_model(self):
        import dataclasses
        blocked = Path(self.env.tmp) / "blocked"
        blocked.write_text("a file where a directory is needed", encoding="utf-8")
        job = self.a.submit(self.ds).json()
        settings = dataclasses.replace(self.env.worker_settings(), artifact_root=str(blocked))
        try:  # the failure may surface when the worker is built or when it saves the artifact; either way nothing may be registered
            w = svc_jobs.Worker(self.env.worker_url, settings)
            self.addCleanup(w.close)
            w.run_once()
        except Exception:
            pass
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions")[0][0], 0)
        self.assertNotEqual(self.a.ok("GET", "/training-requests/" + job["job_id"])["state"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
