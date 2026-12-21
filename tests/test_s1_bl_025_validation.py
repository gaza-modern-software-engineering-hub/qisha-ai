"""Synthetic T-08 validation using the shared exact number parser."""
import unittest
from qisha.modules.m15.numbers import parse_number
from qisha.modules.m05.validation import validate_observation
from qisha.modules.m05.lifecycle import reconcile


class ObservationTests(unittest.TestCase):
    def check(self, *, bounds=(0, 10), **overrides):
        row = dict(trainee_pseudo_id="SYN-L2-913", occasion="post", instrument_code="test",
                   instrument_version="v1", attempt_seq="1", raw_score="7.50", result_status="submitted",
                   assessment_timestamp="2030-01-01T12:00:00+02:00", item_code="", assessor_ref="")
        row.update(overrides)
        return validate_observation(row, eligible={"SYN-L2-913": "membership"},
                                    instrument=("test", "v1"), occurrences={"post": "one"},
                                    items={"I1"}, assessors={"A1", "A2"}, bounds=bounds,
                                    parse=parse_number, separator=".")

    def test_locale(self):
        self.assertEqual(self.check(), self.check(raw_score="\u0667\u066b\u0665",
                                                  assessment_timestamp="2030-01-01T10:00:00Z"))
        self.assertEqual(self.check(raw_score="7,50").reason, "EX-AMBIGUOUS-DECIMAL")

    def test_missing_and_rejected(self):
        self.assertEqual(self.check(raw_score="").status, "missing_incomplete")
        self.assertEqual(self.check(raw_score="11").reason, "EX-INVALID-RANGE")
        self.assertEqual(self.check(raw_score="7.1", bounds=(0, 7.1)).status, "accepted")
        self.assertEqual(self.check(trainee_pseudo_id="other").reason, "EX-NOT-ELIGIBLE")
        self.assertEqual(self.check(attempt_seq="0").status, "rejected")
        self.assertEqual(self.check(instrument_version="v2").status, "rejected")
        self.assertEqual(self.check(assessment_timestamp="2030-01-01T10:00").status, "rejected")

    def test_grain(self):
        rows = [self.check(assessor_ref=x, item_code="I1") for x in ("A1", "A2")]
        self.assertEqual(reconcile(rows, read=2, trailing=0).eligible, (1, 2))
        conflict = reconcile([self.check(), self.check(raw_score="1")], read=2, trailing=0)
        self.assertEqual(conflict.eligible, ())
