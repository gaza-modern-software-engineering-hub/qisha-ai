"""Arabic decimal separator in the exact engine, without disturbing stored runs."""
import copy
import hashlib
import unittest
from fractions import Fraction
from pathlib import Path

from qisha.modules.m06 import engine, provenance
from qisha.modules.m06.provenance import CalculationRun, reproduce
from qisha.modules.m15.numbers import parse_number
from tests.test_s1_bl_027_provenance import snapshot
from tests.test_s1_bl_027_raw_source_contract import raw_manifest

ARABIC_SEPARATOR = "\u066b"
THOUSANDS_SEPARATOR = "\u066c"
M06 = Path(engine.__file__).resolve().parent
# Handlers retained for stored runs. Their text is evidence, including the
# corrupted separator literal, so it is pinned rather than cleaned up.
RETAINED = {
    "engine_v1.py": "6af5010de7cec26effd2da5028b515cd41a32e4bf1131999ba4ef7c9c0de7658",
    "engine_v2.py": "4dbc73413ee918612fe0e8b37eaba0c277e66e55e1f33c0e0542974b97ea3572",
}


def corrupted_text(text):
    """Return non-ASCII tokens that are UTF-8 bytes decoded as a Windows code page."""
    found = []
    for token in "".join(c if ord(c) > 127 else " " for c in text).split(" "):
        for encoding in ("cp1256", "cp1252"):
            try:
                if token and token.encode(encoding).decode("utf-8") != token:
                    found.append(token)
                    break
            except UnicodeError:
                continue
    return found


class ArabicDecimalTests(unittest.TestCase):
    def scored(self, score, separator):
        source = snapshot(score)
        source["observations"][1]["separator"] = separator
        return source

    def test_import_and_engine_agree_on_every_accepted_decimal(self):
        for text, separator in (
            ("\u0667\u066b\u0665", "."), ("\u0667\u066b\u0665", ","),
            ("\u0667\u066b\u0665", ARABIC_SEPARATOR), ("7\u066b5", "."),
            ("\u06f7\u066b\u06f5", "."), ("\u0667.\u0665", "."), ("\u0667,\u0665", ","),
            ("-\u0667\u066b\u0665", "."), ("\u0667", ARABIC_SEPARATOR),
        ):
            with self.subTest(text=ascii(text), separator=ascii(separator)):
                imported = parse_number(text, decimal_sep=separator)
                self.assertEqual(engine._exact(text, separator=separator),
                                 Fraction(imported.numerator, imported.denominator))

    def test_unapproved_separators_are_still_rejected(self):
        for text, separator in (
            ("\u0661\u066c\u0662\u0663\u0664", "."), ("1\u066c234", THOUSANDS_SEPARATOR),
            ("7,5", "."), ("7.5", ","), ("7.5", ARABIC_SEPARATOR),
            ("1.234\u066b5", "."), ("7\u066b5\u066b1", "."), ("7\u06375", "."),
            ("7", "\u0637"),
        ):
            with self.subTest(text=ascii(text), separator=ascii(separator)), \
                    self.assertRaisesRegex(ValueError, "invalid_exact_decimal"):
                engine._exact(text, separator=separator)

    def test_new_run_measures_arabic_scores_and_reproduces(self):
        arabic = CalculationRun.create(
            snapshot=self.scored("\u0668\u0667\u066b\u0665", "."))
        western = CalculationRun.create(snapshot=self.scored("87.5", "."))
        self.assertEqual(arabic.result, western.result)
        self.assertEqual(arabic.result["improvement_pp"], Fraction(35, 2))
        stored = CalculationRun.from_storage(arabic.id, **arabic.storage_payload())
        self.assertTrue(reproduce(stored)["match"])


class RetainedEngineTests(unittest.TestCase):
    """Digests below were captured from the engines before version three existed."""

    def digests(self, source, version):
        row = CalculationRun.create(
            snapshot={**copy.deepcopy(source), "engine_version": version}).storage_payload()
        return row["manifest_sha256"], hashlib.sha256(row["result_payload"].encode()).hexdigest()

    def test_stored_runs_keep_their_manifest_and_result_digests(self):
        for version, source, expected in (
            ("S1-BL-026/1", snapshot(), (
                "01340a1ba943a8015aa2d4a5ba0945ac78979f58ab3681398b61b77816e56a39",
                "4b39471636afdc0ec286fb3f4b687bffa8dd5f71ee7db95386549c3cfbbb6052")),
            ("S1-BL-026/2", snapshot(), (
                "98e142f243b955e2d1718320e2420838513673bdcbdf97f33a491c6e3eaea08f",
                "4b39471636afdc0ec286fb3f4b687bffa8dd5f71ee7db95386549c3cfbbb6052")),
            ("S1-BL-026/2", raw_manifest(), (
                "27787d36259e4aaa4a02a079fa246189fac75d0b22e204dafbdff9792a146f7d",
                "2b6039a9e5fbc4ea593057c475c4059336f6ae956aa76acc92666326809b168d")),
        ):
            with self.subTest(version=version, raw=source["bounds"] is None):
                self.assertEqual(self.digests(source, version), expected)
                run = CalculationRun.create(snapshot={**source, "engine_version": version})
                stored = CalculationRun.from_storage(run.id, **run.storage_payload())
                self.assertTrue(reproduce(stored)["match"])

    def test_retained_versions_never_gain_the_new_separator(self):
        source = snapshot("\u0668\u0667\u066b\u0665")
        for version in ("S1-BL-026/1", "S1-BL-026/2"):
            with self.subTest(version=version), \
                    self.assertRaisesRegex(ValueError, "invalid_exact_decimal"):
                CalculationRun.create(snapshot={**source, "engine_version": version})

    def test_new_runs_use_the_corrected_engine_version(self):
        self.assertEqual(provenance._ENGINE_VERSION, "S1-BL-026/3")
        self.assertIs(provenance._ENGINE_HANDLERS["S1-BL-026/3"], engine.compute)
        self.assertEqual(set(provenance._ENGINE_HANDLERS),
                         {"S1-BL-026/1", "S1-BL-026/2", "S1-BL-026/3", "S1-BL-026/4"})

    def test_retained_handler_sources_are_frozen(self):
        for name, expected in RETAINED.items():
            with self.subTest(name=name):
                text = (M06 / name).read_text(encoding="utf-8")
                self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), expected)


class SourceEncodingTests(unittest.TestCase):
    def test_detector_recognizes_single_and_repeated_corruption(self):
        once = ARABIC_SEPARATOR.encode().decode("cp1256")
        for text in (once, once.encode().decode("cp1256"), "\u00d9\u00ab"):
            self.assertTrue(corrupted_text(f"[.,{text}]"))
        self.assertEqual(corrupted_text("\u0667\u066b\u0665 \u2014 \u063a\u064a\u0631"), [])

    def test_active_measurement_sources_have_no_corrupted_text(self):
        for path in sorted(M06.glob("*.py")):
            if path.name in RETAINED:
                continue
            with self.subTest(path=path.name):
                found = corrupted_text(path.read_text(encoding="utf-8"))
                self.assertEqual([ascii(token) for token in found], [])


if __name__ == "__main__":
    unittest.main()
