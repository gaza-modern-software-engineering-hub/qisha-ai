"""QALE through HTTP, database and worker: training, evaluation, activation, serving, explanation, revocation, restart, and the real-serving guard."""
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import svc_platform


class Lifecycle(kit.Base):
    """One ordered story; each step depends on the previous ones."""

    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client()
        cls.a = kit.Institution(cls.env, cls.client)
        cls.worker = cls.env.worker()
        cls.ds = cls.a.dataset()

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def test_1_training_runs_outside_the_request_and_is_idempotent(self):
        first = self.a.submit(self.ds)
        self.assertEqual(first.status_code, 202, first.text)
        job = first.json()
        self.assertEqual((job["state"], job["replayed"]), ("QUEUED", False))
        again = self.a.submit(self.ds).json()
        self.assertEqual((again["job_id"], again["replayed"]), (job["job_id"], True))
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.model_versions")[0][0], 0)
        self.worker.run_once()
        done = self.a.ok("GET", "/training-requests/" + job["job_id"])
        self.assertEqual((done["state"], done["decision"]), ("COMPLETED", "PASS"), done)
        type(self).v1, type(self).rid = done["version"], done["request_id"]
        self.assertEqual(self.a.ok("GET", "/training-requests/" + self.rid)["status"], "COMPLETED")
        self.assertIsNone(self.worker.run_once())

    def test_2_experiment_record_binds_data_configuration_and_artifact(self):
        x = self.a.ok("GET", "/experiments")
        self.assertEqual(len(x), 1)
        for key in ("dataset_fingerprints", "artifact_fingerprint", "seed", "environment_fingerprint", "feature_config", "training_config", "metrics", "partition", "known_limitations"):
            self.assertTrue(x[0].get(key) is not None, key)
        self.assertEqual(x[0]["experiment_type"], "SYNTHETIC_EXPERIMENT")

    def test_3_nothing_serves_before_controlled_activation(self):
        self.assertIsNone(self.a.predict()["model_version"])
        r = self.a.review(self.v1, "APPROVE", self.a.req | {})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.a.review(self.v1, "ACTIVATE").status_code, 409)
        self.a.activate(self.v1)
        self.assertEqual(self.a.ok("GET", "/objectives/%s/model-availability" % kit.WD)["model_version"], self.v1)

    def test_4_prediction_with_explanation_bound_to_the_model(self):
        out = self.a.predict()
        pred = out["prediction"]
        self.assertEqual(out["model_version"], self.v1)
        self.assertTrue(0 <= pred["score"] <= 1, pred)
        self.assertTrue(pred.get("explanation"), pred)
        self.assertEqual(len(out["measurement_snapshot_sha256"]), 64)
        self.a.predict()
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.prediction_log")[0][0], 1)

    def test_5_monitoring_reports_served_predictions(self):
        rep = self.a.ok("GET", "/objectives/%s/monitoring" % kit.WD, headers=self.a.rev)
        self.assertTrue(rep["monitored"])
        self.assertEqual(rep["served_predictions"]["count"], 1)

    def test_6_state_survives_a_service_restart(self):
        client = self.env.client()
        a = kit.Institution(self.env, client, register=False, load=False)
        a.ids = self.a.ids
        self.assertEqual(a.predict()["model_version"], self.v1)
        self.assertEqual(a.predict()["prediction"]["score"], self.a.predict()["prediction"]["score"])
        self.assertEqual(a.send(__import__("q21_sim").institution_records("T-A", ["ONLINE"])), {"DUPLICATE_IGNORED": 1})

    def test_7_a_corrupted_artifact_is_never_loaded(self):
        import glob
        import os
        files = glob.glob(os.path.join(self.env.settings.artifact_root, "T-A", "*.json"))
        self.assertEqual(len(files), 1)
        with open(files[0], encoding="utf-8") as f:
            good = f.read()
        try:
            with open(files[0], "w", encoding="utf-8", newline="\n") as f:
                f.write(good.replace("0.", "1.", 1))
            self.assertIsNone(self.a.predict()["model_version"])
        finally:
            with open(files[0], "w", encoding="utf-8", newline="\n") as f:
                f.write(good)
        self.assertEqual(self.a.predict()["model_version"], self.v1)

    def test_8_the_real_mode_never_serves_a_simulated_model(self):
        real = self.env.client(self.env.load(ML_SERVING_MODE="real"))
        a = kit.Institution(self.env, real, register=False, load=False)
        a.ids = self.a.ids
        out = a.predict()
        self.assertIsNone(out["model_version"])
        self.assertIsNone(out["prediction"].get("score"))
        self.assertIn(svc_platform.SYNTHETIC_BLOCK, str(out["prediction"]))
        self.assertEqual(a.ok("GET", "/objectives/%s/model-availability" % kit.WD)["state"], "MODEL_UNAVAILABLE")
        self.assertTrue(out["measurements"])

    def test_9_revocation_stops_serving_immediately(self):
        r = self.a.call("POST", "/revocations", {"scope": "learners", "ids": self.a.ids[1][:2], "reason": "CONSENT_WITHDRAWN"}, self.a.rev)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["models_revoked"], [self.v1])
        self.assertIsNone(self.a.predict()["model_version"])
        self.assertEqual(self.a.ok("GET", "/models/" + self.v1)["state"], "REVOKED")
        self.assertTrue(self.env.sql("SELECT count(*) FROM qisha_ml.audit_log WHERE operation = 'revokeData' AND outcome = 'OK'")[0][0])


if __name__ == "__main__":
    unittest.main()
