"""S1-BL-005: safe E/K/V/A aggregate results projection (REC5/REC6)."""
import copy
import unittest
from fractions import Fraction

from qisha.modules.m06.projection import project_metrics

RESULT = {"status": "OK", "E": 12, "K": 6, "V": 2, "A": 1,
          "improvement_pp": Fraction(10), "improvement_raw": None,
          "pair_coverage_pct": Fraction(50),
          "evidence_coverage_pct": Fraction(50, 3),
          "attainment_pct": Fraction(50), "mean_post_pct": Fraction(75),
          "mean_gap_pp": Fraction(5), "missing_or_insufficient": 10}
# Engine-consistent raw-only shape: V=A=0, pp None, raw carries value.
RAW_RESULT = {**RESULT, "status": "RAW_UNITS_ONLY", "V": 0, "A": 0,
              "improvement_pp": None, "improvement_raw": Fraction(3),
              "evidence_coverage_pct": None, "attainment_pct": None,
              "mean_post_pct": None, "mean_gap_pp": None}
# Engine-consistent no-target shape: V=A=0, pp improvement preserved.
NO_TARGET_RESULT = {**RESULT, "status": "NO_APPROVED_TARGET",
                    "V": 0, "A": 0, "evidence_coverage_pct": None,
                    "attainment_pct": None, "mean_post_pct": None,
                    "mean_gap_pp": None}


def assert_held(test, out):
    """REC6-M01: containing projection held, fixed withheld slots."""
    test.assertEqual(out["status"], "withheld")
    for cell in out["denominators"].values():
        test.assertEqual(cell, {"state": "withheld"})
    for metric in out["metrics"].values():
        test.assertEqual(metric, {"state": "withheld"})


class ProjectionTests(unittest.TestCase):
    def test_denominators_only_and_withheld_state_only(self):
        out = project_metrics(RESULT)
        self.assertEqual(out["denominators"]["E"],
                         {"n": 12, "state": "available"})
        self.assertEqual(out["denominators"]["V"], {"state": "withheld"})
        self.assertEqual(out["metrics"]["attainment_pct"],
                         {"state": "withheld"})
        self.assertEqual(out["metrics"]["improvement_pp"]["exact"], "10")
        self.assertEqual(out["metrics"]["improvement_pp"]["display"],
                         "10.00")
        self.assertEqual(out["metrics"]["improvement_pp"]["unit"], "pp")
        # No alternate denominator copies anywhere.
        self.assertNotIn("eligible", str(out))

    def test_unavailable_is_text_not_zero(self):
        # Engine-consistent unavailable: raw improvement under an OK
        # normalized run with every cell released.
        result = {**RESULT, "V": 10, "A": 8,
                  "pair_coverage_pct": Fraction(0)}
        out = project_metrics(result)
        self.assertEqual(out["metrics"]["improvement_raw"],
                         {"state": "unavailable", "unit": "raw"})

    def test_coverages_separate(self):
        out = project_metrics(RESULT)
        self.assertIn("pair_coverage_pct", out["metrics"])
        self.assertIn("evidence_coverage_pct", out["metrics"])

    def test_raw_units_only_holds_containing_projection(self):
        # Regression: raw-only forces V=A=0; releasing the status or
        # the raw improvement pattern would disclose both withheld
        # cells, so REC6-M01 holds the whole aggregate projection.
        out = project_metrics(RAW_RESULT)
        assert_held(self, out)
        self.assertNotIn("RAW_UNITS_ONLY", str(out))
        self.assertNotIn("exact", str(out))

    def test_no_approved_target_holds_containing_projection(self):
        out = project_metrics(NO_TARGET_RESULT)
        assert_held(self, out)
        self.assertNotIn("NO_APPROVED_TARGET", str(out))
        self.assertNotIn("exact", str(out))

    def test_held_projection_does_not_reconstruct_v_or_a(self):
        # The held output is identical for preimages with different
        # V/A, so neither cell can be reconstructed from status,
        # metrics, ratios, units, or related fields.
        held = [project_metrics(RAW_RESULT),
                project_metrics(NO_TARGET_RESULT),
                project_metrics({**RESULT, "status": "K_ZERO",
                                 "K": 0, "V": 3, "A": 1}),
                project_metrics({**RESULT, "status": "A_ZERO",
                                 "V": 6, "A": 0}),
                project_metrics({**RESULT, "status": "UNKNOWN"})]
        for out in held[1:]:
            self.assertEqual(out, held[0])

    def test_unknown_or_zero_status_never_passes_through_ungated(self):
        for status, extra in (("A_ZERO", {"V": 6, "A": 0}),
                              ("SOMETHING_ELSE", {}), (None, {})):
            out = project_metrics({**RESULT, "status": status, **extra})
            assert_held(self, out)

    def test_status_encoding_second_withheld_cell_holds(self):
        # Regression: gating only one implicated cell let a released
        # status encode a second withheld cell as exactly zero.
        shapes = [
            {**RAW_RESULT, "V": 6},                    # A withheld
            {**NO_TARGET_RESULT, "V": 6},              # A withheld
            {**RESULT, "status": "V_ZERO", "V": 6, "A": 0},
            {**RESULT, "status": "E_ZERO", "K": 0, "V": 0, "A": 0},
            # Raw pattern under an OK label, A withheld.
            {**RESULT, "V": 6, "A": 0,
             "improvement_raw": Fraction(3)},
            # pp unavailable despite released K signals raw-only.
            {**RESULT, "improvement_pp": None},
            # Mean post/gap unavailable despite released V implies
            # V=0 in the engine, hence withheld A is exactly zero.
            {**RESULT, "V": 10, "A": 0, "mean_post_pct": None},
            {**RESULT, "V": 10, "A": 0, "mean_gap_pp": None},
        ]
        for result in shapes:
            assert_held(self, project_metrics(result))

    def test_internal_values_preserved_and_result_not_mutated(self):
        # Holding is projection-level only: engine values stay exact
        # and available to separately authorized (own-access) paths.
        for result in (RAW_RESULT, NO_TARGET_RESULT):
            before = copy.deepcopy(result)
            project_metrics(result)
            self.assertEqual(result, before)
        self.assertEqual(RAW_RESULT["improvement_raw"], Fraction(3))
        self.assertEqual(NO_TARGET_RESULT["improvement_pp"],
                         Fraction(10))

    def test_no_over_withholding_for_proved_safe_release(self):
        # OK context with every cell at/above the floor releases in
        # full; OK with V/A withheld still releases E/K/improvement
        # (canonical REC5-M01 example shape).
        full = {**RESULT, "V": 10, "A": 8,
                "evidence_coverage_pct": Fraction(250, 3),
                "attainment_pct": Fraction(80)}
        out = project_metrics(full)
        self.assertEqual(out["status"], "OK")
        self.assertEqual(out["denominators"]["V"],
                         {"n": 10, "state": "available"})
        self.assertEqual(out["metrics"]["attainment_pct"]["exact"],
                         "80")
        out = project_metrics(RESULT)
        self.assertEqual(out["status"], "OK")
        self.assertEqual(out["metrics"]["improvement_pp"]["state"],
                         "available")
        self.assertEqual(out["denominators"]["K"],
                         {"n": 6, "state": "available"})

    def test_negative_display_rounds_half_up_away_from_zero(self):
        # Regression: -1.005 must display -1.01 (sign-aware half-up),
        # not -1.00; sub-half negatives keep magnitude, no "-0.00".
        cases = [(Fraction(-201, 200), "-1.01"),
                 (Fraction(-251, 250), "-1.00"),
                 (Fraction(-1, 250), "0.00"),
                 (Fraction(201, 200), "1.01")]
        for value, display in cases:
            out = project_metrics({**RESULT, "improvement_pp": value})
            self.assertEqual(
                out["metrics"]["improvement_pp"]["display"], display,
                f"{value} -> {display}")

    def test_ar_en_parity(self):
        ar = project_metrics(RESULT, language="ar")
        en = project_metrics(RESULT, language="en")
        self.assertEqual(ar["metrics"], en["metrics"])
        self.assertEqual(ar["denominators"], en["denominators"])
        self.assertNotEqual(ar["labels"], en["labels"])
        # Held projections keep AR/EN numeric parity too.
        self.assertEqual(
            project_metrics(RAW_RESULT, language="ar")["metrics"],
            project_metrics(RAW_RESULT)["metrics"])
