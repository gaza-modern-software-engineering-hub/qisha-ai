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
        svc = JobService(record_event=events.append, permit=lambda *a: True, **kw)
        svc.enqueue(P, job_id="job-1", job_type="calc.run",
                    resource_ref="run-1", idempotency_key="k-1")
        return svc, events

    def test_lease_failure_unavailable_and_reaper(self):
        now = [1000.0]
        svc, _ = self.service(clock=lambda: now[0])
        leased = svc.lease("job-1", worker_id="w-1", ttl=10,
                           reauthorize=lambda job: True)
        with self.assertRaises(JobError):  # lease fence
            svc.complete("job-1", worker_id="w-2")
        now[0] += 11
        self.assertEqual(svc.reap_expired(), ["job-1"])
        leased = svc.lease("job-1", worker_id="w-1",
                           reauthorize=lambda j: True)
        view = svc.fail("job-1", worker_id="w-1",
                        error_code="calc_failed", retryable=False,
                        lease_epoch=leased["lease_epoch"])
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
        self.assertEqual(matrix["NFR-027"], "partial_local")

    def test_heartbeat_ttl_and_dead_and_audit_failure(self):
        svc, events = self.service()
        leased = svc.lease("job-1", worker_id="w-1",
                           reauthorize=lambda j: True)
        for bad in (-1, True, "x"):
            with self.assertRaises(JobError):
                svc.heartbeat("job-1", worker_id="w-1", ttl=bad,
                              lease_epoch=leased["lease_epoch"])
        view = svc.fail("job-1", worker_id="w-1",
                        error_code="boom",
                        lease_epoch=leased["lease_epoch"])
        self.assertEqual(view["state"], "ready")
        def deny(event):
            raise RuntimeError("audit down")
        svc2 = JobService(record_event=deny, permit=lambda *a: True)
        with self.assertRaises(JobError) as ctx:
            svc2.enqueue(P, job_id="j", job_type="t",
                         resource_ref="r", idempotency_key="k")
        self.assertEqual(ctx.exception.status, 503)
        self.assertIn('"=2+2', scan_output('"=2+2"'))
        with self.assertRaises(JobError):
            scan_output("token=abc123")

    def test_expired_lease_cannot_bypass_retry_limit_without_reaper(self):
        now = [1000.0]
        svc, events = self.service(clock=lambda: now[0])
        for attempt in range(3):
            leased = svc.lease("job-1", worker_id="w-1", ttl=1,
                               reauthorize=lambda job: True)
            self.assertEqual(leased["attempts"], attempt + 1)
            now[0] += 2
        with self.assertRaises(JobError) as ctx:
            svc.lease("job-1", worker_id="w-2", ttl=1,
                      reauthorize=lambda job: True)
        self.assertEqual(ctx.exception.status, 409)
        view = svc.status(P, "job-1")
        self.assertEqual(view["attempts"], 3)
        self.assertEqual(view["state"], "dead")
        self.assertEqual(view["result"], {"state": "unavailable", "reason_code": "lease_expired"})
        self.assertEqual(events[-1]["type"], "job.reaped")

    def test_retry_exhaustion_audit_failure_preserves_lease(self):
        now = [1000.0]
        svc, events = self.service(clock=lambda: now[0])
        for _ in range(3):
            svc.lease("job-1", worker_id="w-1", ttl=1,
                      reauthorize=lambda job: True)
            now[0] += 2
        before = dict(svc._jobs[(P["tenant_id"], "job-1")])
        def fail(event):
            raise OSError("audit unavailable")
        svc.record_event = fail
        with self.assertRaises(JobError) as ctx:
            svc.lease("job-1", worker_id="w-2", ttl=1,
                      reauthorize=lambda job: True)
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(svc._jobs[(P["tenant_id"], "job-1")], before)

    def test_job_identifiers_reject_trailing_line_break(self):
        svc, _ = self.service()
        with self.assertRaises(JobError):
            svc.enqueue(P, job_id="job-2\n", job_type="calc.run",
                        resource_ref="run-1", idempotency_key="key-2")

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
