"""AC-107: every non-accepted row reports row, column, reason and fate without values."""
import unittest

from qisha.modules.m05.http import page
from qisha.modules.m05.lifecycle import Finding, reconcile
from qisha.modules.m05.validation import validate_observation
from qisha.modules.m05.worker import diagnostic_rows
from qisha.modules.m15.numbers import parse_number


ROW = dict(raw_score="7", trainee_pseudo_id="SYN-L2-913", occasion="post", instrument_code="test",
           instrument_version="v1", attempt_seq="1", result_status="submitted",
           assessment_timestamp="2030-01-01T12:00:00+02:00", item_code="", assessor_ref="")


def check(**overrides):
    return validate_observation(
        ROW | overrides, eligible={"SYN-L2-913": "member"}, instrument=("test", "v1"),
        occurrences={"pre": "zero", "post": "one", "other": "two"}, items={"I1"},
        assessors={"A1"}, bounds=(0, 10), parse=parse_number, separator=".")


class FindingColumnTests(unittest.TestCase):
    def test_each_reason_names_the_failing_column(self):
        for overrides, reason, column in (
            ({"trainee_pseudo_id": "SYN-L2-000"}, "EX-NOT-ELIGIBLE", "trainee_pseudo_id"),
            ({"instrument_code": "x"}, "IMP-ROW-UNKNOWN-INSTRUMENT", "instrument_code"),
            ({"instrument_version": "x"}, "IMP-ROW-UNKNOWN-INSTRUMENT", "instrument_version"),
            ({"occasion": "x"}, "IMP-ROW-UNKNOWN-OCCURRENCE", "occasion"),
            ({"assessment_occurrence_id": "x"}, "IMP-ROW-UNKNOWN-OCCURRENCE", "assessment_occurrence_id"),
            ({"item_code": "x"}, "IMP-ROW-UNKNOWN-ITEM", "item_code"),
            ({"assessor_ref": "x"}, "IMP-ROW-TYPE-INVALID", "assessor_ref"),
            ({"attempt_seq": "0"}, "IMP-ROW-ATTEMPT-INVALID", "attempt_seq"),
            ({"assessment_timestamp": "2030-01-01T12:00"}, "IMP-ROW-DATE-AMBIGUOUS", "assessment_timestamp"),
            ({"assessment_timestamp": "x"}, "IMP-ROW-DATE-INVALID", "assessment_timestamp"),
            ({"result_status": "x"}, "IMP-ROW-ENUM-INVALID", "result_status"),
            ({"grain": "item"}, "IMP-ROW-ENUM-INVALID", "grain"),
            ({"raw_score": "7,5"}, "EX-AMBIGUOUS-DECIMAL", "raw_score"),
            ({"raw_score": "11"}, "EX-INVALID-RANGE", "raw_score"),
            ({"raw_score": "", "occasion": "pre"}, "EX-MISSING-PRE", "raw_score"),
            ({"raw_score": ""}, "EX-MISSING-POST", "raw_score"),
            ({"raw_score": "", "occasion": "other"}, "IMP-ROW-TYPE-INVALID", "raw_score"),
            ({"result_status": "absent"}, "IMP-ROW-TYPE-INVALID", "result_status"),
            (dict.fromkeys(ROW, ""), "IMP-ROW-EMPTY", None),
        ):
            with self.subTest(reason=reason, column=column):
                finding = check(**overrides)
                self.assertEqual((finding.reason, finding.column), (reason, column))

    def test_column_never_changes_reconciliation(self):
        rows = [Finding("k", "1", column="a"), Finding("k", "1", column="b")]
        self.assertEqual(reconcile(rows, read=2, trailing=0).fates,
                         ("accepted", "duplicate_collapsed"))


class DiagnosticRowTests(unittest.TestCase):
    order = ["raw_score", "trainee_pseudo_id"]

    def rows(self, findings, order):
        cells = [dict.fromkeys(self.order, "SENSITIVE")] * len(findings)
        result = reconcile(findings, read=len(findings), trailing=0)
        codes = [{"accepted": None, "duplicate_collapsed": "EX-DUP-IDENTICAL",
                  "quarantined_conflict": "EX-CONFLICT-QUARANTINE"}.get(fate, finding.reason)
                 for finding, fate in zip(findings, result.fates)]
        return diagnostic_rows(findings, result.fates, codes, cells, order), result

    def test_positions_follow_the_uploaded_header(self):
        missing = Finding("m", None, "missing_incomplete", "EX-MISSING-POST", "raw_score")
        findings = [Finding("a", "1"), missing, missing, Finding("c", "1"), Finding("c", "2"),
                    Finding(None, None, "rejected", "EX-NOT-ELIGIBLE", "trainee_pseudo_id"),
                    Finding(None, None, "rejected", "IMP-ROW-UNKNOWN-OCCURRENCE", "occasion")]
        rows, result = self.rows(findings, self.order)
        self.assertEqual(rows, [
            (2, 1, "raw_score", "EX-MISSING-POST", "missing_incomplete"),
            # Duplicates and conflicts concern the whole key, not one cell.
            (3, None, None, "EX-DUP-IDENTICAL", "duplicate_collapsed"),
            (4, None, None, "EX-CONFLICT-QUARANTINE", "quarantined_conflict"),
            (5, None, None, "EX-CONFLICT-QUARANTINE", "quarantined_conflict"),
            (6, 2, "trainee_pseudo_id", "EX-NOT-ELIGIBLE", "rejected"),
            # A column that was not uploaded has no position to report.
            (7, None, None, "IMP-ROW-UNKNOWN-OCCURRENCE", "rejected"),
        ])
        self.assertEqual(len(rows) + dict(result.counts)["accepted"], len(findings))
        self.assertNotIn("SENSITIVE", repr(rows))

    def test_unknown_header_order_reports_no_position(self):
        rows, _ = self.rows([Finding(None, None, "rejected", "EX-INVALID-RANGE", "raw_score")], None)
        self.assertEqual(rows, [(1, None, "raw_score", "EX-INVALID-RANGE", "rejected")])

    def test_header_absent_from_known_order_is_not_named(self):
        finding = Finding(None, None, "rejected", "EX-INVALID-RANGE", "raw_score")
        rows, _ = self.rows([finding], ["trainee_pseudo_id"])
        self.assertEqual(rows, [(1, None, None, "EX-INVALID-RANGE", "rejected")])

    def test_page_keeps_fields_and_filters(self):
        data = [dict(row_locator=n, column_position=1, permitted_header="raw_score",
                     reason_code="EX-INVALID-RANGE", fate=fate, severity="error")
                for n, fate in ((2, "rejected"), (10, "missing_incomplete"), (11, "rejected"))]
        first = page(data, "diagnostics", "fate=rejected&limit=1")
        self.assertEqual(first["data"], [data[0]])
        rest = page(data, "diagnostics", "fate=rejected&cursor=" + first["page"]["next_cursor"])
        self.assertEqual((rest["data"], rest["page"]["has_more"]), ([data[2]], False))


if __name__ == "__main__":
    unittest.main()
