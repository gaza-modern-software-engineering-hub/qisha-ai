"""The aggregate CSV rendering (no database)."""
import csv
import io
import unittest

WITHHELD = {"state": "withheld"}


def report(**metrics):
    context = {"run_ref": "run", "version_set": {"roster_version_id": "roster"},
               "period": {"starts_at": "2030-01-01T00:00:00Z", "ends_at": "2030-02-01T00:00:00Z"},
               "source_refs": [{"kind": "approved_import_batch", "ref": "batch"}], "result_status": "OK"}
    return {"state": "available", "id": "report", "report_type": "cohort_summary",
            "scope": {"program_id": "p", "cohort_id": "c", "group_id": "g"},
            "context": context, "generated_at": "2030-02-02T00:00:00Z",
            "rows": [{"state": "available", "section_ref": "indicators", "context": context,
                      "denominators": {"E": {"state": "available", "n": 15}, "K": dict(WITHHELD),
                                       "V": {"state": "available", "n": 10}, "A": dict(WITHHELD)},
                      "metrics": metrics or {"attainment_pct": dict(WITHHELD)}}]}


class ExportCsvTests(unittest.TestCase):
    def rows(self, payload, locale="en"):
        from qisha.modules.m11.export_csv import render_csv
        text = render_csv(payload, locale).decode("utf-8")
        return text, list(csv.reader(io.StringIO(text)))

    def test_label_comes_first_and_every_report_value_appears_once(self):
        text, rows = self.rows(report(improvement_pp={
            "state": "available", "exact": "-5/2", "unit": "pp", "display": "-2.50"}))
        self.assertTrue(text.startswith("data_label,SYNTHETIC L2\n"))
        self.assertEqual(rows[1], ["section", "field", "state", "value", "display", "unit", "label"])
        self.assertEqual(rows[2:], [
            ["report", "id", "available", "report", "", "", ""],
            ["report", "report_type", "available", "cohort_summary", "", "", ""],
            ["report", "generated_at", "available", "2030-02-02T00:00:00Z", "", "", ""],
            ["scope", "program_id", "available", "p", "", "", ""],
            ["scope", "cohort_id", "available", "c", "", "", ""],
            ["scope", "group_id", "available", "g", "", "", ""],
            ["context", "run_ref", "available", "run", "", "", ""],
            ["context", "result_status", "available", "OK", "", "", ""],
            ["context", "starts_at", "available", "2030-01-01T00:00:00Z", "", "", ""],
            ["context", "ends_at", "available", "2030-02-01T00:00:00Z", "", "", ""],
            ["context", "roster_version_id", "available", "roster", "", "", ""],
            ["context", "approved_import_batch", "available", "batch", "", "", ""],
            ["indicators", "E", "available", "15", "", "", ""],
            ["indicators", "K", "withheld", "", "", "", "Suppressed for privacy"],
            ["indicators", "V", "available", "10", "", "", ""],
            ["indicators", "A", "withheld", "", "", "", "Suppressed for privacy"],
            # A negative number is a number: NFR-036 keeps it literal.
            ["indicators", "improvement_pp", "available", "-5/2", "-2.50", "pp", "pp"]])

    def test_withheld_keeps_its_arabic_label_and_no_value(self):
        _, rows = self.rows(report(), "ar")
        self.assertEqual(rows[-1], ["indicators", "attainment_pct", "withheld", "", "", "",
                                    "محجوب لحماية الخصوصية"])

    def test_text_that_starts_a_formula_is_neutralized_in_both_languages(self):
        from qisha.modules.m11.export_csv import neutralize
        for text in ("=HYPERLINK(\"http://x\")", "+cmd", "-cmd", "@SUM(A1)", "\tx", "\rx",
                     "=مجموع(أ١)", "+مهارة", "-مهارة", "@مهارة", "  =1+1", "\u200f=مجموع(أ١)",
                     "\ufeff@x", "\u00a0+x", "-1+2", "+10 pp", "-1/3+cmd", "=5", "\uff1d1", "-٥"):
            with self.subTest(text):
                self.assertEqual(neutralize(text), "'" + text)
        for text in ("مهارة SQL-02 — Query basics", "80%", "Mean = 5", "", "-2.50", "-5/2", "+10.00", "12.80"):
            with self.subTest(text):
                self.assertEqual(neutralize(text), text)

    def test_a_formula_in_any_text_cell_is_neutralized(self):
        payload = report()
        payload["context"]["version_set"]["=مجموع(أ١)"] = "@SUM(A1)"
        _, rows = self.rows(payload)
        self.assertIn(["context", "'=مجموع(أ١)", "available", "'@SUM(A1)", "", "", ""], rows)

    def test_anything_outside_the_report_shape_is_refused(self):
        available = {"state": "available", "n": 15}
        broken = [report() for _ in range(9)]
        broken[0]["decision_traces"] = []
        broken[1]["rows"].append(dict(WITHHELD))
        broken[2]["rows"][0]["metrics"]["attainment_pct"] = {"state": "withheld", "n": 3}
        broken[3]["rows"][0]["denominators"]["E"] = {"state": "available"}
        broken[4]["rows"][0]["context"] = {**broken[4]["context"], "run_ref": "other"}
        broken[5]["context"]["trainees"] = ["one"]
        broken[6]["rows"][0]["trainee_id"] = "one"
        broken[7]["rows"][0]["metrics"]["attainment_pct"] = {**available, "exact": "1"}
        broken[8]["state"] = "withheld"
        for number, payload in enumerate([*broken, dict(WITHHELD)]):
            with self.subTest(number), self.assertRaises(ValueError):
                self.rows(payload)


if __name__ == "__main__":
    unittest.main()
