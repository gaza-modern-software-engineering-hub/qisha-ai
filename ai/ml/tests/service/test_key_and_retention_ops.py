"""Operator actions: key provisioning, rotation, upgrade of old references, and scheduled removal of revoked model artifacts. Synthetic data, test-only keys."""
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import q21_refs as refs
    import svc_keys
    import svc_retention
    import q21_base as bs

WD = "WITHDRAWAL_RISK"


def delete(env, client, tenant, job):
    headers = env.headers(tenant, tenant + "-retention", ["platform_reviewer"])
    body = {"category": "ml.learner_data", "job_id": job, "schedule_version_ref": "SCHED-v1"}
    return client.post("/v121/tenants/%s/retention/deletions" % tenant, json=body, headers=headers)


class Provisioning(unittest.TestCase):
    def test_a_key_file_is_created_extended_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, two = os.path.join(tmp, "a.json"), os.path.join(tmp, "b.json")
            refs.provision(one, "k1")
            with self.assertRaises(bs.Refused):
                refs.provision(one, "k2")  # an existing file is never replaced
            with self.assertRaises(bs.Refused):
                refs.provision(two, "k1", previous=one)  # an existing key id is never re-generated
            refs.provision(two, "k2", previous=one)
            a, b = refs.load(one), refs.load(two)
            self.assertEqual((sorted(b.ids()), b.active), (["k1", "k2"], "k2"))
            self.assertEqual(a.verifier("k1"), b.verifier("k1"))


class Operations(kit.Base):
    def institution(self, env, client, name):
        a = kit.Institution(env, client, name)
        a.version = a.train(env.worker())["version"]
        a.activate(a.version)
        return a

    def test_old_references_are_upgraded_to_the_active_key_and_still_match(self):
        env = kit.Env()
        self.addCleanup(env.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        client = env.client()
        a = self.institution(env, client, "T-U")
        gone = a.ids[1][:2]
        a.ok("POST", "/revocations", {"scope": "learners", "ids": gone, "reason": "CONSENT_WITHDRAWN"}, a.rev)
        path = os.path.join(tmp.name, "keys.json")
        refs.provision(path, "k1")
        with mock.patch.dict(os.environ, {"ML_LEARNER_REF_KEY_FILE": path}):
            with self.assertRaises(bs.Refused):
                svc_keys.upgrade_refs(env.admin_url, env.settings)  # not enrolled yet
            import svc_admin
            svc_admin.enrol_learner_ref_keys(env.admin_url, env.settings)
            before = svc_keys.status(env.admin_url, env.settings)
            self.assertGreater(before["references"]["unkeyed"], 0)
            done = svc_keys.upgrade_refs(env.admin_url, env.settings)
            after = svc_keys.status(env.admin_url, env.settings)
            self.assertEqual((after["references"].get("unkeyed", 0), after["references"]["k1"]), (0, before["references"]["unkeyed"]))
            self.assertEqual(done["upgraded"], before["references"]["unkeyed"])
            self.assertNotIn(open(path, encoding="utf-8").read().split('"k1": "')[1][:64], json.dumps(after))
            keyed = env.client()
            r = keyed.post(a.base + "/objectives/%s/datasets" % WD, json={}, headers=a.req)
            self.assertEqual(r.status_code, 200, r.text)
        rows = env.sql("SELECT payload FROM qisha_ml.dataset_versions WHERE tenant_id = 'T-U' ORDER BY created_at DESC LIMIT 1")
        self.assertFalse([i for i in gone if '"%s"' % i in rows[0][0]])
        self.assertEqual(env.sql("SELECT count(*) FROM qisha_ml.audit_log WHERE operation = 'upgradeLearnerRefs'")[0][0], 1)

    def test_revoked_artifacts_are_quarantined_then_deleted_only_when_the_policy_allows(self):
        env = kit.Env()
        self.addCleanup(env.close)
        client = env.client()
        a = self.institution(env, client, "T-R")
        b = self.institution(env, client, "T-S")
        root = env.vars["ML_ARTIFACT_ROOT"]
        files = lambda t, sub="": sorted(f for f in (os.listdir(os.path.join(root, t, sub)) if os.path.isdir(os.path.join(root, t, sub)) else []) if f.endswith(".json"))
        mine, theirs = files("T-R"), files("T-S")
        self.assertEqual(delete(env, client, "T-R", "J-R").status_code, 200)
        policy = svc_retention.check_policy({"schema": "qisha-ml-retention/1", "status": "TEST_ONLY", "revoked_artifacts": {"delete_after_seconds": 100}}, "test")
        conn = svc_keys.admin_connection(env.admin_url)
        self.addCleanup(conn.close)
        now = time.time()
        dry = svc_retention.run(conn, root, policy, execute=False, now=now)
        self.assertEqual(files("T-R"), mine)
        self.assertEqual(len(dry["tenants"]["T-R"]["to_quarantine"]), len(mine))
        svc_retention.run(conn, root, policy, execute=True, now=now)
        self.assertEqual((files("T-R"), files("T-R", ".retention")), ([], mine))
        self.assertEqual(files("T-S"), theirs)  # a tenant without a deletion is untouched
        svc_retention.run(conn, root, policy, execute=True, now=now + 99)
        self.assertEqual(files("T-R", ".retention"), mine)
        svc_retention.run(conn, root, policy, execute=True, now=now + 101)
        self.assertEqual(files("T-R", ".retention"), [])
        for decision in ("APPROVE", "ACTIVATE", "ROLLBACK"):
            self.assertNotEqual(a.review(a.version, decision).status_code, 200)
        self.assertEqual(a.ok("GET", "/models/" + a.version, headers=a.rev)["state"], "REVOKED")

    def test_a_policy_must_be_approved_outside_test_environments(self):
        doc = {"schema": "qisha-ml-retention/1", "status": "TEST_ONLY", "revoked_artifacts": {"delete_after_seconds": 1}}
        for bad, environment in ((doc, "production"), (dict(doc, status="APPROVED"), "production"), (dict(doc, status="DRAFT"), "test"),
                                 (dict(doc, revoked_artifacts={"delete_after_seconds": -1}), "test")):
            with self.assertRaises(bs.Refused):
                svc_retention.check_policy(bad, environment)
        self.assertTrue(svc_retention.check_policy(dict(doc, status="APPROVED", approval_ref="REF-1"), "production"))


class AfterDeletion(kit.Base):
    def test_queued_work_and_retraining_cannot_use_deleted_data(self):
        env = kit.Env()
        self.addCleanup(env.close)
        client = env.client()
        a = kit.Institution(env, client, "T-Q")
        ds = a.dataset()
        queued = a.submit(ds)
        self.assertEqual(queued.status_code, 202, queued.text)
        self.assertEqual(delete(env, client, "T-Q", "J-Q").status_code, 200)
        env.worker().run_once()
        job = a.ok("GET", "/training-requests/" + queued.json()["job_id"])
        self.assertEqual(job["state"], "FAILED", job)
        self.assertEqual(env.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE tenant_id = 'T-Q'")[0][0], 0)
        again = a.submit(ds)
        env.worker().run_once()
        self.assertEqual(env.sql("SELECT count(*) FROM qisha_ml.model_versions WHERE tenant_id = 'T-Q'")[0][0], 0, again.text)

    def test_a_candidate_that_was_never_activated_is_revoked_too(self):
        env = kit.Env()
        self.addCleanup(env.close)
        client = env.client()
        a = kit.Institution(env, client, "T-C")
        version = a.train(env.worker())["version"]
        self.assertEqual(delete(env, client, "T-C", "J-C").status_code, 200)
        self.assertEqual(a.ok("GET", "/models/" + version, headers=a.rev)["state"], "REVOKED")
        for decision in ("APPROVE", "ACTIVATE"):
            self.assertNotEqual(a.review(version, decision).status_code, 200)


if __name__ == "__main__":
    unittest.main()
