"""Migration 0003 on rows written by revision 0002: raw learner identifiers are replaced, finality is kept, and there is no silent way back."""
import json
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

    def test_rows_written_before_0003_are_converted(self):
        env = kit.Env(migrate=False)
        self.addCleanup(env.close)
        svc_db.migrate(env.admin_url, "0002")
        self.put(env, "platform_documents", ["doc_key"], ["platform.json"], {"nonce": NONCE})
        self.put(env, "tenants", ["tenant_id"], [TENANT], {"tenant_id": TENANT})
        self.put(env, "model_artifacts", ["tenant_id", "doc_key"], [TENANT, "M1"], {})
        self.put(env, "model_versions", ["tenant_id", "doc_key"], [TENANT, "M1"], {"objective": "O", "state": "REJECTED"})
        self.put(env, "evaluation_reservations", ["tenant_id", "doc_key"], [TENANT, "c1"], {"candidate": "M1", "member_keys": ["L77|C1|300"], "status": "COMPLETED"})
        self.put(env, "revocation_records", ["tenant_id", "doc_key"], [TENANT, "revocations.json"],
                 {"learners": ["L77"], "sources": [], "datasets": [], "log": [{"scope": "learners", "ids": ["L77"]}]})

        svc_db.migrate(env.admin_url)

        reservation = self.read(env, "evaluation_reservations")
        self.assertEqual(reservation["member_keys"], [dt.row_ref(NONCE, TENANT, "L77|C1|300")])
        self.assertEqual(reservation["status"], "COMPLETED")
        self.assertEqual(self.read(env, "revocation_records")["learners"], [dt.learner_ref(NONCE, TENANT, "L77")])
        self.assertNotIn("L77", bs.canon(self.read(env, "revocation_records")))
        with self.assertRaises(psycopg.errors.IntegrityError):  # the finality trigger is back on
            env.sql("UPDATE qisha_ml.evaluation_reservations SET payload = payload")
        forced = env.sql("SELECT count(*) FROM pg_class WHERE relname IN ('tenants', 'revocation_records', 'evaluation_reservations') AND relforcerowsecurity")
        self.assertEqual(forced[0][0], 3)
        with self.assertRaisesRegex(Exception, "downgrade_refused"):
            svc_db.rollback(env.admin_url, "0002")


if __name__ == "__main__":
    unittest.main()
