"""Governed deletion under concurrency and interruption, and a scan of everything stored afterwards. Synthetic data only."""
import io
import json
import logging
import os
import threading
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import psycopg
    import svc_platform

WD = "WITHDRAWAL_RISK"


def delete(env, client, tenant, job):
    headers = env.headers(tenant, tenant + "-retention", ["platform_reviewer"])
    body = {"category": "ml.learner_data", "job_id": job, "schedule_version_ref": "SCHED-v1"}
    return client.post("/v121/tenants/%s/retention/deletions" % tenant, json=body, headers=headers)


class DeletionUnderLoad(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client, cls.other = cls.env.client(), cls.env.client()
        cls.worker = cls.env.worker()

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def institution(self, name):
        inst = kit.Institution(self.env, self.client, name)
        done = inst.train(self.worker)
        inst.version = done["version"]
        inst.activate(inst.version)
        return inst

    def count(self, table, tenant):
        return self.env.sql("SELECT count(*) FROM qisha_ml.%s WHERE tenant_id = %%s" % table, (tenant,))[0][0]

    def test_a_prediction_overtaken_by_a_deletion_leaves_no_identifier_behind(self):
        a = self.institution("T-P")
        original = svc_platform.ServicePlatform._log_prediction
        outcome = []

        def deletion_first(unit, *args):
            worker = threading.Thread(target=lambda: outcome.append(delete(self.env, self.other, "T-P", "J-P").status_code))
            worker.start()
            worker.join(60)
            return original(unit, *args)

        with mock.patch.object(svc_platform.ServicePlatform, "_log_prediction", deletion_first):
            r = a.call("POST", "/objectives/%s/predictions" % WD, {"learner_id": a.ids[3][0], "course_id": "C-T-P-3", "as_of": 320.0})
        self.assertEqual(outcome, [200])
        self.assertEqual(self.count("prediction_log", "T-P"), 0)
        self.assertEqual(r.status_code, 503, r.text)  # the caller is told to ask again; the answer was computed from data that no longer exists

    def test_no_learner_identifier_remains_anywhere_after_revocation_and_deletion(self):
        a = self.institution("T-S")
        ids = [i for v in a.ids.values() for i in v]
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logging.getLogger("qisha.ml").addHandler(handler)
        self.addCleanup(logging.getLogger("qisha.ml").removeHandler, handler)
        a.predict()
        a.ok("GET", "/objectives/%s/monitoring" % WD)
        a.ok("POST", "/revocations", {"scope": "learners", "ids": a.ids[1][:2], "reason": "CONSENT_WITHDRAWN"}, a.rev)
        self.assertEqual(delete(self.env, self.client, "T-S", "J-S").status_code, 200)
        found = []
        tables = [r[0] for r in self.env.sql("SELECT table_name FROM information_schema.tables WHERE table_schema = 'qisha_ml' AND table_type = 'BASE TABLE'")]
        for table in tables:
            where = " WHERE t.tenant_id = 'T-S'" if self.env.sql("SELECT 1 FROM information_schema.columns WHERE table_schema='qisha_ml' AND table_name=%s AND column_name='tenant_id'", (table,)) else ""
            for (row,) in self.env.sql("SELECT t::text FROM qisha_ml.%s t%s" % (table, where)):
                if any(i in row for i in ids):
                    found.append(table)
        for base, _, files in os.walk(os.path.join(self.env.vars["ML_ARTIFACT_ROOT"], "T-S")):
            for name in files:
                with open(os.path.join(base, name), encoding="utf-8", errors="replace") as f:
                    text = f.read()
                if any(i in text for i in ids):
                    found.append("artifact:" + name)
        self.assertEqual(sorted(set(found)), [])
        self.assertFalse([i for i in ids if i in stream.getvalue()])
        for decision in ("APPROVE", "ACTIVATE", "ROLLBACK"):  # a model trained on deleted data cannot come back
            self.assertNotEqual(a.review(a.version, decision).status_code, 200, decision)
        self.assertEqual(a.ok("GET", "/models/" + a.version, headers=a.rev)["state"], "REVOKED")

    def test_an_interrupted_deletion_changes_nothing_and_can_be_repeated(self):
        a = self.institution("T-I")
        before = self.count("canonical_records", "T-I")
        with mock.patch.object(svc_platform.ServicePlatform, "_propagate_revocation", side_effect=RuntimeError("simulated")):
            try:
                status = delete(self.env, self.client, "T-I", "J-I").status_code
            except RuntimeError:
                status = 500
        self.assertEqual(status, 500)
        self.assertEqual(self.count("canonical_records", "T-I"), before)
        self.assertEqual(self.count("deletion_receipts", "T-I"), 0)
        self.assertEqual(a.ok("GET", "/models/" + a.version, headers=a.rev)["state"], "ACTIVE")
        r = delete(self.env, self.client, "T-I", "J-I")
        self.assertEqual((r.status_code, r.json()["replayed"]), (200, False), r.text)

    def test_a_busy_tenant_answers_503_and_the_retry_succeeds(self):
        kit.Institution(self.env, self.client, "T-B")
        with psycopg.connect(self.env.admin_url, autocommit=True) as holder:  # what a running training job holds
            holder.execute("SELECT pg_advisory_lock(hashtextextended('tenant:T-B', 0))")
            r = delete(self.env, self.client, "T-B", "J-B")
            self.assertEqual(r.status_code, 503, r.text)
            self.assertEqual(self.count("deletion_receipts", "T-B"), 0)
        self.assertEqual(delete(self.env, self.client, "T-B", "J-B").status_code, 200)

    def test_a_prediction_being_logged_holds_the_deletion_back(self):
        kit.Institution(self.env, self.client, "T-L")
        with psycopg.connect(self.env.admin_url, autocommit=True) as holder:  # what a prediction holds while it writes its log row
            holder.execute("SELECT pg_advisory_lock_shared(hashtextextended('erase:T-L', 0))")
            self.assertEqual(delete(self.env, self.client, "T-L", "J-L").status_code, 503)
        self.assertEqual(delete(self.env, self.client, "T-L", "J-L").status_code, 200)

    def test_the_same_request_sent_twice_at_once_deletes_once(self):
        kit.Institution(self.env, self.client, "T-D")
        replies = []
        threads = [threading.Thread(target=lambda c=c: replies.append(delete(self.env, c, "T-D", "J-D"))) for c in (self.client, self.other)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual([r.status_code for r in replies], [200, 200], [r.text for r in replies])
        self.assertEqual(sorted(r.json()["replayed"] for r in replies), [False, True])
        self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml.audit_log WHERE tenant_id = 'T-D' AND outcome = 'DELETED'")[0][0], 1)


if __name__ == "__main__":
    unittest.main()
