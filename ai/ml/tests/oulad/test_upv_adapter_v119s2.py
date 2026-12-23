"""v1.19 stage 2: UPV adapter. SYNTHETIC rows only; no real learner data."""
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline" / "l2" / "upv"))
import upv_adapter as ad  # noqa: E402

HEADER = "dni_hash;tit_hash;asi_hash;anyo_ingreso;dedicacion;cred_mat_total;abandono_hash;pft_events_2021_9;resource_events_2021_9;pft_assignment_submissions_2021_9;n_wifi_days_2021_9;baja_fecha;matricula_activa"


def rows(lines):
    return list(ad.read_rows(io.BytesIO(("\n".join([HEADER] + lines) + "\n").encode("utf-8")), 2021, [9]))


class Parsing(unittest.TestCase):
    def test_decimal_comma_and_blanks(self):
        self.assertEqual(ad.number("12,5"), 12.5)
        self.assertIsNone(ad.number(""))
        self.assertIsNone(ad.number("NA"))
        self.assertIsNone(ad.number("x"))

    def test_only_declared_columns_are_read_so_outcome_proxies_cannot_leak(self):
        r = rows(["s1;t1;c1;2019;TC;60;B;4;1;;3;2022-01-01;1"])[0]
        self.assertNotIn("baja_fecha", r)
        self.assertNotIn("matricula_activa", r)
        with self.assertRaises(ad.Refused):
            ad.check_no_forbidden(["E-EVENTS", "R-matricula_activa"])


class Records(unittest.TestCase):
    def build(self, lines):
        return ad.student_records(rows(lines), 2021, [9])

    def test_one_record_per_student_and_year_and_the_label_polarity_is_explicit(self):
        recs, _ = self.build(["s1;t1;c1;2019;TC;60;A;10;2;;3;;", "s1;t1;c2;2019;TC;60;A;0;0;;3;;", "s2;t1;c1;2020;TP;30;B;5;1;;;;"])
        self.assertEqual(len(recs), 2)
        got = {r["learner"]: r for r in recs}
        self.assertEqual((got["s1"]["y"], got["s2"]["y"]), (1, 0))
        self.assertEqual(got["s2"]["f"]["S-PART-TIME"], 1.0)
        self.assertEqual(got["s1"]["f"]["S-YEARS-SINCE-ENROL"], 2.0)

    def test_a_course_without_lms_activity_for_anyone_is_unobserved_not_zero(self):
        lines = ["s%d;t1;dead;2019;TC;60;B;0;0;;;;" % i for i in range(20)] + ["s0;t1;live;2019;TC;60;B;7;1;;;;"] + ["s%d;t1;live;2019;TC;60;B;9;0;;;;" % i for i in range(1, 20)]
        recs, cov = self.build(lines)
        self.assertEqual(cov["dead"], 0.0)
        s0 = [r for r in recs if r["learner"] == "s0"][0]
        self.assertEqual(s0["f"]["E-EVENTS-SUM"], 7.0)  # the dead course does not dilute activity
        self.assertEqual(s0["f"]["E-ACTIVE-COURSE-SHARE"], 1.0)
        only_dead = self.build(["a;t1;dead;2019;TC;60;B;0;0;;;;", "b;t1;dead;2019;TC;60;B;0;0;;;;"])[0]
        self.assertEqual(only_dead[0]["state"], "NO_OBSERVABLE_COURSE")
        self.assertIsNone(only_dead[0]["f"]["E-EVENTS-SUM"])

    def test_missing_fields_stay_unknown(self):
        recs, _ = self.build(["s1;t1;c1;2019;TC;60;B;4;1;;;;"])
        self.assertIsNone(recs[0]["f"]["M-LMS-SUBMISSIONS"])
        self.assertIsNone(recs[0]["f"]["W-WIFI-DAYS"])

    def test_inconsistent_outcome_between_rows_is_refused(self):
        with self.assertRaises(ad.Refused):
            self.build(["s1;t1;c1;2019;TC;60;A;4;1;;;;", "s1;t1;c2;2019;TC;60;B;4;1;;;;"])


if __name__ == "__main__":
    unittest.main()
