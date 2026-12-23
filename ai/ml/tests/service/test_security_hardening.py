"""Authorization-failure auditing and /metrics protection (v1.22 blocker 15). Fictional tenants, real PostgreSQL."""
import dataclasses
import json
import os
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import svc_api


class Hardening(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client()
        cls.a = kit.Institution(cls.env, cls.client, "T-A", sizes=(12, 12, 12))

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def audit(self, operation):
        return self.env.sql("SELECT principal, outcome, correlation_id, detail FROM qisha_ml.audit_log WHERE tenant_id = 'T-A' AND operation = %s ORDER BY seq", (operation,))

    def test_a_missing_permission_is_audited_with_the_operation_the_principal_and_the_correlation_id(self):
        before = len(self.env.sql("SELECT 1 FROM qisha_ml.audit_log WHERE outcome LIKE 'Denied%%'"))
        r = self.a.call("POST", "/record-batches", {"items": [{"entity": "learner", "record": {"secret_marker": "LEARNER-VALUE-123"}}]}, self.a.rev)  # a reviewer may not write records
        self.assertEqual(r.status_code, 403)
        rows = self.env.sql("SELECT principal, operation, outcome, correlation_id, detail FROM qisha_ml.audit_log WHERE outcome LIKE 'Denied%%' ORDER BY seq")
        self.assertEqual(len(rows), before + 1)
        principal, operation, outcome, cid, detail = rows[-1]
        self.assertEqual(principal, "T-A-rev")
        self.assertTrue(operation and operation != "unknown_operation", operation)
        self.assertTrue(cid)
        self.assertNotIn("LEARNER-VALUE-123", json.dumps(rows[-1]))

    def test_a_successful_read_is_not_noise_in_the_audit_log(self):
        before = len(self.env.sql("SELECT 1 FROM qisha_ml.audit_log WHERE outcome LIKE 'Denied%%'"))
        self.assertEqual(self.a.call("GET", "/objectives/%s/model-availability" % kit.WD).status_code, 200)
        self.assertEqual(len(self.env.sql("SELECT 1 FROM qisha_ml.audit_log WHERE outcome LIKE 'Denied%%'")), before)

    def test_metrics_access_control(self):
        base = self.env.settings
        dev = self.env.client(dataclasses.replace(base, environment="test", metrics_token=""))
        self.assertEqual(dev.get("/metrics").status_code, 200)
        prod_open = self.env.client(dataclasses.replace(base, environment="production", metrics_token=""))
        self.assertEqual(prod_open.get("/metrics").status_code, 403)  # refused without a configured token
        guarded = self.env.client(dataclasses.replace(base, environment="production", metrics_token="m" * 40))
        self.assertEqual(guarded.get("/metrics").status_code, 401)
        self.assertEqual(guarded.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(guarded.get("/metrics", headers={"Authorization": "Bearer " + "m" * 40}).status_code, 200)
        body = guarded.get("/metrics", headers={"Authorization": "Bearer " + "m" * 40}).text
        self.assertNotIn("m" * 40, body)
        self.assertNotIn("Bearer", body)

    def test_metrics_labels_never_contain_tenant_or_learner_identifiers(self):
        text = self.client.get("/metrics").text
        for forbidden in ("T-A", "T-A-req", self.a.ids[1][0]):
            self.assertNotIn(forbidden, text)


class ConnectTimeout(unittest.TestCase):
    def test_default_override_and_bounds(self):
        import svc_db
        for value, want in ((None, 5), ("30", 30), ("0", 1), ("999", 120), ("abc", 5)):
            with mock.patch.dict(os.environ, {} if value is None else {"ML_DB_CONNECT_TIMEOUT_SECONDS": value}):
                if value is None:
                    os.environ.pop("ML_DB_CONNECT_TIMEOUT_SECONDS", None)
                self.assertEqual(svc_db.connect_timeout(), want)


if __name__ == "__main__":
    unittest.main()
