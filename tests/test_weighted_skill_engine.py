"""SYNTHETIC weighted skill score and coverage: FR-112, BR-031, BR-032, AC-124."""
import copy
import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from json import dumps

from qisha.modules.m06.engine import aggregate
from qisha.modules.m06.provenance import (
    CalculationRun, mark_stale, project_current, reconcile, reproduce,
)
from test_s1_bl_027_provenance import snapshot

ENGINE = "S1-BL-026/4"
A, B = "11111111-1111-4111-8111-11111111111a", "11111111-1111-4111-8111-11111111111b"
AT = datetime(2030, 1, 2, tzinfo=timezone.utc)
BEFORE = AT - timedelta(1)
HALF = Fraction(1, 2)


def skill_map(weights=(("2", A), ("1", B)), threshold=80):
    return dumps({"coverage_threshold": threshold,
                  "items": [{"item_version_id": item, "weight": weight} for weight, item in weights]},
                 sort_keys=True, separators=(",", ":"))


def row(member, item, ratio, **changes):
    return {"member": member, "occasion": "post", "item": item, "ratio": ratio,
            "assessed_at": AT, "attempt_seq": 1, "status": "accepted", **changes}


def retake(member, item, ratio):
    return row(member, item, ratio, attempt_seq=2, assessed_at=AT + timedelta(1))


def cohort():
    """TC-M-039: p1 1/2,1; p2 1,1; p3 1/2,missing."""
    return [row("p1", A, HALF), row("p1", B, 1), row("p2", A, 1), row("p2", B, 1),
            row("p3", A, HALF), row("p3", B, None)]


def source(observations=None, content=None, **changes):
    value = snapshot()
    del value["bounds"], value["compatibility"]
    content = skill_map() if content is None else content
    value["versions"]["definitions"]["skill-maps"] = {
        "id": value["versions"]["definitions"]["skill-maps"]["id"],
        "sha256": hashlib.sha256(content.encode()).hexdigest()}
    value.update(engine_version=ENGINE, skill_map=content, eligible=["p1", "p2", "p3"],
                 observations=cohort() if observations is None else observations)
    value.update(changes)
    return value


def run(**changes):
    return CalculationRun.create(snapshot=source(**changes)).result


class WeightedSkillTests(unittest.TestCase):
    def test_tc_m_005_weighted_two_to_one(self):
        member = run(eligible=["p1"], observations=cohort()[:2])["member_scores"]["p1"]
        self.assertEqual(member, {"status": "OK", "coverage_pct": Fraction(100),
                                  "score": Fraction(200, 3), "gap_pp": Fraction(40, 3),
                                  "attained": False, "reason_code": None})

    def test_tc_m_006_missing_item_stays_in_the_coverage_denominator(self):
        for observations in ([row("p1", A, HALF), row("p1", B, None)], [row("p1", A, HALF)]):
            result = run(eligible=["p1"], observations=observations)
            self.assertEqual(result["member_scores"]["p1"], {
                "status": "INSUFFICIENT_EVIDENCE", "coverage_pct": Fraction(200, 3),
                "score": None, "gap_pp": None, "attained": None,
                "reason_code": "INSUFFICIENT_COVERAGE"})
            self.assertEqual((result["E"], result["V"], result["A"]), (1, 0, 0))
            self.assertIsNone(result["mean_gap_pp"])
            self.assertEqual(result["exclusions"], {"EX-SKILL-COVERAGE": 1})

    def test_tc_m_039_cohort_oracle(self):
        result = run()
        self.assertEqual(
            [result[k] for k in ("status", "E", "V", "A", "missing_or_insufficient")],
            ["OK", 3, 2, 1, 1])
        self.assertEqual(result["evidence_coverage_pct"], Fraction(200, 3))
        self.assertEqual(result["attainment_pct"], 50)
        self.assertEqual(result["mean_post_pct"], Fraction(250, 3))
        self.assertEqual(result["mean_gap_pp"], Fraction(20, 3))
        self.assertEqual(result["exclusions"], {"EX-SKILL-COVERAGE": 1})

    def test_paired_change_is_not_delivered_and_stays_unavailable(self):
        observations = cohort() + [row("p1", A, 0, occasion="pre"), row("p1", B, 0, occasion="pre")]
        result = run(observations=observations)
        for key in ("K", "sum_delta", "improvement_pp", "improvement_raw", "pair_coverage_pct"):
            self.assertIsNone(result[key], key)
        self.assertEqual(result["V"], 2)

    def test_zero_is_observed_and_missing_is_not_zero(self):
        zero = run(eligible=["p1"], observations=[row("p1", A, 0), row("p1", B, 0)])
        self.assertEqual(zero["member_scores"]["p1"]["score"], 0)
        self.assertEqual((zero["V"], zero["mean_post_pct"], zero["mean_gap_pp"]), (1, 0, 80))
        missing = run(eligible=["p1"], observations=[row("p1", A, None), row("p1", B, None)])
        self.assertEqual(missing["member_scores"]["p1"]["coverage_pct"], 0)
        self.assertIsNone(missing["member_scores"]["p1"]["score"])
        self.assertEqual((missing["V"], missing["mean_post_pct"]), (0, None))

    def test_no_valid_item_is_insufficient_at_threshold_zero(self):
        content = skill_map(threshold=0)
        result = run(content=content, eligible=["p1"], observations=[])
        self.assertIsNone(result["member_scores"]["p1"]["score"])
        self.assertEqual(result["member_scores"]["p1"]["reason_code"], "NO_VALID_ITEM")
        self.assertEqual(result["exclusions"], {"EX-MISSING-POST": 1})
        partial = run(content=content, eligible=["p1"], observations=[row("p1", B, 1)])
        self.assertEqual(partial["member_scores"]["p1"]["score"], 100)
        self.assertEqual(partial["member_scores"]["p1"]["coverage_pct"], Fraction(100, 3))

    def test_threshold_boundaries_use_exact_rationals(self):
        observations = [row("p1", A, 1)]
        content = skill_map((("4", A), ("1", B)), threshold=80)
        self.assertEqual(run(content=content, eligible=["p1"], observations=observations)["V"], 1)
        content = skill_map((("2", A), ("1", B)), threshold=66.67)
        self.assertEqual(run(content=content, eligible=["p1"], observations=observations)["V"], 0)
        content = skill_map((("1", A),), threshold=100)
        low = run(content=content, eligible=["p1"], target="80",
                  observations=[row("p1", A, Fraction(79995, 100000))])
        self.assertEqual((low["V"], low["A"]), (1, 0))

    def test_decimal_weights_are_exact(self):
        content = skill_map((("0.1", A), ("0.2", B)), threshold=100)
        result = run(content=content, eligible=["p1"], observations=[row("p1", A, 1), row("p1", B, HALF)])
        self.assertEqual(result["member_scores"]["p1"]["score"], Fraction(200, 3))

    def test_tc_m_035_unusable_map_is_insufficient_without_a_gap(self):
        for content in (skill_map((("0", A), ("1", B))), skill_map((("-1", A),)),
                        skill_map(()), skill_map((("1", A), ("1", A))),
                        skill_map(threshold=101), skill_map(threshold=-1),
                        skill_map(threshold=True), skill_map((("1e3", A),))):
            with self.subTest(content=content):
                result = run(content=content)
                self.assertEqual(result["status"], "NO_APPROVED_MAPPING")
                self.assertEqual((result["E"], result["V"], result["A"]), (3, 0, 0))
                self.assertEqual(result["member_scores"], {})
                self.assertIsNone(result["mean_gap_pp"])

    def test_tc_m_036_map_outside_the_approved_digest_is_refused(self):
        value = source()
        value["skill_map"] = skill_map((("1", A), ("100", B)))
        with self.assertRaisesRegex(ValueError, "approved_definition_mismatch"):
            CalculationRun.create(snapshot=value)
        for absent in (None, {}):
            value["skill_map"] = absent
            with self.assertRaises(ValueError):
                CalculationRun.create(snapshot=value)

    def test_no_approved_target_suppresses_every_score(self):
        result = run(target=None)
        self.assertEqual(result["status"], "NO_APPROVED_TARGET")
        self.assertEqual((result["V"], result["A"], result["mean_post_pct"]), (0, 0, None))
        self.assertEqual(result["exclusions"], {"EX-NO-TARGET": 1})
        self.assertIsNone(result["member_scores"]["p1"]["score"])

    def test_applicability_precedes_coverage(self):
        result = run(universal_applicability=False)
        self.assertEqual(result["exclusions"], {"EX-APPLICABILITY-MISSING": 3})
        self.assertEqual(result["V"], 0)
        result = run(applicability={"p3": False})
        self.assertEqual(result["exclusions"], {"EX-APPLICABILITY-INVALID": 1})
        self.assertIsNone(result["member_scores"]["p3"]["score"])

    def test_empty_roster_has_unavailable_coverage(self):
        result = run(eligible=[], observations=[])
        self.assertEqual((result["E"], result["V"], result["missing_or_insufficient"]), (0, 0, 0))
        self.assertIsNone(result["evidence_coverage_pct"])

    def test_an_out_of_range_item_is_excluded_alone(self):
        content = skill_map(threshold=60)
        for ratio in (Fraction(3, 2), -1):
            result = run(content=content, eligible=["p1"],
                         observations=[row("p1", A, HALF), row("p1", B, ratio)])
            self.assertEqual(result["member_scores"]["p1"]["score"], 50)
            self.assertEqual(result["member_scores"]["p1"]["coverage_pct"], Fraction(200, 3))
            self.assertEqual(result["exclusions"], {"EX-INVALID-RANGE": 1})
        nothing = run(eligible=["p1"], observations=[row("p1", A, 2), row("p1", B, -1)])
        self.assertEqual(nothing["member_scores"]["p1"]["reason_code"], "NO_VALID_ITEM")
        self.assertEqual(nothing["exclusions"], {"EX-INVALID-RANGE": 2, "EX-MISSING-POST": 1})

    def test_inexact_or_unauthorized_rows_are_refused(self):
        cases = (
            (row("p1", A, 0.5), TypeError, ""),
            (row("p1", A, "0.5"), TypeError, ""),
            (row("p1", A, True), TypeError, ""),
            (row("p1", A, 1, weight="100"), ValueError, "unauthorized_item_fields"),
            (row("p1", "unknown", 1), ValueError, "unmapped_item"),
            (row("p1", A, 1, attempt_seq=0), ValueError, "invalid_attempt"),
            (row("p1", A, 1, assessed_at=datetime(2030, 1, 2)), ValueError, "naive_manifest_timestamp"),
        )
        for observation, error, message in cases:
            with self.subTest(observation=observation), self.assertRaisesRegex(error, message):
                run(observations=[observation])

    def test_identical_duplicates_collapse(self):
        self.assertEqual(run(observations=cohort() + cohort()), run())

    def test_a_conflicting_key_quarantines_only_that_members_post_occasion(self):
        for conflict in (row("p1", A, 1), row("p1", A, HALF, assessed_at=AT + timedelta(1))):
            for extra in ([], [retake("p1", A, 1), retake("p1", B, 1)]):
                result = run(observations=cohort() + [conflict] + extra,
                             policy_approved_at=BEFORE)
                self.assertEqual(result["exclusions"],
                                 {"EX-CONFLICT-QUARANTINE": 1, "EX-SKILL-COVERAGE": 1})
                self.assertEqual((result["E"], result["V"], result["A"]), (3, 1, 1))
                self.assertIsNone(result["member_scores"]["p1"]["score"])

    def test_multiple_attempts_without_an_effective_policy_stay_closed(self):
        observations = cohort() + [retake("p1", A, 1), retake("p1", B, 1)]
        for approved in (None, AT + timedelta(days=30)):
            result = run(observations=observations, policy_approved_at=approved)
            self.assertEqual(result["exclusions"],
                             {"EX-NO-POLICY-MULTI-ATTEMPT": 1, "EX-SKILL-COVERAGE": 1})
            self.assertEqual((result["V"], result["A"]), (1, 1))
            self.assertEqual(result["member_scores"]["p1"]["reason_code"],
                             "ATTEMPT_POLICY_UNRESOLVED")

    def test_first_valid_selects_the_complete_earliest_attempt(self):
        for later in ([retake("p1", A, 1), retake("p1", B, 1)], [retake("p1", A, 1)]):
            result = run(observations=cohort() + later, policy_approved_at=BEFORE)
            self.assertEqual(result["member_scores"]["p1"]["score"], Fraction(200, 3))
            self.assertEqual((result["V"], result["A"]), (2, 1))
            self.assertEqual(result["exclusions"], {"EX-SKILL-COVERAGE": 1})

    def test_attempt_order_is_timestamp_before_sequence(self):
        observations = [row("p1", A, 1, attempt_seq=1, assessed_at=AT + timedelta(1)),
                        row("p1", B, 1, attempt_seq=1, assessed_at=AT + timedelta(1)),
                        row("p1", A, 0, attempt_seq=2), row("p1", B, 0, attempt_seq=2)]
        result = run(eligible=["p1"], observations=observations, policy_approved_at=BEFORE)
        self.assertEqual(result["member_scores"]["p1"]["score"], 0)

    def test_an_attempt_without_a_valid_item_is_skipped_and_recorded(self):
        observations = [row("p1", A, 2), row("p1", B, -1),
                        retake("p1", A, 1), retake("p1", B, 1)]
        for approved in (None, BEFORE):
            result = run(eligible=["p1"], observations=observations, policy_approved_at=approved)
            self.assertEqual(result["member_scores"]["p1"]["score"], 100)
            self.assertEqual(result["exclusions"], {"EX-INVALID-RANGE": 2})

    def test_an_ambiguous_attempt_closes_only_that_member(self):
        partial = [row("p1", A, 1), retake("p1", A, 1), retake("p1", B, 1)]
        partly_invalid = [row("p1", A, 2), row("p1", B, 1),
                          retake("p1", A, 1), retake("p1", B, 1)]
        overlapping = [row("p1", A, 1), row("p1", B, 1, assessed_at=AT + timedelta(2)),
                       retake("p1", A, 0), retake("p1", B, 0)]
        tied = [row("p1", A, 1), row("p1", B, 1),
                row("p1", A, 0, attempt_seq=2), row("p1", B, 0, attempt_seq=2)]
        for attempts, code, extra in (
                (partial, "EX-NO-POLICY-MULTI-ATTEMPT", {}),
                (partly_invalid, "EX-NO-POLICY-MULTI-ATTEMPT", {"EX-INVALID-RANGE": 1}),
                (overlapping, "EX-ATTEMPT-TIE-SUSPENDED", {}),
                (tied, "EX-ATTEMPT-TIE-SUSPENDED", {})):
            with self.subTest(code=code, attempts=attempts):
                result = run(observations=cohort()[2:] + attempts, policy_approved_at=BEFORE)
                self.assertIsNone(result["member_scores"]["p1"]["score"])
                self.assertEqual(result["member_scores"]["p2"]["score"], 100)
                self.assertEqual(result["exclusions"],
                                 {code: 1, "EX-SKILL-COVERAGE": 1, **extra})

    def test_equal_timestamps_with_equal_scores_are_not_a_tie(self):
        same = [row("p1", A, 1), row("p1", B, 1),
                row("p1", A, 1, attempt_seq=2), row("p1", B, 1, attempt_seq=2)]
        result = run(eligible=["p1"], observations=same, policy_approved_at=BEFORE)
        self.assertEqual(result["member_scores"]["p1"]["score"], 100)

    def test_a_member_without_post_evidence_is_missing_post(self):
        observations = cohort()[:2] + [row("p2", A, None), row("p2", B, None),
                                       row("p3", A, 1, occasion="pre")]
        for changes, expected in (
                ({}, {"EX-MISSING-POST": 2}),
                ({"universal_applicability": False},
                 {"EX-APPLICABILITY-MISSING": 1, "EX-MISSING-POST": 2}),
                ({"target": None}, {"EX-NO-TARGET": 1, "EX-MISSING-POST": 2})):
            with self.subTest(changes=changes):
                result = run(observations=observations, **changes)
                self.assertEqual(result["exclusions"], expected)

    def test_score_equal_to_target_is_attained(self):
        result = run(content=skill_map((("1", A),)), eligible=["p1"],
                     observations=[row("p1", A, Fraction(4, 5))])
        self.assertEqual(result["member_scores"]["p1"], {
            "status": "OK", "coverage_pct": 100, "score": 80, "gap_pp": 0, "attained": True,
            "reason_code": None})
        self.assertEqual((result["A"], result["attainment_pct"]), (1, 100))

    def test_pre_rows_never_abort_or_change_the_post_result(self):
        pre = [row("p1", A, 0, occasion="pre"), row("p1", A, 1, occasion="pre"),
               row("p2", "unknown", 1, occasion="pre"), row("p2", A, "bad", occasion="pre"),
               row("p3", A, 1, occasion="pre", attempt_seq=0)]
        self.assertEqual(run(observations=cohort() + pre), run())

    def test_pre_results_still_date_the_attempt_policy(self):
        observations = cohort() + [retake("p1", A, 1), retake("p1", B, 1),
                                   row("p2", A, 1, occasion="pre", assessed_at=BEFORE - timedelta(1))]
        result = run(observations=observations, policy_approved_at=BEFORE)
        self.assertEqual(result["exclusions"]["EX-NO-POLICY-MULTI-ATTEMPT"], 1)

    def test_successor_with_swapped_individual_attainment_needs_re_review(self):
        content = skill_map((("1", A),))
        first = CalculationRun.create(snapshot=source(
            content=content, observations=[row("p1", A, 1), row("p2", A, 0)]))
        second = CalculationRun.create(snapshot=source(
            content=content, observations=[row("p1", A, 0), row("p2", A, 1)]))
        dependent = {"run_id": first.id, "state": "approved"}
        mark_stale([first], [dependent], reason="source_corrected")
        self.assertTrue(reconcile(first, second, [dependent])["metrics_differ"])
        self.assertEqual(dependent["state"], "needs_re_review")

    def test_exponent_and_negative_zero_thresholds_are_numbers(self):
        for threshold in (1e-05, -0.0, 0.0, 1e2):
            content = skill_map((("1", A),), threshold=threshold)
            result = run(content=content, eligible=["p1"], observations=[row("p1", A, 1)])
            self.assertEqual((result["status"], result["V"]), ("OK", 1), content)
        for content in (skill_map(threshold="80"), skill_map(threshold=float("nan")),
                        skill_map(threshold=-1e-05),
                        skill_map(threshold=0).replace(":0,", ":1e-999999999,")):
            self.assertEqual(run(content=content)["status"], "NO_APPROVED_MAPPING", content)

    def test_not_eligible_and_unaccepted_rows_add_no_evidence(self):
        result = run(observations=cohort() + [row("x", A, 1), row("p3", B, 1, status="rejected")])
        self.assertEqual(result["exclusions"], {"EX-NOT-ELIGIBLE": 1, "EX-SKILL-COVERAGE": 1})

    def test_stored_run_reproduces_and_stays_unreleasable(self):
        original = CalculationRun.create(snapshot=source())
        stored = CalculationRun.from_storage(original.id, **original.storage_payload())
        self.assertTrue(reproduce(stored)["match"])
        reordered = source()
        reordered["observations"].reverse()
        self.assertEqual(CalculationRun.create(snapshot=reordered).input_manifest_sha256,
                         original.input_manifest_sha256)
        self.assertEqual(project_current(stored)["status"], "withheld")
        with self.assertRaisesRegex(ValueError, "INCOMPATIBLE_GROUPS"):
            aggregate([stored.result, copy.deepcopy(stored.result)])
        with self.assertRaisesRegex(ValueError, "INCOMPATIBLE_GROUPS"):
            aggregate([stored.result, CalculationRun.create(snapshot=snapshot()).result])

    def test_weighted_semantics_require_the_explicit_engine_version(self):
        for version in (None, "S1-BL-026/1", "S1-BL-026/2", "S1-BL-026/3"):
            value = source()
            if version is None:
                del value["engine_version"]
            else:
                value["engine_version"] = version
            with self.assertRaisesRegex(ValueError, "invalid_skill_map_contract"):
                CalculationRun.create(snapshot=value)
        value = source()
        del value["skill_map"]
        with self.assertRaisesRegex(ValueError, "invalid_skill_map_contract"):
            CalculationRun.create(snapshot=value)
        for extra in ({"bounds": ("0", "100")}, {"raw_unit": "seconds"}, {"compatibility": ("t",)}):
            with self.assertRaisesRegex(ValueError, "invalid_skill_map_contract"):
                CalculationRun.create(snapshot=source(**extra))


class HistoricalEngineTests(unittest.TestCase):
    def test_historical_manifests_and_results_are_byte_identical(self):
        result = "4b39471636afdc0ec286fb3f4b687bffa8dd5f71ee7db95386549c3cfbbb6052"
        for version, manifest in (
            ("S1-BL-026/1", "01340a1ba943a8015aa2d4a5ba0945ac78979f58ab3681398b61b77816e56a39"),
            ("S1-BL-026/2", "98e142f243b955e2d1718320e2420838513673bdcbdf97f33a491c6e3eaea08f"),
            ("S1-BL-026/3", "ea15d31467eabf42dfb69e5b38522eca5b0cda0d0676b26e8f7a522d20f32080"),
        ):
            payload = CalculationRun.create(
                snapshot={**snapshot(), "engine_version": version}).storage_payload()
            self.assertEqual(payload["manifest_sha256"], manifest, version)
            self.assertEqual(hashlib.sha256(payload["result_payload"].encode()).hexdigest(), result)

    def test_default_engine_is_unchanged(self):
        record = CalculationRun.create(snapshot=snapshot())
        self.assertIn('"S1-BL-026/3"', record.storage_payload()["snapshot_payload"])


if __name__ == "__main__":
    unittest.main()
