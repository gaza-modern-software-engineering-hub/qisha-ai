"""Restoring a backup older than a deletion must not bring the deleted data back into use. Synthetic data, temporary databases and backups."""
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import psycopg
    import q21_base as bs
    import svc_ledger
    import svc_platform
    import svc_restore

WD = "WITHDRAWAL_RISK"


def delete(env, client, tenant, job):
    headers = env.headers(tenant, tenant + "-retention", ["platform_reviewer"])
    body = {"category": "ml.learner_data", "job_id": job, "schedule_version_ref": "SCHED-v1"}
    return client.post("/v121/tenants/%s/retention/deletions" % tenant, json=body, headers=headers)


class Restore(kit.Base):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = os.path.join(tmp.name, "ledger.jsonl")
        self.dump = os.path.join(tmp.name, "backup.dump")
        patch = mock.patch.dict(os.environ, {"ML_DELETION_LEDGER_FILE": self.ledger})
        patch.start()
        self.addCleanup(patch.stop)
        svc_ledger.Ledger(self.ledger).init()
        self.env = kit.Env()
        self.addCleanup(self.env.close)
        self.client = self.env.client()
        self.a = kit.Institution(self.env, self.client, "T-A")
        self.a.version = self.a.train(self.env.worker())["version"]
        self.a.activate(self.a.version)
        self.b = kit.Institution(self.env, self.client, "T-B", sizes=(40, 40, 60))

    def tool(self, name, *args):
        subprocess.run([os.path.join(os.environ["QISHA_PG_BIN"], name)] + list(args), check=True, capture_output=True)

    def backup(self):
        self.tool("pg_dump", "-Fc", "-f", self.dump, "-d", self.env.admin_url)

    def restore(self):
        for app in self.env._apps:
            app.__exit__(None, None, None) if hasattr(app, "__exit__") else app.close()
        self.env._apps = []
        server = self.env.admin_url.rsplit("/", 1)[0] + "/postgres"
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute("DROP DATABASE %s WITH (FORCE)" % self.env.name)
            conn.execute("CREATE DATABASE %s" % self.env.name)
        self.tool("pg_restore", "--exit-on-error", "-d", self.env.admin_url, self.dump)
        self.client = self.a.client = self.b.client = self.env.client()

    def count(self, table, tenant):
        return self.env.sql("SELECT count(*) FROM qisha_ml.%s WHERE tenant_id = %%s" % table, (tenant,))[0][0]

    def datasets(self, inst):
        return inst.call("POST", "/objectives/%s/datasets" % WD, {})

    def test_an_older_backup_is_blocked_until_deletions_and_revocations_are_applied_again(self):
        self.backup()
        gone = self.a.ids[1][:2]
        self.a.ok("POST", "/revocations", {"scope": "learners", "ids": gone, "reason": "CONSENT_WITHDRAWN"}, self.a.rev)
        self.assertEqual(delete(self.env, self.client, "T-A", "J1").status_code, 200)
        with open(self.ledger, encoding="utf-8") as f:
            text = f.read()
        self.assertFalse([i for ids in self.a.ids.values() for i in ids if '"%s"' % i in text])  # the ledger names no learner
        self.restore()
        self.assertGreater(self.count("canonical_records", "T-A"), 0)  # the backup really brought the data back
        r = self.datasets(self.a)
        self.assertEqual(r.status_code, 503, r.text)
        self.assertIn("restore_reconciliation_required", r.text)
        self.assertEqual(self.client.get("/ready").status_code, 503)
        self.assertEqual(self.datasets(self.b).status_code, 200)  # another tenant is not held back
        done = svc_restore.reconcile(self.env.settings)
        self.assertEqual(done["applied"], {"deletion": 1, "revocation": 1})
        self.assertEqual(self.count("canonical_records", "T-A"), 0)
        self.assertEqual(self.a.ok("GET", "/models/" + self.a.version, headers=self.a.rev)["state"], "REVOKED")
        self.assertNotEqual(self.a.review(self.a.version, "ACTIVATE").status_code, 200)
        self.assertEqual(self.client.get("/ready").status_code, 200)
        self.assertEqual(svc_restore.reconcile(self.env.settings)["applied"], {"deletion": 0, "revocation": 0})
        r = delete(self.env, self.client, "T-A", "J1")  # a duplicate of the original request
        self.assertEqual((r.status_code, r.json()["replayed"]), (200, True), r.text)

    def test_a_backup_taken_after_the_deletion_needs_nothing_and_keeps_newer_records(self):
        self.assertEqual(delete(self.env, self.client, "T-A", "J2").status_code, 200)
        self.a.ok("POST", "/records", {"entity": "learner", "record": {"learner_id": "NEW1", "tenant_id": "T-A", "source_id": "register", "event_time": 1.0, "availability_time": 1.0}})
        records = self.count("canonical_records", "T-A")
        self.backup()
        self.restore()
        self.assertEqual(svc_restore.reconcile(self.env.settings)["applied"], {"deletion": 0, "revocation": 0})
        self.assertEqual(self.count("canonical_records", "T-A"), records)

    def test_an_interrupted_reconciliation_stays_blocked_and_can_be_repeated(self):
        self.backup()
        self.assertEqual(delete(self.env, self.client, "T-A", "J3").status_code, 200)
        self.restore()
        with mock.patch.object(svc_platform.ServicePlatform, "_propagate_revocation", side_effect=RuntimeError("simulated")):
            with self.assertRaises(RuntimeError):
                svc_restore.reconcile(self.env.settings)
        self.assertGreater(self.count("canonical_records", "T-A"), 0)
        self.assertEqual(self.datasets(self.a).status_code, 503)
        self.assertEqual(svc_restore.reconcile(self.env.settings)["applied"]["deletion"], 1)
        self.assertEqual(self.count("canonical_records", "T-A"), 0)

    def test_a_deletion_that_failed_to_commit_can_be_retried_through_the_api(self):
        original = svc_platform.ServicePlatform._record

        def recorded_then_lost(unit, entry):
            original(unit, entry)
            raise RuntimeError("simulated_failure_before_commit")

        with mock.patch.object(svc_platform.ServicePlatform, "_record", recorded_then_lost):
            try:
                delete(self.env, self.client, "T-A", "J5")
            except RuntimeError:
                pass
        self.assertGreater(self.count("canonical_records", "T-A"), 0)
        self.assertEqual(self.datasets(self.a).status_code, 503)  # a deletion was asked for and is not done
        r = delete(self.env, self.client, "T-A", "J5")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.count("canonical_records", "T-A"), 0)
        self.assertNotEqual(self.datasets(self.a).status_code, 503)

    def test_a_missing_or_altered_ledger_stops_serving(self):
        self.assertEqual(delete(self.env, self.client, "T-A", "J4").status_code, 200)
        with open(self.ledger, encoding="utf-8") as f:
            original = f.read()
        for content in (original.replace("J4", "J9"), None):
            if content is None:
                os.remove(self.ledger)
            else:
                with open(self.ledger, "w", encoding="utf-8", newline="") as f:
                    f.write(content)
            r = self.datasets(self.b)
            self.assertEqual(r.status_code, 503, r.text)
            self.assertIn("deletion_ledger_unavailable", r.text)
            self.assertEqual(self.client.get("/ready").status_code, 503)


class Expiry(unittest.TestCase):
    def test_entries_older_than_the_backup_lifetime_are_pruned_and_the_chain_stays_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = svc_ledger.Ledger(os.path.join(tmp, "l.jsonl"))
            ledger.init()
            ledger.append({"tenant": "T", "kind": "revocation", "scope": "sources", "ids": ["s1"]}, now=1000)
            ledger.append({"tenant": "T", "kind": "revocation", "scope": "sources", "ids": ["s2"]}, now=2000)
            self.assertEqual(ledger.prune(keep_seconds=500, now=2100), 1)
            self.assertEqual([e["ids"] for e in ledger.entries()], [["s2"]])
            with self.assertRaises(bs.Refused):
                svc_ledger.Ledger(os.path.join(tmp, "l.jsonl")).init()  # never silently replaced


if __name__ == "__main__":
    unittest.main()
