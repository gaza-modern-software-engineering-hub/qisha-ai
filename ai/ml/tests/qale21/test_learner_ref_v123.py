"""v1.23: what outlives a governed deletion (revocation list, consumed evaluation reservations) must not hold raw learner identifiers."""
import os
import tempfile
import unittest

from q21_testkit import World, bs, dt


def stored(world, *parts):
    return bs.canon(world.P.fs.read(("tenants", world.T) + parts))


class LearnerReferences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.w = World(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def all_ids(self):
        return [i for ids in self.w.ids.values() for i in ids]

    def test_consumed_reservations_hold_no_learner_id_and_still_block_reuse(self):
        reservations = self.w.P._reservations(self.w.T)
        self.assertTrue(reservations)
        text = bs.canon(reservations)
        self.assertFalse([i for i in self.all_ids() if '"%s|' % i in text])
        rows = self.w.P._dataset(self.w.T, self.w.ds1)["rows"]
        later = max(r["eval_to"] for r in reservations) + 1
        used = set(reservations[0]["member_keys"])
        reused = [r for r in rows if self.w.P._row_ref(self.w.T, r) in used]
        self.assertTrue(reused)
        self.assertEqual(self.w.P._window_problem(self.w.T, {"eval_from": later}, reused), "evaluation_cohort_overlaps_consumed_window")

    def test_revocation_list_holds_no_learner_id_and_still_revokes(self):
        gone = self.w.ids[1][:2]
        self.w.P.revoke(self.w.rev, "learners", gone, "CONSENT_WITHDRAWN")
        text = stored(self.w, "revocations.json")
        self.assertFalse([i for i in gone if '"%s"' % i in text])
        self.assertEqual(self.w.P._rec(self.w.T, self.w.v1)["state"], "REVOKED")
        seen = {r.get("learner_id") for r in self.w.P._view(self.w.T).records("enrollment")}
        self.assertFalse(seen & set(gone))
        self.assertTrue(seen)

    def test_no_other_stored_document_holds_a_learner_id(self):
        """Walks everything the file platform stored; only dataset snapshots and the prediction log (both removed by governed deletion) may name learners."""
        self.w.P.revoke(self.w.rev, "learners", self.w.ids[2][:2], "CONSENT_WITHDRAWN")
        leaks = []
        for base, _, files in os.walk(self.w.P.fs.root):
            if os.path.basename(base) in ("datasets", "predictions"):
                continue
            for name in files:
                with open(os.path.join(base, name), encoding="utf-8", errors="replace") as f:
                    text = f.read()
                if any(i in text for i in self.all_ids()):
                    leaks.append(os.path.relpath(os.path.join(base, name), self.w.P.fs.root))
        self.assertEqual(leaks, [])


class ConvertingStoredDocuments(unittest.TestCase):
    """The pure conversion that migration 0003 applies to rows written before this change."""

    def test_revocations_are_converted_once(self):
        old = {"learners": ["L1"], "sources": ["S"], "datasets": [], "log": [{"scope": "learners", "ids": ["L1"]}, {"scope": "sources", "ids": ["S"]}]}
        new = dt.hide_revocations("n", "T", old)
        self.assertEqual(new["learners"], [dt.learner_ref("n", "T", "L1")])
        self.assertEqual(new["log"][0]["ids"], new["learners"])
        self.assertEqual(new["log"][1]["ids"], ["S"])
        self.assertEqual(dt.hide_revocations("n", "T", new), new)
        self.assertEqual(old["learners"], ["L1"])

    def test_reservation_keys_are_converted_once(self):
        new = dt.hide_reservation("n", "T", {"member_keys": ["L1|C1|5"], "status": "COMPLETED"})
        self.assertEqual(new, {"member_keys": [dt.row_ref("n", "T", "L1|C1|5")], "status": "COMPLETED"})
        self.assertEqual(dt.hide_reservation("n", "T", new), new)

    def test_references_differ_between_tenants(self):
        self.assertNotEqual(dt.learner_ref("n", "A", "L1"), dt.learner_ref("n", "B", "L1"))


if __name__ == "__main__":
    unittest.main()
