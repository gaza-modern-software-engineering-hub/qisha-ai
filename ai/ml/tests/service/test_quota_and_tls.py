"""OPEN-09 (storage quota) and OPEN-06 (database transport). Synthetic data."""
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import svc_config
    import svc_platform
    import q21_sim as sim


class Quota(kit.Base):
    def test_a_tenant_cannot_store_more_records_than_its_quota(self):
        env = kit.Env()
        self.addCleanup(env.close)
        client = env.client(env.load(ML_MAX_RECORDS_PER_TENANT="3"))
        a = kit.Institution(env, client, "T-A", load=False)
        record = lambda n: {"entity": "learner", "record": dict(sim._env("T-A", "sis"), learner_id="L%d" % n)}
        for n in range(3):
            self.assertEqual(a.call("POST", "/records", record(n)).status_code, 200)
        r = a.call("POST", "/records", record(3))
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (409, "tenant_storage_quota"), r.text)
        self.assertEqual(a.call("POST", "/records", record(0)).status_code, 200)  # an identical record stores nothing
        rejected = {"entity": "learner", "record": {"tenant_id": "T-A"}}
        r = a.call("POST", "/record-batches", {"items": [rejected] * 3})
        self.assertEqual(r.status_code, 409, r.text)  # quarantined rows are stored too
        self.assertEqual(env.sql("SELECT (SELECT count(*) FROM qisha_ml.canonical_records) + (SELECT count(*) FROM qisha_ml.quarantine)")[0][0], 3)

    def test_the_tenant_is_not_recounted_on_every_request(self):
        env = kit.Env()
        self.addCleanup(env.close)
        client = env.client(env.load(ML_MAX_RECORDS_PER_TENANT="1000"))
        a = kit.Institution(env, client, "T-A", load=False)
        seen = []
        real = svc_platform.ServicePlatform._count_records
        with mock.patch.object(svc_platform.ServicePlatform, "_count_records", lambda self, t: seen.append(t) or real(self, t)):
            for n in range(5):
                self.assertEqual(a.call("POST", "/records", {"entity": "learner", "record": dict(sim._env("T-A", "sis"), learner_id="L%d" % n)}).status_code, 200)
        self.assertEqual(len(seen), 1, seen)


class Transport(unittest.TestCase):
    ENV = {"ML_DATABASE_URL": "postgresql://u@db.school.edu/qisha", "ML_ARTIFACT_ROOT": "a", "ML_AUTH_ISSUER": "i", "ML_AUTH_AUDIENCE": "a", "ML_ENV": "test", "ML_AUTH_MODE": "dev",
           "ML_AUTH_DEV_SECRET": "x" * 32}

    @unittest.skipIf(kit.MISSING, str(kit.MISSING))
    def test_when_tls_is_required_an_unverified_connection_is_refused_at_start(self):
        svc_config.load(self.ENV)  # off by default
        with self.assertRaises(svc_config.ConfigError):
            svc_config.load(dict(self.ENV, ML_DB_REQUIRE_TLS="1"))
        with self.assertRaises(svc_config.ConfigError):
            svc_config.load(dict(self.ENV, ML_DB_REQUIRE_TLS="1", ML_DATABASE_URL=self.ENV["ML_DATABASE_URL"] + "?sslmode=require"))
        svc_config.load(dict(self.ENV, ML_DB_REQUIRE_TLS="1", ML_DATABASE_URL=self.ENV["ML_DATABASE_URL"] + "?sslmode=verify-full"))


if __name__ == "__main__":
    unittest.main()
