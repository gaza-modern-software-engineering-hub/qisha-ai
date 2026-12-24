"""Composition wiring: persisted destination drives T-08 validation."""
import unittest

from qisha.modules.m15.numbers import parse_number
from qisha.modules.m05.composition import make_validate_rows
from qisha.modules.m05.lifecycle import Batch, finish


class CompositionTests(unittest.TestCase):
    def test_validate_rows_uses_persisted_destination(self):
        destination = {"validation": {
            "eligible": {"SYN-L2-913": "membership"},
            "instrument": ["test", "v1"], "occurrences": {"post": "one"},
            "items": [], "assessors": [], "bounds": [0, 10], "separator": "."}}
        row = dict(trainee_pseudo_id="SYN-L2-913", occasion="post",
                   instrument_code="test", instrument_version="v1",
                   attempt_seq="1", raw_score="7.50", result_status="submitted",
                   assessment_timestamp="2030-01-01T10:00:00Z",
                   item_code="", assessor_ref="")
        findings, snapshot = make_validate_rows(parse_number)(
            None, "batch", [row], destination)
        self.assertEqual(findings[0].status, "accepted")
        self.assertIn("destination_digest", snapshot)
        with self.assertRaises(PermissionError):
            make_validate_rows(parse_number)(None, "batch", [row], None)

    def test_validation_failed_transition(self):
        batch = Batch("validating", 3, job="job")
        self.assertEqual(finish(batch, "job", 3, failed=True).state,
                         "validation_failed")
