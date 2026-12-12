"""F05-08 exact arithmetic, transport and localization contract tests."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from qisha.modules.m00.contracts import ExactNumber
from qisha.modules.m15.numbers import (
    format_available_metric,
    format_exact,
    format_nonavailability,
    format_withheld,
    parse_number,
)


class ExactNumberTests(unittest.TestCase):
    def test_threshold_comparison_uses_exact_value(self):
        post = parse_number("79.995", decimal_sep=".")
        target = ExactNumber(80)
        self.assertLess(post, target)
        self.assertEqual(post.to_wire(), "15999/200")
        self.assertEqual(format_exact(post, "pct", "en")["display"], "80.00")
        self.assertEqual(format_exact(target - post, "pp", "en")["display"], "0.01")

    def test_reduced_rationals_and_exact_arithmetic(self):
        third = ExactNumber(2, 6)
        self.assertEqual(third.to_wire(), "1/3")
        self.assertEqual((-third).to_wire(), "-1/3")
        self.assertEqual((third + third).to_wire(), "2/3")
        self.assertEqual((ExactNumber(100) * third).to_wire(), "100/3")
        self.assertEqual((ExactNumber(200) / ExactNumber(3)).to_wire(), "200/3")
        self.assertEqual(ExactNumber(2, -6).to_wire(), "-1/3")
        self.assertEqual(ExactNumber(0, 3).to_wire(), "0")
        with self.assertRaises(ZeroDivisionError):
            ExactNumber(1, 0)

    def test_wire_form_is_strict_and_round_trips(self):
        for wire in ("200/3", "-3/2", "0", "80"):
            with self.subTest(wire=wire):
                self.assertEqual(ExactNumber.from_wire(wire).to_wire(), wire)

        for wire in ("2/6", "80/1", "0/3", "-0", "01", "+1", "1/0", "1/-2",
                     "0.5", "1/2\n", "١/٢"):
            with self.subTest(wire=wire), self.assertRaises(ValueError):
                ExactNumber.from_wire(wire)

    def test_numeric_coercions_do_not_accept_float_or_bool(self):
        for value in (0.5, True, 1):
            with self.subTest(value=value):
                with self.assertRaises(TypeError):
                    ExactNumber.from_wire(value)
                with self.assertRaises(TypeError):
                    parse_number(value, decimal_sep=".")
                if type(value) is not int:
                    with self.assertRaises(TypeError):
                        ExactNumber(value)
                    with self.assertRaises(TypeError):
                        ExactNumber(1, value)
                    with self.assertRaises(TypeError):
                        ExactNumber(1) + value

    def test_decimal_input_requires_declared_separator_where_ambiguous(self):
        cases = (
            ("+7,5", ",", "15/2"),
            ("-٧٫٥", None, "-15/2"),
            ("٨٠", None, "80"),
            ("0", None, "0"),
            ("-0.00", ".", "0"),
            ("1.234", ".", "617/500"),
        )
        for value, separator, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(parse_number(value, decimal_sep=separator).to_wire(), expected)

        for value, separator in (
            ("1.234", None), ("7,5", "."), ("1.234,5", ","), ("١٫٢.٣", "."),
            ("١٬٢٣٤", None), ("1e2", "."), ("1/2", "."), (" 5", None),
            ("NaN", None), ("5.", "."), ("7.5", "invalid"),
        ):
            with self.subTest(value=value, separator=separator), self.assertRaises(ValueError):
                parse_number(value, decimal_sep=separator)

        self.assertIsNone(parse_number(None))
        self.assertIsNone(parse_number(""))

    def test_display_rounds_half_away_from_zero_with_unsigned_zero(self):
        cases = (("200/3", "66.67"), ("-10/3", "-3.33"), ("1/8", "0.13"),
                 ("-1/8", "-0.13"), ("-1/1000", "0.00"), ("0", "0.00"))
        for wire, display in cases:
            with self.subTest(wire=wire):
                value = ExactNumber.from_wire(wire)
                self.assertEqual(format_exact(value, "pct", "en")["display"], display)
                self.assertEqual(value.to_wire(), wire)

    def test_arabic_and_english_share_the_exact_wire_value(self):
        value = ExactNumber(200, 3)
        en = format_exact(value, "pct", "en")
        ar = format_exact(value, "pct", "ar")
        self.assertEqual(en["display_text"], "66.67%")
        self.assertEqual(ar["display_text"], "٦٦٫٦٧٪")
        self.assertEqual(en["display"], ar["display"])
        self.assertEqual(json.dumps(en["exact"]).encode(), json.dumps(ar["exact"]).encode())
        self.assertEqual(format_exact(value, "pp", "en")["display_text"], "66.67 pp")
        self.assertEqual(format_exact(value, "pp", "ar")["display_text"], "٦٦٫٦٧ نقطة مئوية")

    def test_format_rejects_missing_values_and_unknown_display_options(self):
        with self.assertRaises(TypeError):
            format_exact(None, "pct", "en")
        with self.assertRaises(ValueError):
            format_exact(ExactNumber(0), "unknown", "en")
        with self.assertRaises(ValueError):
            format_exact(ExactNumber(0), "pct", "unknown")


class MetricPayloadTests(unittest.TestCase):
    def test_available_payload_changes_only_display_text_across_locales(self):
        value = parse_number("٧٩٫٩٩٥")
        english = format_available_metric(value, "pct", "en", denominator="V")
        arabic = format_available_metric(value, "pct", "ar", denominator="V")
        self.assertLess(value, ExactNumber(80))
        self.assertEqual(english, {
            "state": "available",
            "exact": "15999/200",
            "unit": "pct",
            "display": "80.00",
            "display_text": "80.00%",
            "denominator": "V",
        })
        self.assertEqual(arabic, {**english, "display_text": "٨٠٫٠٠٪"})
        gap = format_available_metric(ExactNumber(80) - value, "pp", "ar")
        self.assertEqual(gap["exact"], "1/200")
        self.assertEqual(gap["display"], "0.01")
        self.assertEqual(gap["display_text"], "٠٫٠١ نقطة مئوية")
        self.assertNotIn("denominator", gap)
        with self.assertRaises(ValueError):
            format_available_metric(value, "pct", "en", denominator="invalid")

    def test_functional_nonavailability_is_closed_and_distinct_from_zero(self):
        cases = {
            "unavailable": ("E_ZERO", "K_ZERO", "V_ZERO", "NO_APPROVED_TARGET",
                            "CALCULATION_FAILED"),
            "insufficient": ("NO_VALID_ITEM", "INSUFFICIENT_COVERAGE",
                             "NO_APPROVED_MAPPING", "ATTEMPT_POLICY_UNRESOLVED"),
            "blocked": ("UNSUPPORTED_MEASUREMENT_TYPE",),
        }
        for state, codes in cases.items():
            for code in codes:
                with self.subTest(code=code):
                    self.assertEqual(format_nonavailability(code), {
                        "state": state, "reason_code": code,
                    })
        for code in ("", "withheld", "invalid", None):
            with self.subTest(code=code), self.assertRaises(ValueError):
                format_nonavailability(code)

        zero = format_available_metric(ExactNumber(0), "pct", "en", denominator="E")
        self.assertEqual((zero["state"], zero["exact"], zero["display"]),
                         ("available", "0", "0.00"))

    def test_withheld_slot_has_only_its_state(self):
        self.assertEqual(json.dumps(format_withheld()), '{"state": "withheld"}')

    def test_decimal_input_supports_extended_digits_and_rejects_mixed_scripts(self):
        self.assertEqual(parse_number("-۷٫۵").to_wire(), "-15/2")
        self.assertEqual(parse_number("۱۲,۵", decimal_sep=",").to_wire(), "25/2")
        for value in ("7٫٥", "٧٫۵", "۸0", "1٢"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_number(value)
