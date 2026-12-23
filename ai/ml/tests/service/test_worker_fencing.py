"""A worker that loses its lease must not publish, change the registry or finish its job; database outages must not kill a worker. Real PostgreSQL, synthetic data."""
import threading
import time
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import svc_jobs


def versions(env):
    return env.sql("SELECT count(*) FROM qisha_ml.model_versions")[0][0]


class Fencing(kit.Base):
    def setUp(self):
        self.env = kit.Env()
        self.addCleanup(self.env.close)
        self.client = self.env.client()
        self.a = kit.Institution(self.env, self.client)
        self.ds = self.a.dataset()
        self.job_id = self.a.submit(self.ds).json()["job_id"]

    def state(self):
        return self.a.ok("GET", "/training-requests/" + self.job_id)

    def stale_worker(self):
        w = self.env.worker(lease_seconds=3000)  # its own heartbeat will not renew during the test
        job = w.claim()
        self.assertEqual(job["job_id"], self.job_id)
        return w, job

    def test_a_worker_whose_lease_expired_publishes_nothing_and_leaves_an_audit_row(self):
        w, job = self.stale_worker()
        self.env.sql("UPDATE qisha_ml.jobs SET lease_expires_at = now() - interval '1 minute' WHERE job_id = %s", (self.job_id,))
        w.execute(job)
        self.assertEqual(versions(self.env), 0)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.experiments")[0][0], 0)
        self.assertNotIn(self.state()["state"], ("COMPLETED", "FAILED"))
        rows = self.env.sql("SELECT principal, outcome, detail FROM qisha_ml.audit_log WHERE operation = 'worker_lease_lost'")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][0], rows[0][1]), ("worker:" + w.id, "aborted"))
        self.assertIn(self.job_id, rows[0][2])

    def test_a_worker_that_lost_its_job_to_another_worker_cannot_overwrite_the_result(self):
        stale, old = self.stale_worker()
        self.env.sql("UPDATE qisha_ml.jobs SET lease_expires_at = now() - interval '1 minute' WHERE job_id = %s", (self.job_id,))
        healthy = self.env.worker()
        healthy.run_once()  # reaps, requeues, claims and completes
        done = self.state()
        self.assertEqual((done["state"], done["attempts"]), ("COMPLETED", 2))
        self.assertEqual(versions(self.env), 1)
        stale.execute(old)  # the stale worker wakes up late
        self.assertEqual(versions(self.env), 1)
        self.assertEqual(self.state()["state"], "COMPLETED")
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.experiments")[0][0], 1)

    def test_a_job_taken_over_by_another_owner_stops_the_old_owner_even_with_a_live_lease(self):
        w, job = self.stale_worker()
        self.env.sql("UPDATE qisha_ml.jobs SET lease_owner = 'w-someone-else' WHERE job_id = %s", (self.job_id,))
        w.execute(job)
        self.assertEqual(versions(self.env), 0)
        self.assertEqual(self.env.sql("SELECT lease_owner FROM qisha_ml.jobs WHERE job_id = %s", (self.job_id,))[0][0], "w-someone-else")

    def test_terminal_transitions_need_a_live_lease(self):
        w, job = self.stale_worker()
        self.env.sql("UPDATE qisha_ml.jobs SET lease_expires_at = now() - interval '1 minute' WHERE job_id = %s", (self.job_id,))
        self.assertFalse(w._set(w.conn, self.job_id, "COMPLETED"))
        self.assertEqual(self.state()["state"], "VALIDATING")

    def test_the_active_registry_is_untouched_by_a_stale_worker(self):
        healthy = self.env.worker()
        healthy.run_once()
        v1 = self.state()["version"]
        self.a.activate(v1)
        before = self.env.sql("SELECT doc_key, payload FROM qisha_ml.model_registry ORDER BY doc_key")
        job2 = self.a.submit(self.ds, reason="second").json()["job_id"]
        stale = self.env.worker(lease_seconds=3000)
        claimed = stale.claim()
        self.assertEqual(claimed["job_id"], job2)
        self.env.sql("UPDATE qisha_ml.jobs SET lease_expires_at = now() - interval '1 minute' WHERE job_id = %s", (job2,))
        stale.execute(claimed)
        self.assertEqual(self.env.sql("SELECT doc_key, payload FROM qisha_ml.model_registry ORDER BY doc_key"), before)
        self.assertEqual(versions(self.env), 1)

    def test_a_worker_survives_a_database_connection_cut_and_resumes(self):
        w = self.env.worker()
        t = threading.Thread(target=lambda: w.run(poll_seconds=0.2, max_backoff=0.5), daemon=True)
        self.job_cancelled = svc_jobs.cancel(w.conn, self.job_id)  # empty the queue first so the loop idles
        t.start()
        time.sleep(1.0)
        killed = self.env.sql("SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename = 'qisha_worker_login'")[0][0]
        self.assertGreaterEqual(killed, 1)
        time.sleep(1.5)
        self.assertTrue(t.is_alive(), "the worker loop must survive a cut connection")
        self.job_id = self.a.submit(self.ds, reason="after the cut").json()["job_id"]
        for _ in range(120):
            if self.state()["state"] in ("COMPLETED", "FAILED"):
                break
            time.sleep(0.5)
        w.stopping.set()
        t.join(timeout=20)
        self.assertEqual(self.state()["state"], "COMPLETED")
        self.assertEqual(versions(self.env), 1)


if __name__ == "__main__":
    unittest.main()
