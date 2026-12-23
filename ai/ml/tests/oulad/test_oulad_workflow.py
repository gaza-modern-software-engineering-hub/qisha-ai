"""v1.6 OULAD adapter and execution workflow on SYNTHETIC fixtures (no real data, no training)."""
import copy
import csv
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FULL, SUPPORT, ad, ms, run, season, synthetic, tmpdir, wf  # noqa: E402


class Tables(unittest.TestCase):
    def test_seven_documented_tables_load_with_manifest(self):
        d = synthetic(self)
        tables, man, issues = ad.load_tables(d / "data")
        self.assertEqual(set(tables), set(ad.TABLES))
        self.assertEqual(man["tables"], 7)
        self.assertTrue(all(len(f["sha256"]) == 64 for f in man["files"]))
        self.assertEqual(man, ad.load_tables(d / "data")[1])  # deterministic
        self.assertFalse([k for k in issues if k.startswith(("bad_type", "row_width"))])

    def test_missing_extra_or_renamed_files_and_headers_are_refused(self):
        d = synthetic(self)
        (d / "data" / "vle.csv").rename(d / "data" / "vle2.csv")
        with self.assertRaises(ad.Refused):
            ad.load_tables(d / "data")
        d = synthetic(self)
        p = d / "data" / "courses.csv"
        p.write_text(p.read_text(encoding="utf-8").replace("length", "len", 1), encoding="utf-8")
        with self.assertRaises(ad.Refused):
            ad.load_tables(d / "data")
        d = synthetic(self)
        (d / "data" / "notes.txt").write_text("x")
        with self.assertRaises(ad.Refused):
            ad.load_tables(d / "data")

    def test_bad_types_are_counted_without_values_and_block(self):
        T = ms.build()
        T["studentVle"][0][4] = "abc"
        d = synthetic(self, T)
        tables, man, issues = ad.load_tables(d / "data")
        self.assertEqual(issues["bad_type:studentVle.date"], 1)
        rep = ad.integrity(tables, issues)
        self.assertIn("bad_type:studentVle.date", rep["blocking"])
        self.assertNotIn("abc", json.dumps(rep))

    def test_composite_key_duplicates_orphans_and_consistency(self):
        T = ms.build()
        T["studentRegistration"].append(list(T["studentRegistration"][0][:4]) + ["50"])  # same composite key, different content
        T["studentVle"].append(list(T["studentVle"][0]))  # identical replay
        T["studentInfo"].append(["ZZZ", "2013B", "1", "M", "R", "A", "0-10%", "0-35", "0", "60", "N", "Pass"])  # orphan course
        T["studentAssessment"].append(["1", "1", "3", "0", "50"])  # orphan assessment
        d = synthetic(self, T)
        tables, man, issues = ad.load_tables(d / "data")
        rep = ad.integrity(tables, issues)
        self.assertEqual(rep["duplicates"]["studentRegistration"]["conflicting"], 1)
        self.assertEqual(rep["duplicates"]["studentVle"]["identical"], 1)
        self.assertGreaterEqual(rep["orphans"]["studentInfo_course"], 1)
        self.assertGreaterEqual(rep["orphans"]["studentAssessment_assessment"], 1)
        self.assertIn("duplicate_conflict:studentRegistration", rep["blocking"])
        self.assertTrue(any(x.startswith("orphan:") for x in rep["blocking"]))
        self.assertNotIn("duplicate_conflict:studentVle", rep["blocking"])  # identical replay is advisory only

    def test_missing_values_are_counted_not_zero(self):
        d = synthetic(self)
        tables, man, issues = ad.load_tables(d / "data")
        self.assertTrue(any(k.startswith("missing:studentVle.sum_click") for k in issues))
        self.assertTrue(any(k.startswith("missing:studentRegistration.date_unregistration") for k in issues))  # completers: empty by documentation

    def test_withdrawal_field_consistency_is_reported(self):
        T = ms.build()
        T["studentInfo"][0][-1] = "Withdrawn" if T["studentInfo"][0][-1] != "Withdrawn" else "Pass"
        tables, man, issues = ad.load_tables(synthetic(self, T) / "data")
        rep = ad.integrity(tables, issues)
        self.assertTrue(rep["advisory"])


class Policy(unittest.TestCase):
    def test_default_policy_assumes_nothing_and_everything_stays_unknown(self):
        d = synthetic(self)
        tables, _, _ = ad.load_tables(d / "data")
        events, contexts, stats = ad.build_events(tables, ad.policy())
        self.assertTrue(all(e["available_time"] is None for e in events))
        self.assertTrue(all(c["clock_verified"] is False and c["label_available_day"] is None for c in contexts.values()))

    def test_policy_is_explicit_and_tamper_evident(self):
        p = ad.policy(**FULL)
        self.assertEqual(ad.policy(**FULL)["policy_sha256"], p["policy_sha256"])
        tables, _, _ = ad.load_tables(synthetic(self) / "data")
        with self.assertRaises(ad.Refused):
            ad.build_events(tables, dict(p, availability_lag_days=9))
        with self.assertRaises(ad.Refused):
            ad.policy(availability_lag_days=-1)
        with self.assertRaises(ad.Refused):
            ad.policy(final_result_ok=True)

    def test_reporting_delay_sensitivity_shifts_availability_not_event_time(self):
        tables, _, _ = ad.load_tables(synthetic(self) / "data")
        e0, _, _ = ad.build_events(tables, ad.policy(**FULL))
        e7, _, _ = ad.build_events(tables, ad.policy(**dict(FULL, availability_lag_days=7)))
        self.assertEqual([e["event_time"] for e in e0], [e["event_time"] for e in e7])
        pairs = [(a, b) for a, b in zip(e0, e7) if a["available_time"] is not None]
        self.assertTrue(pairs and all(b["available_time"] - a["available_time"] == 7 for a, b in pairs))

    def test_final_result_and_scores_never_enter_events(self):
        tables, _, _ = ad.load_tables(synthetic(self) / "data")
        events, contexts, _ = ad.build_events(tables, ad.policy(**FULL))
        text = json.dumps(events) + json.dumps(contexts)
        for forbidden in ("final_result", "Withdrawal", "Distinction", "score"):
            self.assertNotIn(forbidden, text)
        self.assertFalse([e for e in events if e["event_type"] == "vle_opportunity"])  # opportunity is not documented, so none is invented


class Workflow(unittest.TestCase):
    def test_end_to_end_manifests_are_reproducible_and_value_free(self):
        d1, r1 = run(self)
        d2, r2 = run(self)
        self.assertEqual(r1["record"], r2["record"])
        self.assertEqual({p.name for p in r1["dir"].iterdir()}, {"dataset-manifest.json", "integrity-summary.json", "feature-manifest.json", "design-manifest.json",
                                                                 "design-membership.dev.json", "eda-quality.json", "eda-development.json", "workflow-record.json"})
        for p in r1["dir"].iterdir():
            self.assertEqual(p.read_bytes(), (r2["dir"] / p.name).read_bytes())
        self.assertTrue(r1["record"]["no_model_trained"])
        fm = json.loads((r1["dir"] / "feature-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(fm["exposure_ratio"], "EXCLUDED_PENDING_DICTIONARY_REVISION")
        self.assertEqual(fm["admitted_for_oulad"], ["F-T01-ACT-DAYS", "F-T01-SUBMITTED"])
        blob = "".join(p.read_text(encoding="utf-8") for p in r1["dir"].iterdir() if "RESTRICTED" not in p.name)
        self.assertNotIn("AAA.2013B.", blob)  # no enrollment keys or learner ids in any shareable report
        self.assertFalse((r1["dir"] / "design-membership.RESTRICTED.json").exists())
        self.assertIn("AAA.2014B.", (wf.default_custody_root(d1 / "work") / "vault" / "custody.RESTRICTED.json").read_text(encoding="utf-8"))  # holdout identifiers live only in custody

    def test_labels_match_an_independent_recomputation_from_the_tables(self):
        d, r = run(self)
        tables, _, _ = ad.load_tables(d / "data")
        length = {(c["code_module"], c["code_presentation"]): c["length"] for c in tables["courses"]}
        expect = {}
        for g in tables["studentRegistration"]:
            k = ad.enrollment_key(g["code_module"], g["code_presentation"], g["id_student"])
            u, rg, L = g["date_unregistration"], g["date_registration"], length[(g["code_module"], g["code_presentation"])]
            if u is not None and u <= 28:
                expect[k] = "EXCLUDED_WITHDREW_BEFORE_CUTOFF"
            else:
                expect[k] = 1 if (u is not None and 28 < u <= L) else 0
        got = {x["enrollment_key"]: (x["label"] if x["status"] in ("ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE") else x["status"]) for x in r["labels"]["rows"]}
        kept = {k: v for k, v in got.items() if v != "ELIGIBILITY_RETRACTED_LATE_EVENT"}
        self.assertTrue(kept)
        self.assertEqual(kept, {k: expect[k] for k in kept})
        pos = {k for k, v in got.items() if v == 1}
        self.assertEqual(pos, {k for k, v in expect.items() if v == 1} & set(got))
        self.assertFalse({k for k, v in expect.items() if v == "EXCLUDED_WITHDREW_BEFORE_CUTOFF"} & set(got))  # withdrew by day 28: not in the cohort at all

    def test_day28_features_match_an_independent_recomputation(self):
        d, r = run(self)
        tables, _, _ = ad.load_tables(d / "data")
        reg = {ad.enrollment_key(g["code_module"], g["code_presentation"], g["id_student"]): g["date_registration"] for g in tables["studentRegistration"]}
        days, miss = {}, set()
        for v in tables["studentVle"]:
            k = ad.enrollment_key(v["code_module"], v["code_presentation"], v["id_student"])
            if v["date"] is None or v["date"] > 28 or v["date"] < reg[k]:
                continue
            if v["sum_click"] is None:
                miss.add(k)
            elif v["sum_click"] > 0:
                days.setdefault(k, set()).add(v["date"])
        snap = r["snapshot"]
        idx = {k: i for i, k in enumerate(snap["identifiers"])}
        checked = 0
        for k, i in idx.items():
            got = snap["features"][i]["F-T01-ACT-DAYS"]
            if k in miss:
                self.assertIsNone(got)  # a missing click value makes the feature unknown, never a count
            elif k in days:
                self.assertEqual(got, len(days[k]))
                checked += 1
            else:
                self.assertIsNone(got)  # no rows is NOT proven zero without opportunity coverage
        self.assertGreater(checked, 20)

    def test_season_design_is_b_or_j_only_with_two_presentations(self):
        d, rb = run(self, season_code="B")
        d2, rj = run(self, season_code="J")
        mb, mj = rb["design"], rj["design"]
        self.assertEqual((mb["dev_presentation"], mb["holdout_presentation"]), ("2013B", "2014B"))
        self.assertEqual((mj["dev_presentation"], mj["holdout_presentation"]), ("2013J", "2014J"))
        self.assertEqual(mb["independent_temporal_presentations"], 2)
        self.assertTrue({r["presentation_key"] for r in rb["rows"]} <= {"2013B", "2014B"})
        self.assertFalse(set(mb["dev_enrollments"]) & set(mj["dev_enrollments"]))

    def test_real_data_and_unverified_calendar_are_refused(self):
        d = synthetic(self)
        kw = dict(pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=1, min_cell=5)
        with self.assertRaises(wf.Refused) as cm:
            wf.run(d / "data", d / "w", data_kind="REAL", **kw)
        self.assertEqual(str(cm.exception), "real_data_not_authorized")
        with self.assertRaises(wf.Refused):
            wf.run(d / "data", d / "w2", data_kind="RESEARCH_AUTHORIZED", **kw)  # research mode without a gate authorization
        with self.assertRaises(wf.Refused):
            wf.run(d / "data", d / "w2b", gate_ready=True, **kw)  # the old caller-supplied flag no longer exists
        with self.assertRaises(wf.Refused):
            wf.run(d / "data", d / "w2c", data_kind="RESEARCH_AUTHORIZED", research={"evidence": {}, "ctx": {"dataset_id": "OULAD"}, "request": {"mode": "RESEARCH"}}, **kw)
        with self.assertRaises(wf.Refused) as cm:
            wf.run(d / "data", d / "w3", **dict(kw, pol=ad.policy(**dict(FULL, calendar_verified=False))))
        self.assertEqual(str(cm.exception), "calendar_not_verified")

    def test_blocking_integrity_stops_before_any_output(self):
        T = ms.build()
        T["studentRegistration"].append(list(T["studentRegistration"][0][:4]) + ["50"])
        d = synthetic(self, T)
        with self.assertRaises(wf.Refused) as cm:
            wf.run(d / "data", d / "w", pol=ad.policy(**FULL), calendar=ms.CALENDAR, season_code="B", k_folds=3, seed=1, min_cell=5)
        self.assertEqual(str(cm.exception), "integrity_blocking")
        self.assertFalse((d / "w").exists())

    def test_eda_suppresses_small_cells(self):
        d, r = run(self, min_cell=1000)
        txt = json.dumps(r["eda"])
        self.assertIn("<suppressed>", txt)
        self.assertNotIn('"positives": 2', txt)


if __name__ == "__main__":
    unittest.main()
