"""v1.14: format facts of the official UCI 349 release, reproduced with synthetic values (no real data)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "pipeline" / "l2" / "oulad"))
import adapter as ad  # noqa: E402

ROWS = {
    "studentInfo": ["AAA,2013J,1,M,R,E,?,0-35,0,60,N,Pass"],
    "courses": ["AAA,2013J,268"],
    "studentRegistration": ["AAA,2013J,1,-10,?"],
    "assessments": ["AAA,2013J,7,TMA,?,10"],
    "studentAssessment": ["7,1,18,0,?"],
    "studentVle": ["AAA,2013J,1,5,3,2"],
    "vle": ["5,AAA,2013J,resource,?,?"],
}


class OfficialReleaseFormat(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        for t, (cols, _types) in ad.TABLES.items():
            head = ["module_presentation_length" if (t == "courses" and c == "length") else c for c in cols]
            (self.d / (t + ".csv")).write_text("\n".join([",".join(head)] + ROWS[t]) + "\n", encoding="utf-8", newline="\n")

    def test_question_mark_is_missing_and_course_length_header_is_accepted(self):
        for stream in (False, True):
            tables, manifest, issues = ad.load_tables(self.d, stream_vle=stream)
            self.assertEqual(manifest["tables"], 7)
            self.assertEqual(tables["courses"][0]["length"], 268)
            self.assertIsNone(tables["studentRegistration"][0]["date_unregistration"])
            self.assertIsNone(tables["studentInfo"][0]["imd_band"])
            self.assertIsNone(tables["studentAssessment"][0]["score"])
            self.assertEqual([k for k in issues if k.startswith("bad_")], [])
            self.assertEqual(issues["missing:vle.week_from"], 1)

    def test_the_alias_applies_to_courses_only(self):
        p = self.d / "vle.csv"
        p.write_text(p.read_text(encoding="utf-8").replace("week_to", "module_presentation_length", 1), encoding="utf-8", newline="\n")
        with self.assertRaises(ad.Refused):
            ad.load_tables(self.d)


if __name__ == "__main__":
    unittest.main()
