"""Separated database duties after the administrative bootstrap: owner, monitor and backup roles beside the runtime logins."""
import os
import subprocess
import tempfile
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import psycopg
    import svc_admin

WD = "WITHDRAWAL_RISK"


class Roles(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client()
        cls.a = kit.Institution(cls.env, cls.client, "T-A")
        svc_admin.bootstrap_roles(cls.env.admin_url)
        svc_admin.bootstrap_roles(cls.env.admin_url)  # repeating the bootstrap is safe

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def as_role(self, role, query):
        with psycopg.connect(self.env.admin_url, autocommit=True) as conn:
            conn.execute("SET ROLE " + role)
            cur = conn.execute(query)
            return cur.fetchall() if cur.description else cur.rowcount

    def test_the_service_still_works_and_the_owner_role_can_change_the_schema(self):
        done = self.a.train(self.env.worker())
        self.assertEqual(done["state"], "COMPLETED", done)
        attributes = self.env.sql("SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = 'qisha_owner'")[0]
        self.assertEqual(attributes, (False, False, False))
        self.as_role("qisha_owner", "ALTER TABLE qisha_ml.jobs ADD COLUMN probe int")
        self.as_role("qisha_owner", "ALTER TABLE qisha_ml.jobs DROP COLUMN probe")
        for login in (self.env.api_url, self.env.worker_url):
            with psycopg.connect(login, autocommit=True) as conn:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute("ALTER TABLE qisha_ml.jobs ADD COLUMN probe int")

    def test_the_monitor_sees_counts_and_no_rows(self):
        counts = self.as_role("qisha_monitor", "SELECT * FROM qisha_ml.health_counts()")
        self.assertTrue(all(len(row) == 2 for row in counts))
        for table in ("jobs", "canonical_records", "audit_log", "prediction_log", "revocation_records"):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=table):
                self.as_role("qisha_monitor", "SELECT * FROM qisha_ml." + table)
        with psycopg.connect(self.env.api_url, autocommit=True) as conn:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM qisha_ml.health_counts()")

    def test_the_backup_role_dumps_every_tenant_and_cannot_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "dump.sql")
            subprocess.run([os.path.join(os.environ["QISHA_PG_BIN"], "pg_dump"), "--role=qisha_backup", "-f", out, "-d", self.env.admin_url], check=True, capture_output=True)
            with open(out, encoding="utf-8") as f:
                self.assertIn(self.a.ids[1][0], f.read())
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.as_role("qisha_backup", "DELETE FROM qisha_ml.quarantine")


if __name__ == "__main__":
    unittest.main()
