"""Findings of the security audit of 2026-12-24, each reproduced here before it was fixed. Synthetic data, local database."""
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import dataclasses
    import svc_api
    import svc_db

ML = Path(__file__).resolve().parents[2]
WD = "WITHDRAWAL_RISK"
Q = {"learner_id": "L1", "course_id": "C1", "as_of": 320.0}


class Http(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client(cls.env.load(ML_METRICS_TOKEN="m" * 32))
        cls.a = kit.Institution(cls.env, cls.client, "T-A")

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def assertClientError(self, response):
        self.assertGreaterEqual(response.status_code, 400, response.text)
        self.assertLess(response.status_code, 500, response.text)

    def test_a_non_ascii_metrics_header_is_refused_not_a_server_error(self):
        r = self.client.get("/metrics", headers={"Authorization": "Bearer caf\u00e9".encode("latin-1")})
        self.assertEqual(r.status_code, 401, r.text)

    def test_deeply_nested_json_is_a_client_error(self):
        body = '{"entity": "learner", "record": {"a": ' + "[" * 100000 + "]" * 100000 + "}}"
        self.assertClientError(self.client.post(self.a.base + "/records", content=body, headers=dict(self.a.req, **{"Content-Type": "application/json"})))

    def test_a_nul_character_in_an_identifier_is_a_client_error(self):
        rev = self.env.headers("T-A", "T-A-rev", ["institution_reviewer"])
        self.assertClientError(self.a.call("POST", "/revocations", {"scope": "sources", "ids": ["a\u0000b"], "reason": "test"}, rev))
        self.assertClientError(self.a.call("POST", "/objectives/%s/predictions" % WD, dict(Q, learner_id="a\u0000b")))
        self.assertClientError(self.a.call("GET", "/models/a%00b"))

    def test_a_non_finite_query_number_is_a_client_error(self):
        for path in ("/objectives/%s/monitoring?now=nan" % WD, "/feature-compatibility?as_of=inf"):
            self.assertClientError(self.a.call("GET", path))

    def test_responses_are_not_cacheable_or_sniffable(self):
        for r in (self.a.call("GET", "/config"), self.a.call("GET", "/config", headers={"Authorization": "Bearer x"}), self.client.get("/health")):
            self.assertEqual(r.headers.get("cache-control"), "no-store")
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

    def test_production_publishes_no_api_browser(self):
        cl = self.env.client(dataclasses.replace(self.env.settings, environment="production"))
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(cl.get(path).status_code, 404, path)
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)

    def test_readiness_probes_do_not_each_open_a_database_connection(self):
        cl = self.env.client(self.env.load(ML_READY_CACHE_SECONDS="5"))
        with mock.patch.object(svc_api.db, "connect", wraps=svc_db.connect) as connect:
            for _ in range(20):
                self.assertEqual(cl.get("/ready").status_code, 200)
        self.assertLessEqual(connect.call_count, 2)


class Limits(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client(cls.env.load(ML_MAX_QUEUED_JOBS_PER_TENANT="2"))
        cls.a = kit.Institution(cls.env, cls.client, "T-A")
        cls.b = kit.Institution(cls.env, cls.client, "T-B", load=False)

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def test_one_tenant_cannot_fill_the_training_queue(self):
        ds = self.a.dataset()
        codes = [self.a.submit(ds, reason="r", partition=dict(kit.PART1, eval_to=395 + i)).status_code for i in range(3)]
        self.assertEqual(codes, [202, 202, 429])
        self.assertEqual(self.a.submit(ds, reason="r", partition=dict(kit.PART1, eval_to=395)).status_code, 202)  # repeating a queued request is not a new job

    def test_requests_of_one_tenant_are_rate_limited_without_touching_another(self):
        cl = self.env.client(self.env.load(ML_RATE_LIMIT_PER_MINUTE="5"))
        answers = [cl.get(self.a.base + "/config", headers=self.a.req) for _ in range(7)]
        self.assertEqual([r.status_code for r in answers], [200] * 5 + [429] * 2)
        self.assertTrue(answers[-1].headers.get("retry-after"))
        self.assertNotEqual(cl.get(self.b.base + "/config", headers=self.b.req).status_code, 429)


class Configuration(unittest.TestCase):
    @unittest.skipIf(kit.MISSING, str(kit.MISSING))
    def test_production_tokens_live_at_most_an_hour_unless_configured(self):
        env = {"ML_DATABASE_URL": "postgresql://h/db", "ML_ARTIFACT_ROOT": "a", "ML_AUTH_ISSUER": "i", "ML_AUTH_AUDIENCE": "a", "ML_AUTH_JWKS_FILE": "k", "ML_POLICY_FILE": str(ML / "docker" / "nothing")}
        with mock.patch("svc_config.open", mock.mock_open(read_data="{}"), create=True):
            self.assertEqual(kit.svc_config.load(env).max_token_seconds, 3600)
            self.assertEqual(kit.svc_config.load(dict(env, ML_AUTH_MAX_TOKEN_SECONDS="7200")).max_token_seconds, 7200)

    def test_the_container_installs_only_packages_whose_hash_is_pinned(self):
        lock = (ML / "pipeline" / "l2" / "service" / "requirements.lock").read_text(encoding="utf-8").replace("\\\n", " ")
        lines = [x for x in lock.splitlines() if x.strip() and not x.lstrip().startswith("#")]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r"==\S+\s+--hash=sha256:[0-9a-f]{64}")
        self.assertIn("--require-hashes", (ML / "docker" / "Dockerfile").read_text(encoding="utf-8"))

    def test_every_operator_limit_reaches_the_containers_and_an_empty_value_keeps_the_default(self):
        compose = (ML / "docker" / "compose.yaml").read_text(encoding="utf-8")
        names = ["ML_AUTH_MAX_TOKEN_SECONDS", "ML_RATE_LIMIT_PER_MINUTE", "ML_MAX_QUEUED_JOBS_PER_TENANT", "ML_MAX_RECORDS_PER_TENANT", "ML_MAX_BODY_BYTES", "ML_LOCK_TIMEOUT_MS",
                 "ML_READY_CACHE_SECONDS", "ML_AUTH_JWKS_MIN_REFRESH_SECONDS", "ML_AUTH_JWKS_MAX_AGE_SECONDS"]
        for name in names:
            self.assertIn("%s: ${%s:-}" % (name, name), compose)
        env = {"ML_ENV": "test", "ML_DATABASE_URL": "postgresql://u@h/d", "ML_ARTIFACT_ROOT": "a", "ML_AUTH_ISSUER": "i", "ML_AUTH_AUDIENCE": "a", "ML_AUTH_MODE": "dev", "ML_AUTH_DEV_SECRET": "x" * 32}
        import svc_config
        self.assertEqual(svc_config.load(dict(env, **{n: "" for n in names})), svc_config.load(env))

    def test_only_the_database_and_setup_containers_see_the_administrator_password(self):
        text = (ML / "docker" / "compose.yaml").read_text(encoding="utf-8")
        blocks = dict(re.findall(r"^  (\w+):[^\n]*\n((?:(?:    .*)?\n)+)", text, re.M))
        for service in ("api", "worker"):
            self.assertNotIn("env_file", blocks[service], service)  # the whole .env holds every password
            self.assertNotIn("POSTGRES_PASSWORD", blocks[service], service)
            self.assertIn("no-new-privileges", blocks[service], service)
            self.assertIn("cap_drop", blocks[service], service)


if __name__ == "__main__":
    unittest.main()
