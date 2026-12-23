"""Migrations, constraints and row-level security, checked with the restricted application logins."""
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import psycopg
    import svc_db
    import svc_store


class Migrations(kit.Base):
    def test_upgrade_from_empty_downgrade_and_upgrade_again(self):
        env = kit.Env(migrate=False)
        self.addCleanup(env.close)
        self.assertEqual(env.sql("SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'qisha_ml'")[0][0], 0)
        svc_db.migrate(env.admin_url)
        tables = env.sql("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'qisha_ml'")[0][0]
        self.assertGreaterEqual(tables, 20)
        svc_db.rollback(env.admin_url)
        self.assertEqual(env.sql("SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'qisha_ml'")[0][0], 0)
        svc_db.migrate(env.admin_url)
        self.assertEqual(env.sql("SELECT version_num FROM public.alembic_version")[0][0], svc_db.SCHEMA_HEAD)

    def test_every_tenant_table_forces_row_level_security(self):
        env = kit.Env()
        self.addCleanup(env.close)
        rows = env.sql("SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' WHERE n.nspname = 'qisha_ml' AND c.relkind = 'r'")
        self.assertGreaterEqual(len(rows), 18)
        self.assertEqual([r[0] for r in rows if not (r[1] and r[2])], [])

    def test_application_logins_cannot_bypass_row_level_security(self):
        env = kit.Env()
        self.addCleanup(env.close)
        rows = env.sql("SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN ('qisha_api_login', 'qisha_worker_login', 'qisha_app', 'qisha_worker')")
        self.assertEqual(len(rows), 4)
        self.assertEqual([r for r in rows if r[1] or r[2]], [])


class Isolation(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        client = cls.env.client()
        cls.a = kit.Institution(cls.env, client, "T-A", sizes=(12, 12, 12))
        cls.b = kit.Institution(cls.env, client, "T-B", sizes=(12, 12, 12), seed=4)
        cls.a.dataset()
        cls.b.dataset()

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def tables(self):
        return [r[0] for r in self.env.sql("SELECT table_name FROM information_schema.columns WHERE table_schema = 'qisha_ml' AND column_name = 'tenant_id'")]

    def test_a_tenant_session_sees_only_its_own_rows_in_every_table(self):
        seen = 0
        for t in self.tables():
            if t == "worker_heartbeats":
                continue
            rows = self.env.sql("SELECT DISTINCT tenant_id FROM qisha_ml." + t, url=self.env.api_url, tenant="T-A")
            self.assertLessEqual({r[0] for r in rows}, {"T-A"}, t)
            seen += len(rows)
        self.assertGreaterEqual(seen, 4)

    def test_without_a_tenant_no_row_is_visible(self):
        for t in self.tables():
            self.assertEqual(self.env.sql("SELECT count(*) FROM qisha_ml." + t, url=self.env.api_url)[0][0], 0, t)

    def test_writing_for_another_tenant_is_rejected_by_the_database(self):
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.env.sql("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id) VALUES ('T-B', 'x', 'x', 'x', 'x')", url=self.env.api_url, tenant="T-A")

    def test_immutable_records_cannot_be_changed_even_by_the_owner(self):
        for statement in ("UPDATE qisha_ml.canonical_records SET payload = '{}'", "DELETE FROM qisha_ml.canonical_records", "UPDATE qisha_ml.dataset_versions SET payload = '{}'",
                          "DELETE FROM qisha_ml.lifecycle_events", "DELETE FROM qisha_ml.audit_log"):
            with self.assertRaises(psycopg.errors.IntegrityConstraintViolation, msg=statement):
                self.env.sql(statement)

    def test_the_application_login_has_no_delete_right(self):
        for t in ("canonical_records", "model_versions", "evaluation_reservations", "audit_log"):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=t):
                self.env.sql("DELETE FROM qisha_ml." + t, url=self.env.api_url, tenant="T-A")

    def test_unknown_document_paths_are_refused(self):
        for parts in (("tenants", "T-A", "secrets", "x.json"), ("elsewhere.json",), ("tenants", "..", "config.json")):
            with self.assertRaises(svc_store.bs.Denied):
                svc_store.route(parts)


if __name__ == "__main__":
    unittest.main()
