import unittest
from fractions import Fraction

from qisha.modules.m06.completion import (
    MeasurementError, aggregate_groups, attainment, coverage,
    raw_only_completion)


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
        def proof(scope):
            base["value"] = 40
            return True
        result = aggregate_groups([base], disclosure_proof=proof)
        self.assertEqual(result["value"], Fraction(80))

    def test_raw_only(self):
        records = [{"kind": "raw", "completed": True},
                   {"kind": "raw", "completed": False},
                   {"kind": "derived", "completed": True}]
        self.assertEqual(raw_only_completion(records)["value"],
                         Fraction(1, 2))


if __name__ == "__main__":
    unittest.main()
