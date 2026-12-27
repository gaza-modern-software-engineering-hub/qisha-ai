"""The aggregate CSV of W04-03 section 8.8 (no database)."""
import csv
import io
import unittest

WITHHELD = {"state": "withheld"}
HEADER = ["group", "state", "E", "K", "V", "A", "pair_coverage_pct", "improvement_pp",
          "evidence_coverage_pct", "attainment_pct"]


def shown(exact, display, unit="pct"):
    return {"state": "available", "exact": exact, "unit": unit, "display": display}


def report(group="indicators", counts=None, **metrics):
    context = {"run_ref": "run-ref", "version_set": {"roster_version_id": "roster-ref"},
               "period": {"starts_at": "2030-01-01T00:00:00Z", "ends_at": "2030-02-01T00:00:00Z"},
               "source_refs": [{"kind": "approved_import_batch", "ref": "batch-ref"}], "result_status": "OK"}
    return {"state": "available", "id": "report-ref", "report_type": "cohort_summary",
            "scope": {"program_id": "program-ref", "cohort_id": "cohort-ref", "group_id": "group-ref"},
            "context": context, "generated_at": "2030-02-02T00:00:00Z",
            "rows": [{"state": "available", "section_ref": group, "context": context,
                      "denominators": counts or {name: {"state": "available", "n": n} for name, n in
                                                 (("E", 156), ("K", 142), ("V", 143), ("A", 83))},
                      "metrics": metrics or {
                          "improvement_pp": shown("64/5", "12.80", "pp"),
                          "pair_coverage_pct": shown("3550/39", "91.03"),
                          "evidence_coverage_pct": shown("275/3", "91.67"),
                          "attainment_pct": shown("8300/143", "58.04")}}]}


class ExportCsvTests(unittest.TestCase):
    def rows(self, payload):
        from qisha.modules.m11.export_csv import render_csv
        text = render_csv(payload).decode("utf-8")
        return text, list(csv.reader(io.StringIO(text)))

    def test_the_file_is_the_example_of_the_contract(self):
        text, rows = self.rows(report())
        self.assertEqual(rows, [["data_label", "SYNTHETIC L2"], HEADER, [
            "indicators", "available", "156", "142", "143", "83", "91.03", "12.80", "91.67", "58.04"]])
        self.assertEqual(text.splitlines()[0], '"data_label","SYNTHETIC L2"')
        self.assertEqual(text, "".join(
            ",".join('"%s"' % cell for cell in row) + "\n" for row in rows))

    def test_a_withheld_cell_carries_its_state_and_a_missing_slot_is_blank(self):
        counts = {**report()["rows"][0]["denominators"], "A": dict(WITHHELD)}
        _, rows = self.rows(report(counts=counts, improvement_pp=shown("-5/2", "-2.50", "pp"),
                                   attainment_pct=dict(WITHHELD)))
        # A negative number is a number: NFR-036 keeps it literal.
        self.assertEqual(rows[2], ["indicators", "available", "156", "142", "143", "withheld",
                                   "", "-2.50", "", "withheld"])

    def test_references_and_metrics_without_a_column_stay_out(self):
        text, rows = self.rows(report(mean_post_pct=shown("77", "77.00"),
                                      improvement_raw=shown("66", "66.00", "raw"),
                                      missing_or_insufficient={"state": "available", "n": 55}))
        for value in ("-ref", "2030", "77", "66", "55", "OK", "cohort_summary"):
            self.assertNotIn(value, text)
        self.assertEqual(len(rows), 3)

    def test_text_that_starts_a_formula_is_neutralized_in_both_languages(self):
        for text in ("=HYPERLINK(\"http://x\")", "+cmd", "-cmd", "@SUM(A1)", "\tx", "\rx",
                     "=مجموع(أ١)", "+مهارة", "-مهارة", "@مهارة", "  =1+1", "\u200f=مجموع(أ١)",
                     "\ufeff@x", "\u00a0+x", "-1+2", "+10 pp", "-1/3+cmd", "=5", "\uff1d1", "-٥"):
            with self.subTest(text):
                self.assertEqual(self.rows(report(group=text))[1][2][0], "'" + text)
        for text in ("مهارة SQL-02 — Query basics", "80%", "Mean = 5", "", "-2.50", "+10.00", "12.80"):
            with self.subTest(text):
                self.assertEqual(self.rows(report(group=text))[1][2][0], text)

    def test_a_cell_or_row_outside_the_report_shape_is_refused(self):
        broken = [report() for _ in range(7)]
        broken[0]["rows"].append(dict(WITHHELD))
        broken[1]["rows"][0]["metrics"]["attainment_pct"] = {"state": "withheld", "n": 3}
        broken[2]["rows"][0]["denominators"]["E"] = {"state": "available"}
        broken[3]["rows"][0]["metrics"]["attainment_pct"] = {"state": "available", "n": 15, "exact": "1"}
        broken[4]["state"] = "withheld"
        del broken[5]["rows"][0]["denominators"]["K"]
        broken[6]["rows"] = []
        for number, payload in enumerate([*broken, dict(WITHHELD)]):
            with self.subTest(number), self.assertRaises(ValueError):
                self.rows(payload)


if __name__ == "__main__":
    unittest.main()
