"""SYNTHETIC L2 M11 disclosure Red tests for W04-06 §12 and W04-03 §13.3.1.

AC-142/220–224 and TP-028/160 are exercised at the projection boundary.
The proposed project_aggregate seam receives scoped candidate cells and prior
observable releases in memory. Grants, reads, and ledger persistence are outside
this suite. Cell keys and release records here are synthetic test inputs.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from qisha.modules import m11
from qisha.modules.m11.disclosure import _apply_count_proof, _read_cells
from qisha.modules.m00.contracts import ExactNumber
from qisha.modules.m15.numbers import format_available_metric, format_nonavailability


WITHHELD = {"state": "withheld"}


def people(start, stop):
    return tuple(f"l2-person-{number:02d}" for number in range(start, stop))


def count(contributors, *, fixed_slot=True, existence_proven=False, filter_id=None):
    return {
        "contributors": contributors,
        "value": ExactNumber(len(set(contributors))),
        "unit": "count",
        "fixed_slot": fixed_slot,
        "existence_proven": existence_proven,
        "filter_id": filter_id,
    }


class DisclosureProjectionTests(unittest.TestCase):
    def project(self, cells, *, additive_groups=None, prior_releases=(),
                threshold=5, locale="en"):
        project_aggregate = getattr(m11, "project_aggregate", None)
        self.assertTrue(callable(project_aggregate), "M11 project_aggregate is not implemented")
        return project_aggregate(
            cells,
            additive_groups={} if additive_groups is None else additive_groups,
            prior_releases=prior_releases,
            threshold=threshold,
            locale=locale,
        )

    def test_threshold_counts_distinct_contributors_and_releases_exactly_five(self):
        four = people(1, 5)
        projection = self.project({
            "four": count(four + four[:2]),
            "five": count(people(11, 16)),
        })

        self.assertEqual(projection, {
            "four": WITHHELD,
            "five": format_available_metric(ExactNumber(5), "count", "en"),
        })

    def test_threshold_below_five_is_rejected(self):
        with self.assertRaises(ValueError):
            self.project({"four": count(people(1, 5))}, threshold=4)

    def test_small_parent_withholds_all_known_children(self):
        projection = self.project(
            {
                "parent": count(people(1, 5)),
                "a": count(people(1, 3)),
                "b": count(people(3, 5)),
            },
            additive_groups={"parent": ("a", "b")},
        )

        self.assertEqual(projection, dict.fromkeys(("parent", "a", "b"), WITHHELD))

    def test_total_withholds_the_smallest_visible_sibling_on_a_stable_tie(self):
        cells = {
            "total": count(people(1, 15)),
            "tiny": count(people(1, 3)),
            "b": count(people(9, 15)),
            "a": count(people(3, 9)),
        }
        expected = {
            "total": format_available_metric(ExactNumber(14), "count", "en"),
            "tiny": WITHHELD,
            "a": WITHHELD,
            "b": format_available_metric(ExactNumber(6), "count", "en"),
        }

        self.assertEqual(self.project(cells, additive_groups={"total": ("tiny", "b", "a")}),
                         expected)
        self.assertEqual(
            self.project(dict(reversed(tuple(cells.items()))),
                         additive_groups={"total": ("a", "b", "tiny")}),
            expected,
        )

    def test_two_hidden_children_still_need_combined_support_of_five(self):
        projection = self.project(
            {
                "total": count(people(1, 16)),
                "a": count(people(1, 3)),
                "b": count(people(3, 5)),
                "c": count(people(5, 10)),
                "d": count(people(10, 16)),
            },
            additive_groups={"total": ("a", "b", "c", "d")},
        )

        self.assertEqual(projection, {
            "total": format_available_metric(ExactNumber(15), "count", "en"),
            "a": WITHHELD,
            "b": WITHHELD,
            "c": WITHHELD,
            "d": format_available_metric(ExactNumber(6), "count", "en"),
        })

    def test_overlapping_totals_propagate_complementary_suppression(self):
        projection = self.project(
            {
                "by_group": count(people(1, 13)),
                "by_period": count(people(4, 19)),
                "tiny": count(people(1, 4)),
                "shared": count(people(4, 13)),
                "other": count(people(13, 19)),
            },
            additive_groups={"by_period": ("shared", "other"), "by_group": ("tiny", "shared")},
        )

        self.assertEqual(projection, {
            "by_group": format_available_metric(ExactNumber(12), "count", "en"),
            "by_period": format_available_metric(ExactNumber(15), "count", "en"),
            "tiny": WITHHELD,
            "shared": WITHHELD,
            "other": WITHHELD,
        })

    def test_prior_observable_filter_prevents_one_person_differencing(self):
        earlier = {
            "eligible_count": count(people(1, 11), filter_id="approved-baseline-slice"),
        }
        published = self.project(earlier)
        self.assertEqual(published, {
            "eligible_count": format_available_metric(ExactNumber(10), "count", "en"),
        })

        current = {
            "eligible_count": count(people(1, 12), filter_id="approved-expanded-slice"),
            "unrelated_count": count(people(21, 27), filter_id="approved-disjoint-slice"),
        }
        projection = self.project(
            current, prior_releases=({"cells": earlier, "projection": published},),
        )

        self.assertEqual(projection, {
            "eligible_count": WITHHELD,
            "unrelated_count": format_available_metric(ExactNumber(6), "count", "en"),
        })

    def test_ratios_and_exact_means_do_not_reveal_hidden_cells_or_complements(self):
        cells = {
            "V": count(people(1, 13)),
            "A": count(people(1, 5)),
            "not_attained": count(people(5, 13)),
            "attainment_pct": {
                **count(people(1, 13)), "value": ExactNumber(100, 3), "unit": "pct",
                "denominator": "V", "dependencies": ("A", "V"),
            },
            "complement_pct": {
                **count(people(1, 13)), "value": ExactNumber(200, 3), "unit": "pct",
                "denominator": "V", "dependencies": ("not_attained", "V"),
            },
            "complement_mean": {
                **count(people(5, 13)), "value": ExactNumber(161, 2), "unit": "pct",
                "dependencies": ("not_attained",),
            },
            "independent_pct": {
                **count(people(21, 27)), "value": ExactNumber(250, 3), "unit": "pct",
            },
        }
        for locale, safe_display in (("en", "83.33%"), ("ar", "٨٣٫٣٣٪")):
            with self.subTest(locale=locale):
                self.assertEqual(
                    self.project(cells, additive_groups={"V": ("A", "not_attained")},
                                 locale=locale),
                    {
                        "V": format_available_metric(ExactNumber(12), "count", locale),
                        "A": WITHHELD,
                        "not_attained": WITHHELD,
                        "attainment_pct": WITHHELD,
                        "complement_pct": WITHHELD,
                        "complement_mean": WITHHELD,
                        "independent_pct": {
                            "state": "available", "exact": "250/3", "unit": "pct",
                            "display": "83.33", "display_text": safe_display,
                        },
                    },
                )

    def test_functional_reasons_cannot_disclose_protected_zero_denominators(self):
        for reason, protected in (
            ("E_ZERO", ("E", "K", "V", "A")),
            ("K_ZERO", ("K",)),
            ("V_ZERO", ("V", "A")),
            ("NO_APPROVED_TARGET", ("V", "A")),
        ):
            with self.subTest(reason=reason):
                cells = {key: count(()) for key in protected}
                known = {
                    "contributors": (), "reason_code": reason, "dependencies": protected,
                    "fixed_slot": True,
                }
                cells.update({
                    "known_metric": known,
                    "unproved_metric": {**known, "fixed_slot": False},
                    "safe_failure": {
                        "contributors": people(21, 27),
                        "reason_code": "CALCULATION_FAILED",
                        "fixed_slot": True,
                    },
                })

                self.assertEqual(self.project(cells), {
                    **dict.fromkeys(protected, WITHHELD),
                    "known_metric": WITHHELD,
                    "safe_failure": format_nonavailability("CALCULATION_FAILED"),
                })

    def test_unproved_dynamic_presence_is_indistinguishable_from_absence(self):
        base = {
            "fixed_small": count(people(1, 4)),
            "cleared_small": count(people(11, 14), fixed_slot=False, existence_proven=True),
        }
        expected = {"fixed_small": WITHHELD, "cleared_small": WITHHELD}
        self.assertEqual(self.project(base), expected)
        for contributors in (people(21, 24), people(21, 27)):
            with self.subTest(support=len(contributors)):
                self.assertEqual(
                    self.project({**base, "derived_category": count(contributors, fixed_slot=False)}),
                    expected,
                )

    def test_omitted_and_malformed_history_hold_known_slots_but_empty_history_can_publish(self):
        cells = {"known": count(people(1, 7)), "unknown": count(people(1, 7), fixed_slot=False)}
        self.assertEqual(m11.project_aggregate(cells), {"known": WITHHELD})
        for history in (None, {}, "", [None], [{"cells": cells, "projection": {}}]):
            with self.subTest(history=history):
                self.assertEqual(self.project(cells, prior_releases=history), {"known": WITHHELD})
        self.assertEqual(self.project(cells), {
            "known": format_available_metric(ExactNumber(6), "count", "en"),
        })

    def test_joint_history_detects_singleton_without_pairwise_small_differences(self):
        b, c, d, e = (people(index, index + 5) for index in (1, 11, 21, 31))
        rows = {"r1": count(b + c + ("l2-singleton",)), "r2": count(d + e),
                "r3": count(b + d), "r4": count(c + e)}
        # r1 + r2 - r3 - r4 isolates the singleton. Individual comparisons
        # have at least five people in every nonempty directional difference.
        for left in rows.values():
            for right in rows.values():
                delta = set(left["contributors"]) - set(right["contributors"])
                self.assertTrue(not delta or len(delta) >= 5)
        history = tuple({"cells": {key: cell}, "projection": self.project({key: cell}), "threshold": 5}
                        for key, cell in rows.items())
        unrelated = count(people(51, 57))
        self.assertEqual(self.project({"r2": rows["r2"], "unrelated": unrelated}, prior_releases=history), {
            "r2": WITHHELD, "unrelated": format_available_metric(ExactNumber(6), "count", "en"),
        })
        self.assertEqual(self.project(rows), dict.fromkeys(rows, WITHHELD))
        observed = [(frozenset(rows[key]["contributors"]), 5) for key in ("r1", "r3", "r4")]
        held = set()
        _apply_count_proof(_read_cells({"r2": rows["r2"]}, "en"), held, 5, observed, ())
        self.assertEqual(held, {"r2"})

    def test_history_preserves_safe_replay_and_holds_renamed_or_higher_floor_slices(self):
        before = {"slot": count(people(1, 7), filter_id="initial")}
        observed = self.project(before)
        release = {"cells": before, "projection": observed, "threshold": 5}
        self.assertEqual(self.project(before, prior_releases=[release, release]), observed)
        self.assertEqual(self.project(before, prior_releases=[{"cells": before, "projection": observed}]),
                         {"slot": WITHHELD})
        self.assertEqual(self.project({"renamed": before["slot"]}, prior_releases=[release]),
                         {"renamed": WITHHELD})
        self.assertEqual(self.project(before, prior_releases=[release], threshold=7), {"slot": WITHHELD})
        held_at_seven = {**release, "threshold": 7, "projection": {"slot": WITHHELD}}
        self.assertEqual(self.project(before, prior_releases=[held_at_seven]), {"slot": WITHHELD})
        self.assertEqual(self.project({"slot": {**before["slot"], "filter_id": "changed"}},
                                      prior_releases=[held_at_seven]), {"slot": WITHHELD})

    def test_count_proof_holds_proper_fragment_of_a_protected_count(self):
        fragment = people(1, 7)
        target = fragment + people(21, 27)
        history = [{"cells": {"old": count(target)}, "projection": {"old": WITHHELD}}]
        self.assertEqual(self.project({"fragment": count(fragment)}, prior_releases=history),
                         {"fragment": WITHHELD})

    def test_renamed_statistic_cannot_republish_a_withheld_population(self):
        metric = {**count(people(1, 7)), "unit": "raw", "value": ExactNumber(1, 3)}
        history = [{"cells": {"old": metric}, "projection": {"old": WITHHELD}, "threshold": 5}]
        self.assertEqual(self.project({"renamed": {**metric, "filter_id": "another-slice"}},
                                      prior_releases=history), {"renamed": WITHHELD})

    def test_unverified_pct_and_mean_cannot_add_an_equation_to_a_count(self):
        current = {"V": count(people(1, 7))}
        current["attainment"] = {**count(people(1, 7)), "unit": "pct", "value": ExactNumber(50, 3),
                                 "denominator": "V"}
        current["mean"] = {**count(people(1, 7)), "unit": "raw", "value": ExactNumber(1, 3)}
        self.assertEqual(self.project(current), {
            "V": format_available_metric(ExactNumber(6), "count", "en"),
            "attainment": WITHHELD, "mean": WITHHELD,
        })

    def test_exact_ratio_is_redundant_only_with_both_proven_counts(self):
        all_people = people(1, 13)
        ratio = {**count(all_people), "unit": "pct", "value": ExactNumber(125, 3),
                 "denominator": "V", "dependencies": ("A",)}
        cells = {"V": count(all_people), "A": count(people(1, 6)), "ratio": ratio}
        for locale in ("ar", "en"):
            with self.subTest(locale=locale):
                self.assertEqual(self.project(cells, locale=locale)["ratio"],
                                 format_available_metric(ExactNumber(125, 3), "pct", locale,
                                                         denominator="V"))
                self.assertEqual(self.project({**cells, "ratio": {**ratio, "value": ExactNumber(42)}},
                                              locale=locale)["ratio"], WITHHELD)
        for invalid_denominator in (count(people(21, 33)),
                                    {**count(all_people), "unit": "raw"}):
            self.assertEqual(self.project({**cells, "V": invalid_denominator})["ratio"], WITHHELD)

    def test_dependencies_fail_closed_for_cycles_and_unrelated_populations(self):
        common = count(people(1, 7))
        for parents in ({"a": ("a",)}, {"a": ("b",), "b": ("a",)},
                        {"a": ("absent",)}, {"a": ("unrelated",)}):
            with self.subTest(parents=parents):
                cells = {"a": common, "b": common, "dependent": {**common, "dependencies": ("a",)},
                         "unrelated": count(people(11, 17))}
                cells.update({key: {**common, "dependencies": deps} for key, deps in parents.items()})
                result = self.project(cells)
                self.assertEqual((result["a"], result["dependent"]), (WITHHELD, WITHHELD))
                self.assertEqual(result["unrelated"]["state"], "available")

    def test_catalogue_requires_the_actual_numerator_and_difference_populations(self):
        everyone = people(1, 16)
        eligible = {"E": count(everyone), "V": count(people(1, 11)),
                    "A": count(people(1, 6)), "impostor": count(people(1, 6))}
        attainment = {**count(people(1, 11)), "value": ExactNumber(50), "unit": "pct",
                      "denominator": "V", "dependencies": ("A",)}
        difference = {**count(people(11, 16)), "dependencies": ("E", "V")}
        result = self.project({**eligible, "attainment_pct": attainment, "missing_or_insufficient": difference})
        self.assertEqual(result["attainment_pct"]["exact"], "50")
        self.assertEqual(result["missing_or_insufficient"]["exact"], "5")
        actual = self.project({**eligible, "attainment_pct": {**attainment, "dependencies": ("impostor",)},
                               "mean_post_pct": attainment,
                               "missing_or_insufficient": {**count(people(6, 11)),
                                                           "dependencies": ("E", "V")}})
        self.assertEqual(actual["attainment_pct"], WITHHELD)
        self.assertEqual(actual["mean_post_pct"], WITHHELD)
        self.assertEqual(actual["missing_or_insufficient"], WITHHELD)

    def test_unsafe_reason_overlaps_protected_count_even_without_explicit_dependency(self):
        cells = {"tiny": count(people(1, 5)),
                 "failure": {"contributors": people(1, 7), "fixed_slot": True,
                             "reason_code": "CALCULATION_FAILED"}}
        for locale in ("ar", "en"):
            self.assertEqual(self.project(cells, locale=locale), dict.fromkeys(cells, WITHHELD))

    def test_malformed_evidence_is_rejected_and_duplicate_partition_is_held(self):
        base = count(people(1, 7))
        for cell in (None, {**base, "fixed_slot": 1}, {**base, "filter_id": []},
                     {**base, "dependencies": None}, {**base, "dependencies": "E"},
                     {**base, "contributors": ["a", "b", "c", "d", " d "]},
                     {**base, "contributors": ["a", "b", "c", "d", "e\u200b"]},
                     {**base, "contributors": None}):
            with self.subTest(cell=cell), self.assertRaises(ValueError):
                self.project({"slot": cell})
        cells = {"total": count(people(1, 13)), "a": base, "b": count(people(7, 13))}
        self.assertEqual(self.project(cells, additive_groups={"total": ("a", "b", "a")}),
                         dict.fromkeys(cells, WITHHELD))
        self.assertEqual(self.project(cells, additive_groups={"total": ("a", "absent")})["total"], WITHHELD)
