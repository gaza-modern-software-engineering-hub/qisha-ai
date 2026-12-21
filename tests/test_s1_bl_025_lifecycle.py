"""Synthetic import transition and reconciliation checks."""
import unittest
from dataclasses import replace

from qisha.modules.m05.lifecycle import (
    Batch, Conflict, Finding, reconcile, request, finish, cancel, fingerprint,
)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.rows = [Finding("a", "1"), Finding("b", "2"), Finding("a", "1")]
        self.result = reconcile(self.rows, read=4, trailing=1)
        self.batch = Batch("validated", 3, self.result)
        self.counts = dict(self.result.counts)

    def test_duplicate_is_diagnostic(self):
        self.assertEqual(self.counts["accepted"], 2)
        self.assertEqual(self.counts["duplicate_collapsed"], 1)
        self.assertEqual(self.result.representatives, (1, 2, 1))
        self.assertEqual(sum(self.counts.values()), 3)

    def test_conflict_includes_first_and_duplicates(self):
        result = reconcile(self.rows + [Finding("a", "3")], read=4, trailing=0)
        self.assertEqual(dict(result.counts)["quarantined_conflict"], 3)
        self.assertEqual(result.eligible, (2,))

    def test_missing_and_rejected(self):
        result = reconcile([Finding(None, None, "rejected"),
                            Finding("x", None, "missing_incomplete")], read=2, trailing=0)
        self.assertEqual(result.eligible, (2,))

    def test_lost_row(self):
        with self.assertRaises(Conflict):
            reconcile(self.rows, read=4, trailing=0)

    def test_stale_commit(self):
        for counts in ({}, dict(self.counts, accepted=True), dict(self.counts, accepted=1)):
            with self.assertRaises(Conflict):
                request(self.batch, "commit", 3, counts)
        with self.assertRaises(Conflict):
            request(self.batch, "commit", 2, self.counts)

    def test_commit_once(self):
        pending = request(self.batch, "commit", 3, self.counts)
        self.assertEqual(pending.eligible, ())
        committed = finish(pending, pending.job, 4)
        self.assertEqual(committed.eligible, (1, 2))
        for call in (lambda: finish(committed, pending.job, 4),
                     lambda: cancel(pending, 4), lambda: cancel(committed, 5)):
            with self.assertRaises(Conflict):
                call()

    def test_cancel_fences_validation(self):
        running = request(self.batch, "validate", 3)
        discarded = cancel(running, 4)
        self.assertEqual(discarded.state, "discarded")
        with self.assertRaises(Conflict):
            finish(discarded, running.job, 4, self.result)

    def test_revalidate_after_failure(self):
        pending = request(self.batch, "commit", 3, self.counts)
        failed = finish(pending, pending.job, 4, failed=True)
        running = request(failed, "validate", 5)
        self.assertEqual(finish(running, running.job, 6, self.result).state, "validated")

    def test_binding(self):
        self.assertNotEqual(fingerprint({"tenant": "a"}, b"a"), fingerprint({"tenant": "b"}, b"a"))
        self.assertNotEqual(fingerprint({}, b"a"), fingerprint({}, b"b"))
