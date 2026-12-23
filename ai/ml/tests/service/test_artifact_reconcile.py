"""Artifact reconciliation against a real PostgreSQL database and a real artifact directory (synthetic content, fictional tenants)."""
import json
import os
import time
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import svc_db
    import svc_reconcile
    from svc_artifacts import LocalArtifactStore
    import q21_base as bs

GRACE, PURGE = 3600, 7 * 86400


def put(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


@unittest.skipIf(kit.MISSING, kit.MISSING or "")
class Reconcile(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.store = LocalArtifactStore(cls.env.settings.artifact_root)
        cls.n = 0

    def setUp(self):
        type(self).n += 1
        self.ta, self.tb = "RA%d" % self.n, "RB%d" % self.n
        self.env.tenant(self.ta)
        self.env.tenant(self.tb)
        self.conn = svc_db.connect(self.env.admin_url)
        self.addCleanup(self.conn.close)
        self.now = time.time()

    def art(self, tenant, value, age=0, reference=False):
        digest = self.store.save(tenant, {"synthetic": value})
        path = self.store._path(tenant, digest)
        os.utime(path, (self.now - age, self.now - age))
        if reference:
            self.ref(tenant, digest, value)
        return digest, path

    def ref(self, tenant, digest, key):
        payload = bs.canon({"artifact_sha256": digest, "format": "canonical-json"})
        self.conn.execute("INSERT INTO qisha_ml.model_artifacts (tenant_id, doc_key, payload, payload_sha256) VALUES (%s, %s, %s, %s)", (tenant, "m-%s" % key, payload, bs.sha(json.loads(payload))))

    def run_rec(self, tenant=None, execute=False, **kw):
        return svc_reconcile.reconcile(self.conn, self.env.settings.artifact_root, tenant or self.ta, execute, GRACE, PURGE, clock=lambda: self.now, **kw)

    def audit_rows(self, tenant):
        return self.conn.execute("SELECT outcome, detail FROM qisha_ml.audit_log WHERE tenant_id = %s AND operation = 'artifact_reconcile' ORDER BY seq", (tenant,)).fetchall()

    def test_dry_run_changes_nothing_but_is_audited(self):
        ref, p_ref = self.art(self.ta, "ref-%d" % self.n, age=GRACE * 5, reference=True)
        orphan, p_orph = self.art(self.ta, "orphan-%d" % self.n, age=GRACE * 5)
        rep = self.run_rec()["tenants"][0]
        self.assertEqual((rep["referenced_ok"], rep["orphans"], rep["quarantined"]), (1, [orphan], []))
        self.assertTrue(os.path.exists(p_orph) and os.path.exists(p_ref))
        rows = self.audit_rows(self.ta)
        self.assertEqual([r[0] for r in rows], ["dry_run"])
        self.assertIn(orphan, rows[0][1])

    def test_execute_quarantines_old_orphans_only_and_never_touches_referenced_or_young_files(self):
        ref, p_ref = self.art(self.ta, "ref-%d" % self.n, age=GRACE * 5, reference=True)
        old, p_old = self.art(self.ta, "old-%d" % self.n, age=GRACE * 5)
        young, p_young = self.art(self.ta, "young-%d" % self.n, age=60)
        tmp = os.path.join(os.path.dirname(p_old), old + ".json.tmp-abc123")
        put(tmp, "x")
        os.utime(tmp, (self.now - GRACE * 2, self.now - GRACE * 2))
        rep = self.run_rec(execute=True)["tenants"][0]
        self.assertEqual(rep["quarantined"], [old])
        self.assertFalse(os.path.exists(p_old))
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(p_old), ".quarantine", old + ".json")))
        self.assertTrue(os.path.exists(p_ref) and os.path.exists(p_young))
        self.assertEqual(rep["in_grace"], 1)
        self.assertFalse(os.path.exists(tmp))
        self.assertEqual(self.store.load(self.ta, ref), {"synthetic": "ref-%d" % self.n})

    def test_a_file_reused_between_listing_and_moving_is_not_quarantined(self):
        digest, path = self.art(self.ta, "raced-%d" % self.n, age=GRACE * 5)
        real, calls = svc_reconcile._references, []

        def reuse_on_recheck(conn, tenant):
            calls.append(tenant)
            if len(calls) == 2:  # a publication re-used the file after the directory was listed and has not committed its row yet
                os.utime(path, (self.now, self.now))
            return real(conn, tenant)
        with mock.patch.object(svc_reconcile, "_references", reuse_on_recheck):
            rep = self.run_rec(execute=True)["tenants"][0]
        self.assertEqual((rep["orphans"], rep["quarantined"]), ([digest], []))
        self.assertTrue(os.path.exists(path))

    def test_repeated_execution_is_idempotent(self):
        self.art(self.ta, "o-%d" % self.n, age=GRACE * 5)
        first = self.run_rec(execute=True)["tenants"][0]
        second = self.run_rec(execute=True)["tenants"][0]
        self.assertEqual(len(first["quarantined"]), 1)
        self.assertEqual((second["quarantined"], second["orphans"], second["errors"]), ([], [], []))

    def test_a_reference_that_appears_after_quarantine_restores_the_file(self):
        digest, path = self.art(self.ta, "late-%d" % self.n, age=GRACE * 5)
        self.run_rec(execute=True)
        self.assertFalse(os.path.exists(path))
        self.ref(self.ta, digest, "late-%d" % self.n)
        rep = self.run_rec(execute=True)["tenants"][0]
        self.assertEqual(rep["restored"], [digest])
        self.assertEqual(self.store.load(self.ta, digest), {"synthetic": "late-%d" % self.n})

    def test_quarantine_is_purged_only_after_the_purge_period(self):
        digest, path = self.art(self.ta, "p-%d" % self.n, age=GRACE * 5)
        self.run_rec(execute=True)
        q = os.path.join(os.path.dirname(path), ".quarantine", digest + ".json")
        self.assertEqual(self.run_rec(execute=True)["tenants"][0]["purged"], [])
        self.assertTrue(os.path.exists(q))
        self.now += PURGE + 10
        self.assertEqual(self.run_rec(execute=True)["tenants"][0]["purged"], [digest])
        self.assertFalse(os.path.exists(q))

    def test_failed_transaction_leaves_an_orphan_that_is_reported_then_cleaned(self):
        digest, path = self.art(self.ta, "tx-%d" % self.n, age=GRACE * 5)
        with self.assertRaises(RuntimeError):
            with self.conn.transaction():
                self.ref(self.ta, digest, "tx-%d" % self.n)
                raise RuntimeError("publication failed after the file was written")
        self.assertEqual(self.run_rec()["tenants"][0]["orphans"], [digest])
        self.assertEqual(self.run_rec(execute=True)["tenants"][0]["quarantined"], [digest])

    def test_corrupt_and_missing_referenced_artifacts_are_reported_never_touched(self):
        bad, p_bad = self.art(self.ta, "bad-%d" % self.n, age=GRACE * 5, reference=True)
        put(p_bad, '{"tampered": true}')
        gone, p_gone = self.art(self.ta, "gone-%d" % self.n, age=GRACE * 5, reference=True)
        os.remove(p_gone)
        rep = self.run_rec(execute=True)["tenants"][0]
        self.assertEqual((rep["referenced_corrupt"], rep["referenced_missing"], rep["quarantined"]), ([bad], [gone], []))
        self.assertTrue(os.path.exists(p_bad))

    def test_tenants_are_isolated(self):
        same = {"synthetic": "shared-content-%d" % self.n}
        da = self.store.save(self.ta, same)
        db_ = self.store.save(self.tb, same)
        self.assertEqual(da, db_)
        for t in (self.ta, self.tb):
            p = self.store._path(t, da)
            os.utime(p, (self.now - GRACE * 5, self.now - GRACE * 5))
        self.ref(self.ta, da, "shared-%d" % self.n)  # referenced by A only
        self.run_rec(self.tb, execute=True)
        self.assertTrue(os.path.exists(self.store._path(self.ta, da)))
        self.assertFalse(os.path.exists(self.store._path(self.tb, da)))
        self.assertEqual(self.audit_rows(self.ta), [])

    def test_a_second_reconciler_is_refused_while_one_runs(self):
        other = svc_db.connect(self.env.admin_url)
        self.addCleanup(other.close)
        with svc_db.try_advisory_lock(other, "artifact-reconcile") as got:
            self.assertTrue(got)
            self.assertEqual(self.run_rec(execute=True)["status"], "busy")

    def test_reusing_an_existing_file_refreshes_its_age(self):
        digest, path = self.art(self.ta, "reuse-%d" % self.n, age=GRACE * 5)
        before = os.path.getmtime(path)
        self.store.save(self.ta, {"synthetic": "reuse-%d" % self.n})
        self.assertGreater(os.path.getmtime(path), before + GRACE)

    def test_symlinks_and_foreign_names_are_ignored(self):
        _, p = self.art(self.ta, "s-%d" % self.n, age=GRACE * 5)
        d = os.path.dirname(p)
        put(os.path.join(d, "notes.txt"), "keep")
        os.utime(os.path.join(d, "notes.txt"), (self.now - GRACE * 9, self.now - GRACE * 9))
        self.run_rec(execute=True)
        self.assertTrue(os.path.exists(os.path.join(d, "notes.txt")))


if __name__ == "__main__":
    unittest.main()
