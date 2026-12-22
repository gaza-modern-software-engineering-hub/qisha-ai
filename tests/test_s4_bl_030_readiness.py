import json
import threading
import unittest
import urllib.error
import urllib.request
from wsgiref.simple_server import make_server

from qisha.composition import create_jobs_profile
from qisha.modules.m14.jobs import (
    JobError, JobService, l3_gate, readiness_matrix, scan_output)

P = {"user_id": "me-1", "tenant_id": "tenant-a", "role": "MEOfficer"}


class ReadinessTests(unittest.TestCase):
    def service(self, **kw):
        events = []
        svc = JobService(record_event=events.append, **kw)
        svc.enqueue(P, job_id="job-1", job_type="calc.run",
                    resource_ref="run-1", idempotency_key="k-1")
        return svc, events

    def test_lease_failure_unavailable_and_reaper(self):
        now = [1000.0]
        svc, _ = self.service(clock=lambda: now[0])
        svc.lease("job-1", worker_id="w-1", ttl=10,
                  reauthorize=lambda job: True)
        with self.assertRaises(JobError):  # lease fence
            svc.complete("job-1", worker_id="w-2")
        now[0] += 11
        self.assertEqual(svc.reap_expired(), ["job-1"])
        svc.lease("job-1", worker_id="w-1", reauthorize=lambda j: True)
        view = svc.fail("job-1", worker_id="w-1",
                        error_code="calc_failed", retryable=False)
        self.assertEqual(view["state"], "failed")
        self.assertEqual(view["result"]["state"], "unavailable")
        self.assertEqual(view["result"]["reason_code"], "calc_failed")

    def test_authorization_lost_and_idempotency(self):
        svc, _ = self.service()
        again = svc.enqueue(P, job_id="job-2", job_type="calc.run",
                            resource_ref="run-1",
                            idempotency_key="k-1")
        self.assertEqual(again["id"], "job-1")
        with self.assertRaises(JobError):
            svc.lease("job-1", worker_id="w-1",
                      reauthorize=lambda job: False)
        self.assertEqual(svc.status(P, "job-1")["state"], "cancelled")

    def test_l3_gate_scan_and_matrix(self):
        with self.assertRaises(JobError):
            l3_gate(None)
        with self.assertRaises(JobError):
            l3_gate({"jurisdiction": "j", "pia": "p", "dsa": "d",
                     "retention": "r", "safeguards": "s"})
        self.assertIn("'=2+2", scan_output("=2+2,ok"))
        with self.assertRaises(JobError):
            scan_output("password=hunter2")
        matrix = {r["nfr"]: r["status"] for r in readiness_matrix()}
        self.assertEqual(matrix["NFR-028"], "blocked_institutional")
        self.assertEqual(matrix["NFR-027"], "verified_local")

    def test_http_job_status(self):
        svc, _ = self.service()
        app = create_jobs_profile(
            service=svc, resolve_principal=lambda env: dict(P))
        server = make_server("127.0.0.1", 0, app)
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/v1/jobs/job-1",
                    timeout=5) as resp:
                body = json.loads(resp.read())
                self.assertEqual(resp.status, 200)
                self.assertEqual(body["state"], "ready")
                self.assertTrue(resp.headers["X-Request-Id"])
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/v1/jobs/nope",
                    timeout=5)
            with ctx.exception as err:
                self.assertEqual(err.code, 404)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
