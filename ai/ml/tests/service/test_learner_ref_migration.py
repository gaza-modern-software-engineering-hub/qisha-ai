"""Migration 0003 on rows written by revision 0002: raw learner identifiers are replaced, finality is kept, and there is no silent way back."""
import json
import os
import secrets
import subprocess
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import psycopg
    import q21_base as bs
    import q21_data as dt
    import svc_db

NONCE, TENANT = "N-migration", "T-M"


class LearnerReferenceMigration(kit.Base):
    def put(self, env, table, columns, values, doc):
        names = columns + ["payload", "payload_sha256"]
        env.sql("INSERT INTO qisha_ml.%s (%s) VALUES (%s)" % (table, ", ".join(names), ", ".join(["%s"] * len(names))), values + [bs.canon(doc), bs.sha(doc)])

    def read(self, env, table):
        payload, digest = env.sql("SELECT payload, payload_sha256 FROM qisha_ml.%s" % table)[0]
        doc = json.loads(payload)
        self.assertEqual(bs.sha(doc), digest)
        return doc

    def populated(self, tenants=(TENANT,)):
        """A database at revision 0002 holding raw identifiers, as written by the earlier code."""
        env = kit.Env(migrate=False)
        self.addCleanup(env.close)
        svc_db.migrate(env.admin_url, "0002")
        self.put(env, "platform_documents", ["doc_key"], ["platform.json"], {"nonce": NONCE})
        for t in tenants:
            self.put(env, "tenants", ["tenant_id"], [t], {"tenant_id": t})
            self.put(env, "model_artifacts", ["tenant_id", "doc_key"], [t, "M1"], {})
            self.put(env, "model_versions", ["tenant_id", "doc_key"], [t, "M1"], {"objective": "O", "state": "REJECTED"})
            self.put(env, "evaluation_reservations", ["tenant_id", "doc_key"], [t, "c1"], {"candidate": "M1", "member_keys": ["L77|C1|300"], "status": "COMPLETED"})
            self.put(env, "revocation_records", ["tenant_id", "doc_key"], [t, "revocations.json"],
                     {"learners": ["L77"], "sources": [], "datasets": [], "log": [{"scope": "learners", "ids": ["L77"]}]})
        return env

    def version(self, env):
        return env.sql("SELECT version_num FROM public.alembic_version")[0][0]

    def assert_protections_on(self, env):
        forced = env.sql("SELECT count(*) FROM pg_class WHERE relname IN ('tenants', 'revocation_records', 'evaluation_reservations') AND relforcerowsecurity")
        self.assertEqual(forced[0][0], 3)
        with self.assertRaises(psycopg.errors.IntegrityError):  # the finality trigger is on
            env.sql("UPDATE qisha_ml.evaluation_reservations SET payload = payload")

    def assert_converted(self, env, tenant=TENANT):
        doc = lambda table: json.loads(env.sql("SELECT payload FROM qisha_ml.%s WHERE tenant_id = %%s" % table, (tenant,))[0][0])
        self.assertEqual(doc("evaluation_reservations")["member_keys"], [dt.row_ref(NONCE, tenant, "L77|C1|300")])
        self.assertEqual(doc("evaluation_reservations")["status"], "COMPLETED")
        self.assertEqual(doc("revocation_records")["learners"], [dt.learner_ref(NONCE, tenant, "L77")])
        self.assertNotIn("L77", bs.canon(doc("revocation_records")))
        for table in ("evaluation_reservations", "revocation_records"):
            payload, digest = env.sql("SELECT payload, payload_sha256 FROM qisha_ml.%s WHERE tenant_id = %%s" % table, (tenant,))[0]
            self.assertEqual(bs.sha(json.loads(payload)), digest)

    def test_rows_of_every_tenant_are_converted_once_and_there_is_no_way_back(self):
        env = self.populated(("T-M", "T-N"))
        svc_db.migrate(env.admin_url)
        svc_db.migrate(env.admin_url)  # a repeated deployment changes nothing
        self.assert_converted(env, "T-M")
        self.assert_converted(env, "T-N")
        refs = env.sql("SELECT payload FROM qisha_ml.revocation_records ORDER BY tenant_id")
        self.assertNotEqual(json.loads(refs[0][0])["learners"], json.loads(refs[1][0])["learners"])  # the same identifier cannot be linked across tenants
        self.assert_protections_on(env)
        with self.assertRaisesRegex(Exception, "downgrade_refused"):
            svc_db.rollback(env.admin_url, "0002")
        self.assertEqual(self.version(env), "0003")

    def test_a_failure_half_way_leaves_the_database_as_it_was(self):
        env = self.populated()
        env.sql("INSERT INTO qisha_ml.revocation_records (tenant_id, doc_key, payload, payload_sha256) VALUES (%s, 'zz', 'not json', 'x')", (TENANT,))
        before = env.sql("SELECT payload FROM qisha_ml.revocation_records ORDER BY doc_key")
        with self.assertRaises(Exception):
            svc_db.migrate(env.admin_url)
        self.assertEqual(self.version(env), "0002")
        self.assertEqual(env.sql("SELECT payload FROM qisha_ml.revocation_records ORDER BY doc_key"), before)
        self.assert_protections_on(env)
        env.sql("DELETE FROM qisha_ml.revocation_records WHERE doc_key = 'zz'")
        svc_db.migrate(env.admin_url)
        self.assert_converted(env)

    def test_a_restricted_owner_role_can_apply_0003(self):
        """0001 and 0002 need an administrator (they alter roles); later revisions are applied here by a role that is neither superuser nor BYPASSRLS."""
        env = self.populated()
        secret = secrets.token_hex(16)
        env.sql("DO $$ BEGIN CREATE ROLE qisha_test_migrator LOGIN NOSUPERUSER NOBYPASSRLS; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        env.sql("ALTER ROLE qisha_test_migrator PASSWORD '%s'" % secret)
        env.sql("GRANT USAGE ON SCHEMA public TO qisha_test_migrator")
        env.sql("ALTER SCHEMA qisha_ml OWNER TO qisha_test_migrator")
        for schema, table in env.sql("SELECT schemaname, tablename FROM pg_tables WHERE schemaname = 'qisha_ml' OR tablename = 'alembic_version'"):
            env.sql('ALTER TABLE %s."%s" OWNER TO qisha_test_migrator' % (schema, table))
        host = env.admin_url.split("@", 1)[1]
        url = "".join(("postgresql", "://", "qisha_test_migrator", ":", secret, "@", host))
        self.assertEqual(env.sql("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user", url=url)[0][0], False)
        self.assertEqual(env.sql("SELECT count(*) FROM qisha_ml.revocation_records", url=url)[0][0], 0)  # forced row-level security binds the owner too
        svc_db.migrate(url)
        self.assertEqual(self.version(env), "0003")
        self.assert_converted(env)
        self.assert_protections_on(env)

    def test_a_backup_taken_after_the_migration_restores_the_same_protections(self):
        env = self.populated()
        svc_db.migrate(env.admin_url)
        target = env.name + "_restored"
        dump = os.path.join(env.tmp, "backup.dump")
        tool = lambda name: os.path.join(os.environ["QISHA_PG_BIN"], name)
        subprocess.run([tool("pg_dump"), "-Fc", "-f", dump, "-d", env.admin_url], check=True, capture_output=True)
        env.sql("CREATE DATABASE " + target)
        restored = env.admin_url.rsplit("/", 1)[0] + "/" + target
        subprocess.run([tool("pg_restore"), "--exit-on-error", "-d", restored, dump], check=True, capture_output=True)
        env.admin_url = restored
        self.assertEqual(self.version(env), "0003")
        self.assert_converted(env)
        self.assert_protections_on(env)


if __name__ == "__main__":
    unittest.main()
