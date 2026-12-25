"""PROPOSAL: keyed references through the service, with the key enrolled by the operator."""
import json
import os
import tempfile
import unittest
from unittest import mock

import svc_testkit as kit

if not kit.MISSING:
    import svc_admin


class KeyedReferencesInTheService(kit.Base):
    def test_enrolled_key_keys_new_references_and_a_lost_key_stops_serving(self):
        env = kit.Env()
        self.addCleanup(env.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "keys.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"active": "k1", "keys": {"k1": "ab" * 32}}, f)
        os.chmod(path, 0o600)  # the loader refuses a key that other users can read
        client = env.client()
        a = kit.Institution(env, client, "T-K")
        body = {"scope": "learners", "ids": a.ids[1][:1], "reason": "CONSENT_WITHDRAWN"}
        with mock.patch.dict(os.environ, {"ML_LEARNER_REF_KEY_FILE": path}):
            keyed = env.client()
            refused = keyed.post(a.base + "/revocations", json=body, headers=a.rev)
            self.assertEqual(refused.status_code, 409, refused.text)  # not enrolled yet
            svc_admin.enrol_learner_ref_keys(env.admin_url, env.settings)
            enrolled = env.client()
            self.assertEqual(enrolled.post(a.base + "/revocations", json=body, headers=a.rev).status_code, 200)
        stored = env.sql("SELECT payload FROM qisha_ml.revocation_records WHERE tenant_id = 'T-K'")[0][0]
        self.assertIn('"lr1:k1:', stored)
        without = env.client()  # the variable is gone: fail closed
        r = without.post(a.base + "/objectives/WITHDRAWAL_RISK/datasets", json={}, headers=a.req)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("learner_ref_key_unavailable", r.text)


if __name__ == "__main__":
    unittest.main()
