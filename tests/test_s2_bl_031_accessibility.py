"""S2-BL-031 accessibility/bidi/number verification (backend)."""
import unittest

from qisha.modules.m15.accessibility import (
    bidi_segments, journey_matrix, status_presentation)
from qisha.modules.m15.catalog import STATUSES
from qisha.modules.m15.numbers import parse_number


class AccessibilityTests(unittest.TestCase):
    def test_status_never_color_only(self):
        for status in STATUSES:
            for locale in ("ar", "en"):
                view = status_presentation(status, locale)
                self.assertFalse(view["color_only"])
                self.assertTrue(view["indicator"])
                self.assertEqual(view["aria_label"], view["label"])

    def test_bidi_isolation(self):
        segments = bidi_segments("مهارة SQL-02 بلغت 80% و+10 pp")
        isolated = [s["text"] for s in segments if s["isolate"]]
        self.assertIn("SQL-02", isolated)
        self.assertTrue(any("80" in t for t in isolated))
        self.assertTrue(any("10" in t for t in isolated))

    def test_number_parsing_ac268_316(self):
        self.assertEqual(parse_number("٨٠"), parse_number("80"))
        self.assertEqual(parse_number("٧٫٥"), parse_number("7.5", decimal_sep="."))
        self.assertEqual(parse_number("-12.5", decimal_sep=".").numerator, -25)
        for ambiguous in ("7,5", "1.234"):
            with self.assertRaises(ValueError):
                parse_number(ambiguous)
        self.assertEqual(parse_number("7,5", decimal_sep=","), parse_number("٧٫٥"))

    def test_matrix_honest_not_run(self):
        matrix = journey_matrix()
        self.assertEqual(len(matrix), 8)
        for locales in matrix.values():
            for checks in locales.values():
                self.assertTrue(
                    all(v == "NOT RUN" for v in checks.values()))


    def test_bidi_spec_examples(self):
        for text in ("P-01O5", "2026-A", "2026-12-21", "1,234.56%"):
            segments = bidi_segments(f"قيمة {text} هنا")
            self.assertIn(text, [s["text"] for s in segments
                                 if s["isolate"]])

if __name__ == "__main__":
    unittest.main()
