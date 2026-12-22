import unittest
from fractions import Fraction

from qisha.modules.m06.completion import (
    MeasurementError, aggregate_groups, attainment, coverage,
    raw_only_completion)


def bound_groups(groups):
    definitions = {kind: {"id": kind + "-1", "sha256": "a" * 64}
                   for kind in ("skills", "skill-maps", "instruments", "targets", "attempt-policies")}
    return [{**group, "program_id": "p", "skill_namespace": "skill-ns",
             "instrument_namespace": "instrument-ns", "instrument_code": "i",
             "measurement_type": "knowledge", "value_kind": "normalized",
             "bounds": (0, 100), "target": 80, "metric_code": "mean_post_pct",
             "definitions": definitions, "roster_state": "frozen",
             "roster_version_id": group["group_id"] + "-roster",
             "denominator_members": [group["group_id"] + str(n) for n in range(group["weight"])]}
            for group in groups]


class CompletionTests(unittest.TestCase):
    def test_coverage_exact(self):
        self.assertEqual(coverage(8, 6)["value"], Fraction(3, 4))
        self.assertEqual(coverage(0, 0)["state"], "unavailable")

    def test_attainment_exact_boundary(self):
        result = attainment(Fraction(79995, 1000), Fraction(80))
        self.assertFalse(result["met"])

    def test_weighted_aggregate_and_incompatible(self):
        groups = [{"value": 80, "weight": 5, "tenant_id": "t",
                   "cohort_id": "c", "skill_version": "s",
                   "target_version": "g", "skill_code": "sk",
                   "unit": "pct", "value_kind": "raw",
                   "group_id": "g1",
                   "instrument_version": "v1"},
                  {"value": 60, "weight": 15, "tenant_id": "t",
                   "cohort_id": "c", "skill_version": "s",
                   "target_version": "g", "skill_code": "sk",
                   "unit": "pct", "value_kind": "raw",
                   "group_id": "g2",
                   "instrument_version": "v1"}]
        groups = bound_groups(groups)
        self.assertEqual(aggregate_groups(groups, disclosure_proof=lambda scope: True)["value"],
                         Fraction(65))
        groups[1]["instrument_version"] = "v2"
        with self.assertRaises(MeasurementError):
            aggregate_groups(groups, disclosure_proof=lambda scope: True)

    def test_scope_refusals_and_withhold(self):
        base = {"value": 80, "weight": 5, "tenant_id": "t",
                "cohort_id": "c", "skill_version": "s",
                "target_version": "g", "skill_code": "sk",
                "unit": "pct", "value_kind": "raw",
                "group_id": "g1", "instrument_version": "v1"}
        base = bound_groups([base])[0]
        self.assertEqual(
            aggregate_groups([base])["state"], "withheld")
        foreign = dict(base, tenant_id="other", group_id="g2")
        with self.assertRaises(MeasurementError):
            aggregate_groups([base, foreign],
                             disclosure_proof=lambda s: True)
        with self.assertRaises(MeasurementError):
            aggregate_groups([base, dict(base)],
                             disclosure_proof=lambda s: True)

    def test_malformed_refused(self):
        from decimal import Decimal
        with self.assertRaises(MeasurementError):
            attainment(Decimal("Infinity"), 80)
        with self.assertRaises(MeasurementError):
            aggregate_groups([{"value": Decimal("NaN"),
                               "weight": 1}])

    def test_proof_mutation_cannot_change_value(self):
        base = {"value": 80, "weight": 5, "tenant_id": "t",
                "cohort_id": "c", "skill_version": "s",
                "target_version": "g", "skill_code": "sk",
                "unit": "pct", "value_kind": "raw",
                "group_id": "g1", "instrument_version": "v1"}
        base = bound_groups([base])[0]
        def proof(scope):
            base["value"] = 40
            return True
        result = aggregate_groups([base], disclosure_proof=proof)
        self.assertEqual(result["value"], Fraction(80))

    def test_normalized_range_rejects_above_100_and_inexact_types(self):
        from decimal import Decimal
        for score in (101, -1, 80.0, True, Decimal("80")):
            with self.subTest(score=score), self.assertRaises(MeasurementError):
                attainment(score, 80)

    def test_full_definition_and_program_compatibility_before_proof(self):
        from copy import deepcopy
        base = bound_groups([{"value": 80, "weight": 5, "tenant_id": "t",
                              "cohort_id": "c", "skill_version": "s",
                              "target_version": "g", "skill_code": "sk",
                              "unit": "pct", "group_id": "g1",
                              "instrument_version": "v1"}])[0]
        for key, value in (("program_id", "foreign"), ("instrument_code", "other"),
                           ("instrument_namespace", "other"), ("measurement_type", "observed_performance"),
                           ("bounds", (0, 200)), ("target", 90)):
            other = deepcopy(base)
            other.update(group_id="g2", denominator_members=["other"+str(n) for n in range(5)])
            other[key] = value
            with self.subTest(field=key), self.assertRaises(MeasurementError):
                aggregate_groups([base, other], disclosure_proof=lambda _: self.fail("proof before compatibility"))
        other = deepcopy(base)
        other.update(group_id="g2", denominator_members=["other"+str(n) for n in range(5)])
        other["definitions"]["instruments"]["sha256"] = "b" * 64
        with self.assertRaises(MeasurementError):
            aggregate_groups([base, other], disclosure_proof=lambda _: self.fail("proof before definition check"))

    def test_denominator_overlap_weight_and_frozen_roster(self):
        base = bound_groups([{"value": 80, "weight": 5, "tenant_id": "t",
                              "cohort_id": "c", "skill_version": "s",
                              "target_version": "g", "skill_code": "sk",
                              "unit": "pct", "group_id": "g1",
                              "instrument_version": "v1"}])[0]
        with self.assertRaises(MeasurementError):
            aggregate_groups([base, dict(base, group_id="g2")], disclosure_proof=lambda _: True)
        for change in ({"weight": 6}, {"roster_state": "draft"}, {"denominator_members": []}):
            with self.subTest(change=change), self.assertRaises(MeasurementError):
                aggregate_groups([dict(base, **change)], disclosure_proof=lambda _: True)

    def test_committed_engine_uses_exact_completion_and_preserves_raw_units(self):
        from qisha.modules.m06.engine import compute
        observations = [{"member": "p", "occasion": "pre", "score": "10", "status": "accepted"},
                        {"member": "p", "occasion": "post", "score": "30", "status": "accepted"}]
        result = compute(eligible=["p", "missing"], observations=observations,
                         target="20", universal_applicability=True)
        self.assertEqual((result["E"], result["K"], result["V"], result["A"]), (2, 1, 1, 1))
        self.assertEqual(result["pair_coverage_pct"], Fraction(50))
        self.assertEqual(result["evidence_coverage_pct"], Fraction(50))
        self.assertEqual(result["attainment_pct"], Fraction(100))
        raw = compute(eligible=["p"], observations=observations, bounds=None, raw_unit="points")
        self.assertEqual(raw["improvement_raw"], Fraction(20))
        self.assertIsNone(raw["improvement_pp"])
        self.assertIsNone(raw["attainment_pct"])
        self.assertEqual(raw["V"], 0)

    def test_raw_only(self):
        records = [{"kind": "raw", "completed": True},
                   {"kind": "raw", "completed": False},
                   {"kind": "derived", "completed": True}]
        self.assertEqual(raw_only_completion(records)["value"],
                         Fraction(1, 2))


if __name__ == "__main__":
    unittest.main()
