"""Model lifecycle through a REAL uvicorn server over TCP (not the in-process TestClient): availability, training, evaluation, approval, activation, prediction with explanation, a second
model, rollback, revocation, artifact corruption, rights, restart, concurrent lifecycle calls, and MODEL_UNAVAILABLE in real serving mode. Synthetic institution, throwaway database."""
import glob
import os
import threading
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import svc_admin
    import svc_api
    import svc_httpkit as hk
    import svc_platform

OBJ = "/objectives/%s/" % (kit.WD if not kit.MISSING else "X")
PART2 = {"dev_cutoff": 295, "eval_from": 300, "eval_to": 380}


class HttpLifecycle(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.server = hk.Server(svc_api.create_app(cls.env.settings))
        cls.a = kit.Institution(cls.env, cls.server.client())
        cls.b = kit.Institution(cls.env, cls.server.client(), "T-B", sizes=(40, 40, 90), seed=4)
        cls.worker = cls.env.worker()
        cls.ds = cls.a.dataset()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.env.close()

    def avail(self, inst=None):
        return (inst or self.a).ok("GET", OBJ + "model-availability")

    def predict(self, inst=None, **kw):
        return (inst or self.a).predict(**kw)

    def test_01_nothing_serves_before_training_and_after_training_until_activation(self):
        self.assertEqual(self.avail()["state"], "MODEL_UNAVAILABLE")
        self.assertIsNone(self.predict()["model_version"])
        done = self.a.train(self.worker, self.ds)
        type(self).v1 = done["version"]
        self.assertEqual((done["state"], done["decision"]), ("COMPLETED", "PASS"))
        self.assertEqual(self.avail()["state"], "CANDIDATE_AVAILABLE")
        self.assertIsNone(self.predict()["model_version"])
        self.assertEqual(self.a.review(self.v1, "ACTIVATE").status_code, 409)  # cannot skip approval

    def test_02_controlled_activation_then_prediction_with_explanation_bound_to_the_model(self):
        self.assertEqual(self.a.review(self.v1, "APPROVE").status_code, 200)
        self.assertEqual(self.a.review(self.v1, "ACTIVATE").json()["state"], "ACTIVE")
        out = self.predict()
        self.assertEqual(out["model_version"], self.v1)
        self.assertEqual(out["readiness_state"], "MODEL_ELIGIBLE")
        self.assertIn("simulated", str(self.a.ok("GET", "/models/" + self.v1)).lower())

    def test_03_a_second_candidate_that_is_not_independently_evaluated_cannot_displace_the_active_model(self):
        done = self.a.train(self.worker, self.ds, partition=PART2, reason="second")
        type(self).v2 = done["version"]
        self.assertNotEqual(self.v2, self.v1)
        self.assertEqual(self.a.ok("GET", "/models/" + self.v2)["state"], "EVALUATION_REQUIRED")  # the smaller window gave too little independent evaluation data
        self.assertEqual(self.a.review(self.v2, "APPROVE").status_code, 409)
        self.assertEqual(self.a.review(self.v2, "ACTIVATE").status_code, 409)
        self.assertEqual(self.avail()["model_version"], self.v1)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE tenant_id = 'T-A' AND state = 'ACTIVE'")[0][0], 1)

    def test_04_rollback_is_refused_for_the_active_model_and_for_a_candidate(self):
        # Refusals: the active model must not change. The success path is HttpRollback below.
        for target in (self.v1, self.v2):
            r = self.a.review(target, "ROLLBACK")
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("rollback_target_must_be_a_superseded_version", r.text)
        self.assertEqual(self.avail()["model_version"], self.v1)
        self.assertEqual(self.predict()["model_version"], self.v1)

    def test_05_another_tenant_sees_nothing_of_it(self):
        self.assertEqual(self.avail(self.b)["state"], "MODEL_UNAVAILABLE")
        self.assertEqual(self.b.call("GET", "/models/" + self.v1).status_code, 404)
        self.assertEqual(self.b.call("POST", "/models/%s/review" % self.v1, {"decision": "REVOKE", "note": "x"}, self.b.rev).status_code, 404)

    def test_06_a_corrupted_artifact_is_never_served_and_serving_resumes_when_restored(self):
        files = glob.glob(os.path.join(self.env.settings.artifact_root, "T-A", "*.json"))
        self.assertTrue(files)
        saved = {}
        for p in files:
            with open(p, encoding="utf-8") as f:
                saved[p] = f.read()
        try:
            for p, text in saved.items():
                with open(p, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text.replace("0.", "1.", 1))
            out = self.predict()
            self.assertIsNone(out["model_version"])
            self.assertIsNone(out["prediction"].get("score"))
            self.assertFalse(self.avail()["available"])
        finally:
            for p, text in saved.items():
                with open(p, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
        self.assertEqual(self.predict()["model_version"], self.v1)

    def test_07_state_survives_a_restart_of_the_server(self):
        self.server.stop()
        type(self).server = hk.Server(svc_api.create_app(self.env.settings))
        self.a.client = self.server.client()
        self.assertEqual(self.avail()["model_version"], self.v1)
        self.assertEqual(self.predict()["model_version"], self.v1)

    def test_08_concurrent_lifecycle_calls_over_http_leave_one_consistent_state(self):
        codes = []

        def go(decision, version):
            codes.append(self.a.review(version, decision).status_code)
        threads = [threading.Thread(target=go, args=("ACTIVATE", self.v2)) for _ in range(3)] + [threading.Thread(target=go, args=("REVOKE", self.v2)) for _ in range(2)]
        [t.start() for t in threads]
        [t.join(180) for t in threads]
        self.assertNotIn(500, codes)
        active = self.env.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE tenant_id = 'T-A' AND state = 'ACTIVE'")[0][0]
        self.assertLessEqual(active, 1)
        self.assertEqual(self.avail()["available"], active == 1)

    def test_10_revocation_of_learner_data_removes_the_model_and_leaves_MODEL_UNAVAILABLE(self):
        r = self.a.call("POST", "/revocations", {"scope": "learners", "ids": self.a.ids[1][:2], "reason": "CONSENT_WITHDRAWN"}, self.a.rev)
        self.assertEqual(r.status_code, 200, r.text)
        out = self.avail()
        self.assertEqual((out["state"], out["available"]), ("MODEL_UNAVAILABLE", False))
        self.assertIsNone(self.predict()["model_version"])

    def test_09_real_serving_mode_never_serves_a_simulated_model_over_http(self):
        srv = hk.Server(svc_api.create_app(self.env.load(ML_SERVING_MODE="real")))
        try:
            real = kit.Institution(self.env, srv.client(), register=False, load=False)
            real.ids = self.a.ids
            out = real.predict()
            self.assertIsNone(out["model_version"])
            self.assertIn(svc_platform.SYNTHETIC_BLOCK, str(out["prediction"]))
            self.assertEqual(real.ok("GET", OBJ + "model-availability")["state"], "MODEL_UNAVAILABLE")
        finally:
            srv.stop()


class HttpRollback(kit.Base):
    """The SUCCESS path of rollback. The paired-gain criterion is relaxed for this synthetic throwaway database only, so that a second model can become eligible and supersede the first;
    the unrelaxed gate (a candidate that does not beat the active model is rejected) is left as it is everywhere else."""

    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env(policy={"promotion_min_ap_gain": -1.0})
        cls.server = hk.Server(svc_api.create_app(cls.env.settings))
        cls.a = kit.Institution(cls.env, cls.server.client())

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.env.close()

    def states(self, *versions):
        return {v: self.a.ok("GET", "/models/" + v)["state"] for v in versions}

    def test_rollback_restores_the_superseded_model_and_it_serves_after_a_restart(self):
        worker = self.env.worker()
        v1 = self.a.train(worker, self.a.dataset())["version"]
        self.assertEqual(self.a.review(v1, "APPROVE").status_code, 200)
        self.assertEqual(self.a.review(v1, "ACTIVATE").status_code, 200)
        svc_admin.set_clock(self.env.admin_url, self.env.settings, 600)
        records, self.a.ids[4] = kit.sim.cohort_records("T-A", 4, 90, self.a.seed, self.a.sp)
        self.a.send(records)
        done = self.a.train(worker, self.a.dataset(), partition={"dev_cutoff": 395, "eval_from": 400, "eval_to": 499}, reason="retrain", kind="retraining")
        v2 = done["version"]
        self.assertEqual(done["decision"], "PASS")
        self.assertEqual(self.a.review(v2, "APPROVE").status_code, 200)
        self.assertEqual(self.a.review(v2, "ACTIVATE").status_code, 200)
        self.assertEqual(self.states(v1, v2), {v1: "SUPERSEDED", v2: "ACTIVE"})
        self.assertEqual(self.a.predict()["model_version"], v2)

        self.assertNotEqual(self.a.review(v1, "ROLLBACK", self.a.req).status_code, 200)  # the requester role cannot roll back
        self.assertEqual(self.states(v2)[v2], "ACTIVE")
        r = self.a.review(v1, "ROLLBACK")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["active"], v1)
        self.assertEqual(self.states(v1)[v1], "ACTIVE")
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE tenant_id = 'T-A' AND state = 'ACTIVE'")[0][0], 1)
        self.assertNotEqual(self.states(v2)[v2], "ACTIVE")
        self.assertEqual(self.a.predict()["model_version"], v1)

        self.server.stop()
        type(self).server = hk.Server(svc_api.create_app(self.env.settings))
        self.a.client = self.server.client()
        self.assertEqual(self.a.ok("GET", OBJ + "model-availability")["model_version"], v1)
        self.assertEqual(self.a.predict()["model_version"], v1)


if __name__ == "__main__":
    unittest.main()
