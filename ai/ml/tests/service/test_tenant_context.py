"""OPEN-01: with the signed tenant context enabled, the application database password alone no longer selects a tenant. Synthetic data."""
import os
import tempfile
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import psycopg
    import svc_context
    import svc_db

WD = "WITHDRAWAL_RISK"
COUNT = "SELECT count(*) FROM qisha_ml.canonical_records"


class SignedContext(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.tmp = tempfile.mkdtemp(prefix="qctx")
        cls.key_file = os.path.join(cls.tmp, "context.key")
        cls.client = cls.env.client()
        cls.a = kit.Institution(cls.env, cls.client, "T-A")
        cls.b = kit.Institution(cls.env, cls.client, "T-B", sizes=(5, 5, 5))
        cls.stolen_before = cls.env.sql(COUNT, url=cls.env.api_url, tenant="T-B")[0][0]
        svc_context.provision(cls.key_file)
        svc_context.enable(cls.env.admin_url, svc_context.load_keys(cls.key_file))
        cls.patch = mock.patch.dict(os.environ, {"ML_TENANT_CONTEXT_KEY_FILE": cls.key_file})
        cls.patch.start()
        cls.client = cls.env.client()
        cls.a.client = cls.b.client = cls.client

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.env.close()

    def forged(self, url, tenant, signature):
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, false), set_config('app.tenant_sig', %s, false)", (tenant, signature))
            return conn.execute(COUNT).fetchone()[0]

    def test_the_password_alone_reads_and_writes_nothing(self):
        self.assertGreater(self.stolen_before, 0)  # the weakness, before the layer was enabled
        for url in (self.env.api_url, self.env.worker_url):
            self.assertEqual(self.env.sql(COUNT, url=url, tenant="T-B")[0][0], 0)
        self.assertEqual(self.env.sql("UPDATE qisha_ml.model_versions SET payload = payload", url=self.env.api_url, tenant="T-A"), 0)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.env.sql("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id) VALUES ('T-B', 'x', 'x', 'x', 'x')", url=self.env.api_url, tenant="T-B")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.env.sql("SELECT * FROM qisha_ml.context_keys", url=self.env.api_url)

    def test_a_forged_or_borrowed_signature_is_refused(self):
        key = svc_context.load_keys(self.key_file)[0]
        with psycopg.connect(self.env.api_url, autocommit=True) as other:
            borrowed = svc_context.sign(key, "T-B", other.info.backend_pid)
        self.assertEqual(self.forged(self.env.api_url, "T-B", borrowed), 0)
        self.assertEqual(self.forged(self.env.api_url, "T-B", "9999999999:" + "0" * 64), 0)
        self.assertEqual(self.forged(self.env.api_url, "T-B", "not-a-signature"), 0)
        with psycopg.connect(self.env.api_url, autocommit=True) as conn:
            svc_db.set_tenant(conn, "T-B")
            self.assertGreater(conn.execute(COUNT).fetchone()[0], 0)
            conn.execute("SELECT set_config('app.tenant_id', 'T-A', false)")  # a signature is for one tenant
            self.assertEqual(conn.execute(COUNT).fetchone()[0], 0)
            svc_db.set_tenant(conn, "")
            self.assertEqual(conn.execute("SELECT current_setting('app.tenant_sig')").fetchone()[0], "")

    def test_the_whole_lifecycle_still_works(self):
        done = self.a.train(self.env.worker())
        self.assertEqual(done["state"], "COMPLETED", done)
        self.a.ok("POST", "/objectives/%s/predictions" % WD, {"learner_id": self.a.ids[3][0], "course_id": "C-T-A-3", "as_of": 320.0})
        r = self.client.post(self.a.base + "/retention/deletions", json={"category": "ml.learner_data", "job_id": "J1", "schedule_version_ref": "S1"},
                             headers=self.env.headers("T-A", "T-A-p", ["platform_reviewer"]))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreater(self.env.sql(COUNT + " WHERE tenant_id = 'T-B'")[0][0], 0)

    def test_an_unusable_key_is_reported_by_readiness_and_every_start(self):
        wrong = os.path.join(self.tmp, "wrong.key")
        svc_context.provision(wrong)
        for path, code in (("", "tenant_context_key_required"), (os.path.join(self.tmp, "absent.key"), "tenant_context_key_invalid"), (wrong, "tenant_context_key_rejected")):
            with self.subTest(code), mock.patch.dict(os.environ, {"ML_TENANT_CONTEXT_KEY_FILE": path}):
                client = self.env.client()
                ready = client.get("/ready")
                self.assertEqual((ready.status_code, ready.json()["dependencies"]["database"]), (503, code), ready.text)
                r = client.get(self.b.base + "/config", headers=self.b.req)
                self.assertEqual((r.status_code, r.json()["error"]["code"]), (503, code), r.text)
                with self.assertRaisesRegex(svc_db.Unavailable, code):
                    self.env.worker()
        self.assertEqual(self.client.get("/ready").status_code, 200)

    def test_pooled_connections_carry_no_tenant_between_requests(self):
        for inst in (self.a, self.b, self.a):
            inst.ok("GET", "/config")
        units = [u for u in self.client.app.state.pool.items.queue if u is not None]
        self.assertTrue(units)
        for u in units:
            self.assertEqual(u.conn.execute("SELECT current_setting('app.tenant_id'), current_setting('app.tenant_sig')").fetchone(), ("", ""))

    def test_a_service_without_the_key_says_so(self):
        with mock.patch.dict(os.environ, {"ML_TENANT_CONTEXT_KEY_FILE": ""}):
            r = self.env.client().get(self.b.base + "/config", headers=self.b.req)
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["error"]["code"], "tenant_context_key_required")
        with mock.patch.dict(os.environ, {"ML_TENANT_CONTEXT_KEY_FILE": ""}), self.assertRaisesRegex(svc_db.Unavailable, "tenant_context_key_required"):
            self.env.worker()


class Rotation(kit.Base):
    def test_two_keys_during_rotation_then_only_the_new_one_and_disable(self):
        env = kit.Env()
        self.addCleanup(env.close)
        env.tenant("T-A")
        tmp = tempfile.mkdtemp(prefix="qctx")
        old, new = os.path.join(tmp, "old"), os.path.join(tmp, "new")
        svc_context.provision(old)
        svc_context.provision(new)
        with self.assertRaises(FileExistsError):
            svc_context.provision(old)
        k_old, k_new = svc_context.load_keys(old)[0], svc_context.load_keys(new)[0]

        def visible(key):
            with psycopg.connect(env.api_url, autocommit=True) as conn:
                conn.execute("SELECT set_config('app.tenant_id', 'T-A', false), set_config('app.tenant_sig', %s, false)", (svc_context.sign(key, "T-A", conn.info.backend_pid),))
                return conn.execute("SELECT count(*) FROM qisha_ml.tenants").fetchone()[0]

        svc_context.enable(env.admin_url, [k_new, k_old])
        self.assertEqual((visible(k_new), visible(k_old)), (1, 1))
        svc_context.enable(env.admin_url, [k_new])
        self.assertEqual((visible(k_new), visible(k_old)), (1, 0))
        svc_context.disable(env.admin_url)
        self.assertEqual(env.sql("SELECT count(*) FROM qisha_ml.tenants", url=env.api_url, tenant="T-A")[0][0], 1)


if __name__ == "__main__":
    unittest.main()
