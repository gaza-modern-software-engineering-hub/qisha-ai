"""PROPOSAL (not approved, disabled unless a key file is configured): keyed learner references with the key held outside the database."""
import json
import os
import tempfile
import unittest

from q21_testkit import World, bs
import q21_refs as refs

K1, K2 = "11" * 32, "22" * 32


def ring(tmp, keys, active):
    path = os.path.join(tmp, "keys-%s-%s.json" % (active, "".join(sorted(keys))))
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"active": active, "keys": keys}, f)
    os.chmod(path, 0o600)  # the loader refuses a key that other users can read
    return refs.load(path)


class KeyFile(unittest.TestCase):
    def test_no_configuration_means_disabled(self):
        self.assertIsNone(refs.load(None))
        self.assertIsNone(refs.load(""))

    def test_a_missing_or_weak_key_is_an_error_and_nothing_is_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "nothing.json")
            with self.assertRaises(bs.Refused):
                refs.load(missing)
            self.assertFalse(os.path.exists(missing))
            with self.assertRaises(bs.Refused):
                ring(tmp, {"k1": "11" * 8}, "k1")


    @unittest.skipUnless(os.name == "posix", "file permission bits are only checked on POSIX")
    def test_a_key_that_others_can_read_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            ring(tmp, {"k1": K1}, "k1")
            path = os.path.join(tmp, "keys-k1-k1.json")
            os.chmod(path, 0o640)
            with self.assertRaises(bs.Refused):
                refs.load(path)


class KeyedReferences(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.w = tmp.name, World(tmp.name)
        self.P, self.T = self.w.P, self.w.T
        self.one = ring(self.tmp, {"k1": K1}, "k1")

    def enable(self, keys):
        self.P.refs, self.P._vc = keys, {}
        self.P.enrol_learner_ref_keys()

    def visible(self):
        return {r.get("learner_id") for r in self.P._view(self.T).records("enrollment")}

    def revoke(self, ids):
        self.P.revoke(self.w.rev, "learners", ids, "CONSENT_WITHDRAWN")

    def stored(self):
        return bs.canon(self.P.fs.read(("tenants", self.T, "revocations.json")))

    def test_new_references_are_keyed_and_still_revoke(self):
        self.enable(self.one)
        gone = self.w.ids[1][:2]
        self.revoke(gone)
        self.assertIn('"lr1:k1:', self.stored())
        self.assertNotIn('"lr:', self.stored())
        self.assertFalse(self.visible() & set(gone))
        self.assertEqual(self.P._rec(self.T, self.w.v1)["state"], "REVOKED")

    def test_references_written_before_enabling_and_before_rotation_still_match(self):
        a, b, c = self.w.ids[1][:3]
        self.revoke([a])
        self.enable(self.one)
        self.revoke([b])
        self.enable(ring(self.tmp, {"k1": K1, "k2": K2}, "k2"))
        self.revoke([c])
        self.assertFalse(self.visible() & {a, b, c})
        reused = [r for r in self.P._dataset(self.T, self.w.ds1)["rows"]
                  if set(self.P._row_candidates(self.T, r)) & set(self.P._reservations(self.T)[0]["member_keys"])]
        self.assertTrue(reused)  # a window consumed before the key existed still blocks reuse

    def test_without_the_key_or_with_a_different_one_nothing_is_served(self):
        self.enable(self.one)
        self.revoke(self.w.ids[1][:1])
        for broken in (None, ring(self.tmp, {"k9": K2}, "k9"), ring(self.tmp, {"k1": K2}, "k1")):
            self.P.refs, self.P._vc = broken, {}
            with self.assertRaisesRegex(bs.Refused, "learner_ref_key_unavailable"):
                self.visible()

    def test_a_key_that_was_not_enrolled_cannot_write(self):
        self.P.refs = self.one
        with self.assertRaisesRegex(bs.Refused, "learner_ref_key_unavailable"):
            self.revoke(self.w.ids[1][:1])


if __name__ == "__main__":
    unittest.main()
