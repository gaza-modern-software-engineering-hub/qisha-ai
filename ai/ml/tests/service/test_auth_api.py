"""Authentication, authorisation, tenant boundary over HTTP, contract compatibility, errors and configuration guards."""
import io
import json
import time
import unittest
from pathlib import Path

import svc_testkit as kit

if not kit.MISSING:
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    import svc_config
    import svc_obs

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "integration" / "qale21-api.openapi.json"


class Shared(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client()
        cls.a = kit.Institution(cls.env, cls.client, "T-A", sizes=(12, 12, 12))
        cls.b = kit.Institution(cls.env, cls.client, "T-B", sizes=(12, 12, 12), seed=4)
        cls.dsb = cls.b.dataset()

    @classmethod
    def tearDownClass(cls):
        cls.env.close()


class Tokens(Shared):
    def get(self, headers):
        return self.client.get("/v121/tenants/T-A/config", headers=headers)

    def forged(self, key, alg="HS256", **over):
        now = int(time.time())
        claims = {"iss": "https://issuer.test", "aud": "qisha-ml", "sub": "u", "tenant_id": "T-A", "roles": ["institution_requester"], "iat": now, "exp": now + 60}
        claims.update(over)
        claims = {k: v for k, v in claims.items() if v is not None}
        return {"Authorization": "Bearer " + jwt.encode(claims, key, algorithm=alg)}

    def test_missing_bad_and_expired_tokens_are_401(self):
        cases = {"none": {}, "junk": {"Authorization": "Bearer junk"}, "other_key": self.forged("x" * 40), "unsigned": self.forged(None, "none"),
                 "expired": self.forged(kit.SECRET, exp=int(time.time()) - 120), "no_exp": self.forged(kit.SECRET, exp=None), "issuer": self.forged(kit.SECRET, iss="https://evil"),
                 "audience": self.forged(kit.SECRET, aud="other"), "no_tenant": self.forged(kit.SECRET, tenant_id=None), "bad_tenant": self.forged(kit.SECRET, tenant_id="../x")}
        for name, h in cases.items():
            r = self.get(h)
            self.assertEqual(r.status_code, 401, name + r.text)
            self.assertEqual(r.json()["error"]["category"], "authentication")

    def test_unknown_tenant_and_self_invented_roles_are_403(self):
        self.assertEqual(self.get(self.forged(kit.SECRET, tenant_id="T-NOPE")).status_code, 403)
        self.assertEqual(self.get(self.forged(kit.SECRET, roles=["administrator"])).status_code, 403)

    def test_roles_are_enforced_per_operation(self):
        self.assertEqual(self.a.call("PUT", "/config", {"domains": ["ONLINE"], "objectives": [kit.WD], "prediction_offset_days": 14}, self.a.rev).status_code, 200)  # v1.21 allows reviewers
        self.assertEqual(self.a.call("POST", "/record-batches", {"items": [{"entity": "learner", "record": {}}]}, self.a.rev).status_code, 403)
        self.assertEqual(self.a.call("POST", "/revocations", {"scope": "learners", "ids": ["L1"], "reason": "CONSENT_WITHDRAWN"}).status_code, 403)
        self.assertEqual(self.a.submit("DS-x", ).status_code, 404)
        self.assertEqual(self.a.call("POST", "/objectives/%s/training-requests" % kit.WD, {"dataset_ids": ["DS-x"], "partition": kit.PART1}, self.a.rev).status_code, 403)

    def test_asymmetric_tokens_from_an_identity_provider(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        path = Path(self.env.tmp) / "idp.pem"
        path.write_text(pem, encoding="utf-8")
        client = self.env.client(self.env.load(ML_AUTH_MODE="jwt", ML_AUTH_PUBLIC_KEY_FILE=str(path), ML_AUTH_DEV_SECRET=""))
        now = int(time.time())
        token = jwt.encode({"iss": "https://issuer.test", "aud": "qisha-ml", "sub": "u", "tenant_id": "T-A", "roles": ["institution_requester"], "iat": now, "exp": now + 60}, key, algorithm="RS256")
        self.assertEqual(client.get("/v121/tenants/T-A/config", headers={"Authorization": "Bearer " + token}).status_code, 200)
        self.assertEqual(client.get("/v121/tenants/T-A/config", headers=self.a.req).status_code, 401)  # the shared-secret token is not accepted here


class TenantBoundary(Shared):
    def test_a_path_naming_another_tenant_is_denied_and_audited_on_every_operation(self):
        schema = self.client.app.openapi()
        checked = 0
        for path, methods in schema["paths"].items():
            if "{tenant_id}" not in path:
                continue
            for method in methods:
                url = path.replace("{tenant_id}", "T-B").replace("{objective}", kit.WD).replace("{dataset_id}", self.dsb).replace("{version}", "M-x-v1").replace("{request_id}", "J-x")
                body = self.valid_body(path, method)
                r = self.client.request(method.upper(), url, headers=self.env.headers("T-A", "T-A-all", kit.ALL_ROLES), json=body,
                                        params={"dataset_id": self.dsb} if "retraining" in path else None)
                self.assertEqual(r.status_code, 403, "%s %s -> %d %s" % (method, path, r.status_code, r.text[:200]))
                checked += 1
        self.assertGreaterEqual(checked, 29)
        denied = self.env.sql("SELECT count(*) FROM qisha_ml.lifecycle_events WHERE tenant_id = 'T-A' AND payload::jsonb ->> 'type' = 'DENIED'")[0][0]
        self.assertGreaterEqual(denied, checked)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.lifecycle_events WHERE tenant_id = 'T-B' AND payload::jsonb ->> 'type' = 'DENIED'")[0][0], 0)

    def valid_body(self, path, method):
        q = {"learner_id": "L10000", "course_id": "C-T-B-1", "as_of": 1}
        part = kit.PART1
        for suffix, body in (("/config", {"domains": ["ONLINE"], "objectives": [kit.WD], "prediction_offset_days": 1}), ("/record-batches", {"items": [{"entity": "learner", "record": {}}]}),
                             ("/records", {"entity": "learner", "record": {}}), ("/outcomes", {"record": {}}), ("/measurements", q), ("/predictions", q), ("/datasets", {}),
                             ("/training-requests", {"dataset_ids": [self.dsb], "partition": part}), ("/evaluations", {"dataset_ids": [self.dsb], "partition": part}),
                             ("/review", {"decision": "APPROVE"}), ("/revocations", {"scope": "learners", "ids": ["L1"], "reason": "CONSENT_WITHDRAWN"}),
                             ("/retention/deletions", {"category": "ml.learner_data", "job_id": "J1", "schedule_version_ref": "S1"})):
            if path.endswith(suffix) and method in ("post", "put"):
                return body
        return None

    def test_another_tenants_resources_are_not_found_through_ones_own_path(self):
        self.assertEqual(self.a.call("GET", "/datasets/%s/readiness" % self.dsb).status_code, 404)
        self.assertEqual(self.a.submit(self.dsb).status_code, 404)

    def test_a_record_naming_another_tenant_is_denied_and_the_batch_is_rolled_back(self):
        before = self.env.sql("SELECT count(*) FROM qisha_ml.canonical_records")[0][0]
        base = {"source_id": "s", "source_version": "1", "provenance": {}, "rights_context": "SYNTHETIC_ONLY", "coverage_status": "OBSERVED"}
        items = [{"entity": "learner", "record": dict(base, tenant_id="T-A", learner_id="NEW-1")}, {"entity": "learner", "record": dict(base, tenant_id="T-B", learner_id="NEW-2")}]
        r = self.a.call("POST", "/record-batches", {"items": items})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.canonical_records")[0][0], before)

    def test_a_rejected_batch_can_be_sent_again_corrected_and_is_then_stored(self):
        # regression (review finding C1): a rolled-back batch must not leave its records in this unit's memory, or the corrected resend is "duplicate" and never saved
        base = {"source_id": "s", "source_version": "1", "provenance": {}, "rights_context": "SYNTHETIC_ONLY", "coverage_status": "OBSERVED"}
        good = {"entity": "learner", "record": dict(base, tenant_id="T-A", learner_id="RETRY-1")}
        bad = {"entity": "learner", "record": dict(base, tenant_id="T-B", learner_id="RETRY-2")}
        self.assertEqual(self.a.call("POST", "/record-batches", {"items": [good, bad]}).status_code, 403)
        count = lambda: self.env.sql("SELECT count(*) FROM qisha_ml.canonical_records WHERE payload LIKE %s", ("%RETRY-1%",))[0][0]
        self.assertEqual(count(), 0)
        for _ in range(3):  # whichever pooled unit answers, the record must be stored once
            r = self.a.call("POST", "/record-batches", {"items": [good]})
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(count(), 1)

    def test_tenant_principal_and_role_cannot_be_put_in_a_body(self):
        for extra in ({"tenant_id": "T-B"}, {"principal": "x"}, {"roles": ["platform_reviewer"]}):
            r = self.a.call("POST", "/objectives/%s/datasets" % kit.WD, dict({}, **extra))
            self.assertEqual(r.status_code, 422, r.text)


class Contract(Shared):
    def test_every_proposed_operation_exists_with_the_same_path_method_and_id(self):
        old = json.loads(CONTRACT.read_text(encoding="utf-8"))
        new = self.client.app.openapi()
        missing = []
        for path, methods in old["paths"].items():
            for method, spec in methods.items():
                got = new["paths"].get(path, {}).get(method)
                if not got or got["operationId"] != spec["operationId"]:
                    missing.append(spec["operationId"])
        self.assertEqual(missing, [])
        self.assertEqual(sum(len(v) for v in old["paths"].values()), 22)

    def test_additions_are_marked(self):
        old = {s["operationId"] for v in json.loads(CONTRACT.read_text(encoding="utf-8"))["paths"].values() for s in v.values()}
        for path, methods in self.client.app.openapi()["paths"].items():
            if "{tenant_id}" in path:
                for spec in methods.values():
                    self.assertEqual(spec["operationId"] not in old, bool(spec.get("x-added-in")) and spec["x-added-in"] in ("1.22.0", "1.23.0"), spec["operationId"])
                    self.assertTrue(spec.get("security"), spec["operationId"])

    def test_errors_have_one_shape_and_echo_no_submitted_values(self):
        r = self.a.call("POST", "/measurements", {"learner_id": "SECRET-LEARNER", "course_id": "c", "as_of": "SECRET-VALUE"})
        self.assertEqual(r.status_code, 422)
        self.assertNotIn("SECRET", r.text)
        err = r.json()["error"]
        self.assertEqual(set(err), {"code", "category", "message", "retryable", "correlation_id"})
        self.assertEqual(r.headers["x-correlation-id"], err["correlation_id"])
        self.assertEqual(self.client.get("/nope").json()["error"]["code"], "http_404")

    def test_oversized_bodies_are_refused(self):
        r = self.client.post("/v121/tenants/T-A/records", content=b"x" * (self.env.settings.max_body_bytes + 1), headers=self.a.req)
        self.assertEqual(r.status_code, 413)


class Operations(Shared):
    def test_health_ready_version_and_metrics(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "alive"})
        ready = self.client.get("/ready").json()
        self.assertTrue(ready["ready"], ready)
        self.assertEqual(self.client.get("/version").json()["service_version"], "1.23.0")
        text = self.client.get("/metrics").text
        self.assertIn("qisha_ml_http_requests_total", text)
        for private in ("T-A", "T-B", "L10000"):
            self.assertNotIn(private, text)

    def test_an_unreachable_database_is_503_retryable_not_500(self):
        settings = self.env.load(ML_DATABASE_URL="postgresql://nobody@127.0.0.1:1/none")
        client = self.env.client(settings)
        r = client.get("/v121/tenants/T-A/config", headers=self.a.req)
        self.assertEqual(r.status_code, 503, r.text)
        self.assertTrue(r.json()["error"]["retryable"])
        self.assertEqual(client.get("/ready").status_code, 503)

    def test_logs_contain_no_token_record_or_learner_value(self):
        stream = io.StringIO()
        svc_obs.setup(stream)
        try:
            self.a.call("POST", "/measurements", {"learner_id": "L10000", "course_id": "C-T-A-1", "as_of": 120})
        finally:
            svc_obs.setup()
        text = stream.getvalue()
        self.assertIn('"operation": "/v121/tenants/{tenant_id}/measurements"', text)
        for private in (self.a.req["Authorization"][7:], "L10000", "T-A"):
            self.assertNotIn(private, text)


class ConfigurationGuards(kit.Base):
    def base(self, **over):
        env = {"ML_DATABASE_URL": "postgresql://x/y", "ML_ARTIFACT_ROOT": "a", "ML_AUTH_ISSUER": "i", "ML_AUTH_AUDIENCE": "a"}
        env.update(over)
        return env

    def test_development_conveniences_cannot_be_enabled_in_production(self):
        secret = {"ML_AUTH_MODE": "dev", "ML_AUTH_DEV_SECRET": "s" * 40}
        for env in (self.base(**secret), self.base(ML_ENV="production", **secret), self.base(ML_SERVING_MODE="synthetic_demo", ML_AUTH_JWKS_FILE="j"),
                    self.base(ML_AUTH_ALGORITHMS="HS256", ML_AUTH_JWKS_FILE="j"), self.base(ML_AUTH_DEV_SECRET="s" * 40, ML_AUTH_JWKS_FILE="j"), self.base(ML_AUTH_JWKS_FILE="j")):
            with self.assertRaises(svc_config.ConfigError):
                svc_config.load(env)

    def test_an_unset_environment_means_production_and_real_serving(self):
        with self.assertRaisesRegex(svc_config.ConfigError, "ML_POLICY_FILE"):
            svc_config.load(self.base(ML_AUTH_JWKS_FILE="j"))


if __name__ == "__main__":
    unittest.main()
