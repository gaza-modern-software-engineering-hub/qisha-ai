"""Governed deletion of learner-level data and the contract with a retention module (mocked): who may delete, what is deleted, what survives, the receipt, replays, other units' caches."""
import json
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import psycopg

CATEGORY = "ml.learner_data"


class MockRetentionModule:
    """Stands in for the shared repository's retention module (m14): it builds a DeletionRequest and refuses a receipt that does not match the request, the registered owner or the schedule."""

    OWNER = "ml"

    def __init__(self, client, headers, base):
        self.client, self.headers, self.base = client, headers, base

    def request(self, job, schedule="SCHED-v1", category=CATEGORY):
        body = {"category": category, "job_id": job, "schedule_version_ref": schedule}
        r = self.client.post(self.base + "/retention/deletions", json=body, headers=self.headers)
        return body, r

    def accepted(self, body, receipt, tenant):
        checks = [receipt.get("tenant_id") == tenant, receipt.get("category") == body["category"], receipt.get("job_id") == body["job_id"],
                  receipt.get("schedule_version_ref") == body["schedule_version_ref"], receipt.get("module_id") == self.OWNER, bool(receipt.get("verification_ref"))]
        return all(checks)


class Retention(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client()
        cls.a = kit.Institution(cls.env, cls.client, "T-A")
        cls.b = kit.Institution(cls.env, cls.client, "T-B", sizes=(40, 40, 60))
        cls.worker = cls.env.worker()
        done = cls.a.train(cls.worker)
        cls.version = done["version"]
        cls.a.activate(cls.version)
        cls.m14 = MockRetentionModule(cls.client, cls.env.headers("T-A", "T-A-retention", ["platform_reviewer"]), "/v121/tenants/T-A")

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def count(self, table, tenant):
        return self.env.sql("SELECT count(*) FROM qisha_ml.%s WHERE tenant_id = %%s" % table, (tenant,), url=self.env.admin_url, tenant=tenant)[0][0]

    def test_1_only_a_platform_role_of_the_same_tenant_may_ask(self):
        body = {"category": CATEGORY, "job_id": "JOB-X", "schedule_version_ref": "SCHED-v1"}
        for headers in (self.a.req, self.a.rev):
            self.assertEqual(self.client.post("/v121/tenants/T-A/retention/deletions", json=body, headers=headers).status_code, 403)
        other = self.env.headers("T-B", "T-B-retention", ["platform_reviewer"])
        self.assertEqual(self.client.post("/v121/tenants/T-A/retention/deletions", json=body, headers=other).status_code, 403)
        bad = dict(body, category="everything")
        self.assertEqual(self.client.post("/v121/tenants/T-A/retention/deletions", json=bad, headers=self.m14.headers).status_code, 422)
        self.assertGreater(self.count("canonical_records", "T-A"), 0)

    def test_2_application_logins_cannot_delete_or_borrow_the_deleter(self):
        with psycopg.connect(self.env.api_url, autocommit=True) as conn:
            conn.execute("SELECT set_config('app.tenant_id', 'T-A', false)")
            conn.execute("SELECT set_config('qisha_ml.deleting', 'on', false)")  # a spoofed flag must change nothing
            for statement in ("DELETE FROM qisha_ml.canonical_records", "DELETE FROM qisha_ml.dataset_versions", "DELETE FROM qisha_ml.audit_log", "DELETE FROM qisha_ml.deletion_receipts"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):  # the function refuses a tenant other than the connection's own
                conn.execute("SELECT qisha_ml.delete_learner_data('T-B', 'JOB-SPOOF', 'SCHED-v1')")
        self.assertGreater(self.count("canonical_records", "T-B"), 0)

    def test_3_deletion_removes_learner_data_of_one_tenant_and_returns_a_matching_receipt(self):
        other = self.env.client()  # a second application unit that has already read this tenant's data
        before = other.post("/v121/tenants/T-A/objectives/WITHDRAWAL_RISK/datasets", json={}, headers=self.a.req)
        self.assertEqual(before.status_code, 200, before.text)
        records_b = self.count("canonical_records", "T-B")
        counts = {t: self.count(t, "T-A") for t in ("canonical_records", "dataset_versions")}
        self.assertTrue(all(counts.values()), counts)
        body, r = self.m14.request("JOB-1")
        self.assertEqual(r.status_code, 200, r.text)
        receipt = r.json()
        self.assertTrue(self.m14.accepted(body, receipt, "T-A"), receipt)
        self.assertTrue(receipt["verification_ref"].startswith("ml-del-"))
        self.assertEqual(receipt["deleted"]["canonical_records"], counts["canonical_records"])
        self.assertEqual(receipt["remaining"], 0)
        self.assertFalse(receipt["replayed"])
        for table in ("canonical_records", "quarantine", "prediction_log", "dataset_versions"):
            self.assertEqual(self.count(table, "T-A"), 0, table)
        self.assertEqual(self.count("canonical_records", "T-B"), records_b)  # another tenant is untouched
        self.assertEqual(other.post("/v121/tenants/T-A/objectives/WITHDRAWAL_RISK/datasets", json={}, headers=self.a.req).status_code, 409)  # the other unit forgot the deleted records
        type(self).receipt = receipt

    def test_4_a_model_trained_on_the_deleted_data_is_revoked_and_serves_nothing(self):
        state = self.a.ok("GET", "/models/" + self.version, headers=self.a.rev)
        self.assertEqual(state["state"], "REVOKED", state)
        availability = self.a.ok("GET", "/objectives/WITHDRAWAL_RISK/model-availability")
        self.assertNotEqual(availability.get("state"), "MODEL_ELIGIBLE", availability)
        events = [e for e in self.a.ok("GET", "/lifecycle-events") if e.get("type") == "LEARNER_DATA_DELETED"]
        self.assertEqual(len(events), 1)

    def test_5_a_replay_returns_the_same_receipt_and_repeats_nothing(self):
        audit = self.env.sql("SELECT count(*) FROM qisha_ml.audit_log WHERE tenant_id = 'T-A' AND operation = 'deleteLearnerData' AND outcome = 'DELETED'")[0][0]
        body, r = self.m14.request("JOB-1")
        again = r.json()
        self.assertTrue(again["replayed"])
        self.assertEqual({k: v for k, v in again.items() if k not in ("replayed", "models_revoked")}, {k: v for k, v in self.receipt.items() if k not in ("replayed", "models_revoked")})
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.audit_log WHERE tenant_id = 'T-A' AND operation = 'deleteLearnerData' AND outcome = 'DELETED'")[0][0], audit)
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.deletion_receipts WHERE tenant_id = 'T-A'")[0][0], 1)
        self.assertEqual(len([e for e in self.a.ok("GET", "/lifecycle-events") if e.get("type") == "LEARNER_DATA_DELETED"]), 1)  # a replay appends no second event

    def test_6_evidence_and_metadata_survive_but_hold_no_learner_rows(self):
        self.assertGreater(self.count("audit_log", "T-A"), 0)
        self.assertGreater(self.count("lifecycle_events", "T-A"), 0)
        self.assertEqual(self.count("model_versions", "T-A"), 1)  # the version record stays as evidence, revoked
        with self.assertRaises(psycopg.errors.IntegrityConstraintViolation):  # even the owner cannot rewrite a receipt
            self.env.sql("UPDATE qisha_ml.deletion_receipts SET receipt = '{}'")


class ContractWithTheSharedRepository(kit.Base):
    """What the mocked retention module may rely on: the receipt must name the request's tenant, category, job and schedule, and the registered owner."""

    def test_a_receipt_for_another_job_or_schedule_is_not_accepted(self):
        m14 = MockRetentionModule(None, {}, "")
        body = {"category": CATEGORY, "job_id": "J1", "schedule_version_ref": "S1"}
        good = {"tenant_id": "T", "category": CATEGORY, "job_id": "J1", "schedule_version_ref": "S1", "module_id": "ml", "verification_ref": "ml-del-x"}
        self.assertTrue(m14.accepted(body, good, "T"))
        for change in ({"job_id": "J2"}, {"schedule_version_ref": "S2"}, {"tenant_id": "T2"}, {"module_id": "other"}, {"verification_ref": ""}):
            self.assertFalse(m14.accepted(body, dict(good, **change), "T"), change)


if __name__ == "__main__":
    unittest.main()
