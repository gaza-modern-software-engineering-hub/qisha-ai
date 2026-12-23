"""ML-061-B: deterministic synthetic robustness tests (no model, no refit, no real data). Each test maps to a ML-061-A scenario R01..R10."""
import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "temporal"))
sys.path.insert(0, str(ROOT / "tests" / "data_contract"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "robustness"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "evaluation"))
from common import CAL, ctx, enrollment, ev, bound, sn, pt, t  # noqa: E402
import scenarios as sc  # noqa: E402
import metrics_reference as mr  # noqa: E402
import pipeline_helpers as h  # noqa: E402

ingest = h.ingest


def world(n=12):
    evs, cx = [], {}
    for i in range(n):
        k = "e%02d" % i
        evs += enrollment(k, wd=40 if i % 3 == 0 else None, act=(i % 4) + 1)
        cx[k] = ctx(learner="L%d" % (i % 5), pres="P%d" % (1 + i % 4))
    return evs, cx


def snap(evs, cx):
    return sn.build_snapshot(evs, cx, bound(evs, cx))


class R01_MissingFeatureValues(unittest.TestCase):
    def test_lost_coverage_gives_unknown_never_zero_and_other_rows_untouched(self):
        evs, cx = world()
        base = snap(evs, cx)
        cx2 = sc.lose_activity_coverage(cx, ["e00", "e01"])
        s = sn.build_snapshot(evs, cx2, bound(evs, cx2))
        rows = dict(zip(s["identifiers"], s["features"]))
        base_rows = dict(zip(base["identifiers"], base["features"]))
        for k in ("e00", "e01"):
            self.assertIsNone(rows[k]["F-T01-ACT-DAYS"])
            self.assertIsNone(rows[k]["F-T01-ACT-EXPOSURE"])
        self.assertEqual({k: v for k, v in rows.items() if k not in ("e00", "e01")}, {k: v for k, v in base_rows.items() if k not in ("e00", "e01")})
        self.assertNotIn(0, [v["F-T01-ACT-DAYS"] for k, v in rows.items() if k in ("e00", "e01")])

    def test_dropped_columns_are_unknown_and_summaries_say_so(self):
        evs, cx = world()
        s = sc.drop_features(snap(evs, cx), ["F-T01-SUBMITTED"])
        summ = sc.feature_summary(s, 1)
        self.assertEqual((summ["F-T01-SUBMITTED"]["known"], summ["F-T01-SUBMITTED"]["mean"]), (0, sc.NOT_ESTIMABLE))
        self.assertNotEqual(summ["F-T01-ACT-DAYS"]["mean"], sc.NOT_ESTIMABLE)
        with self.assertRaises(sc.Refused):
            sc.drop_features(s, ["F-T01-CTX"])


class R02_UnknownAvailability(unittest.TestCase):
    def test_removed_availability_proof_makes_values_unknown(self):
        evs, cx = world()
        evs2 = sc.lose_availability(evs, {"e02"})
        row = dict(zip(*(lambda s: (s["identifiers"], s["features"]))(snap(evs2, cx))))["e02"]
        self.assertEqual(set(row.values()), {None})
        self.assertEqual(evs[0]["available_time"], -3)  # inputs never mutated


class R03_R04_DistributionAndPresentationShift(unittest.TestCase):
    def test_shift_is_descriptive_exact_and_not_estimable_below_support(self):
        evs, cx = world(16)
        s = snap(evs, cx)
        by_p = {}
        for i, k in enumerate(s["identifiers"]):
            by_p.setdefault(s["diagnostics"][i]["presentation_key"], []).append(i)
        def sub(ids):
            c = copy.deepcopy(s)
            c["features"] = [s["features"][i] for i in ids]
            return c
        a, b = sc.feature_summary(sub(by_p["P1"]), 2), sc.feature_summary(sub(by_p["P2"]), 2)
        rep = sc.shift_report(a, b)
        self.assertEqual(set(rep), set(t.FEATURES))
        self.assertEqual(rep, sc.shift_report(a, b))  # deterministic
        high = sc.feature_summary(sub(by_p["P1"]), 99)
        self.assertEqual(set(sc.shift_report(high, b).values()), {sc.NOT_ESTIMABLE})
        for bad in (0, True, None):
            with self.assertRaises(sc.Refused):
                sc.feature_summary(s, bad)

    def test_partition_depends_on_calendar_order_not_on_input_or_key_order(self):
        evs, cx = world(24)
        s = snap(evs, cx)
        lab = {r["enrollment_key"]: r for r in sn.build_labels(evs, cx, s)["rows"]}
        diag = dict(zip(s["identifiers"], s["diagnostics"]))
        rows = [{"enrollment_key": k, "learner_key": diag[k]["learner_key"], "presentation_key": diag[k]["presentation_key"], "state": lab[k]["status"],
                 "label": lab[k]["label"], "label_available_day": lab[k]["label_available_day"]} for k in s["identifiers"]]
        m1 = pt.partition(rows, CAL)
        self.assertEqual(m1, pt.partition(list(reversed(rows)), CAL))
        renamed = {"Z" + k: v for k, v in CAL.items()}  # renaming presentations must not change roles by key order
        rows2 = [dict(r, presentation_key="Z" + r["presentation_key"]) for r in rows]
        m2 = pt.partition(rows2, renamed)
        self.assertEqual([m2["roles"]["Z" + p] for p in sorted(CAL)], [m1["roles"][p] for p in sorted(CAL)])
        swapped = {"P1": CAL["P4"], "P2": CAL["P3"], "P3": CAL["P2"], "P4": CAL["P1"]}  # reversed time: P1 becomes the test presentation
        self.assertEqual(pt.partition(rows, swapped)["roles"]["P1"], "test")


class R05_ClassImbalance(unittest.TestCase):
    def test_support_is_reported_and_metrics_withheld_not_resampled(self):
        self.assertEqual(sc.support_report([0] * 9 + [1], 2, 2)["status"], "INSUFFICIENT_SUPPORT")
        self.assertEqual(sc.support_report([0, 0, 1, 1], 2, 2), {"positives": 2, "negatives": 2, "status": "SUFFICIENT", "prevalence": "1/2"})
        for bad in ([1, True], [1, 2], [1.0]):
            with self.assertRaises(sc.Refused):
                sc.support_report(bad, 1, 1)
        for bad in ((0, 1), (1, True)):
            with self.assertRaises(sc.Refused):
                sc.support_report([0, 1], *bad)
        s = mr.summarize([0] * 9 + [1], list(range(10, 0, -1)), [0] * 10, ["1/10"] * 10, [0, 1], 1, min_positive=2, min_negative=2)
        self.assertEqual((s["roc_auc"], s["average_precision"], s["f1"]), (mr.NOT_ESTIMABLE,) * 3)
        self.assertEqual(mr.roc_auc([0] * 5, list(range(5))), mr.NOT_ESTIMABLE)  # one class: never a number


class R06_LateWithdrawalReporting(unittest.TestCase):
    def test_snapshot_stable_and_label_sensitivity_is_reported_per_assumption(self):
        evs, cx = world()
        base = snap(evs, cx)
        late = evs + [ev("e01", "withdrawal", 50, None, "wx"), ev("e02", "withdrawal", 10, 90, "wy"), ev("e04", "withdrawal", None, None, "wz")]
        s = snap(late, cx)
        self.assertEqual(s["x_sha256"], base["x_sha256"])  # nothing visible to a model changes
        table = sc.late_withdrawal_sensitivity(late, cx, {"A": "as_known", "B": "unknown_positive", "C": "unknown_negative"})
        a, b, c = (table["assumptions"][k] for k in "ABC")
        self.assertTrue(table["conclusion_flips"])
        self.assertGreater(b["positive"], a["positive"])
        self.assertGreater(c["negative"], a["negative"])
        self.assertEqual(sum(a.values()), sum(b.values()))  # same cohort under every assumption: only the label assignment moves
        self.assertEqual(sum(a.values()), sum(c.values()))
        none = sc.late_withdrawal_sensitivity(evs, cx, {"A": "as_known", "B": "unknown_positive"})
        self.assertFalse(none["conclusion_flips"])
        for bad in ({}, None, {"A": "guess"}):
            with self.assertRaises(sc.Refused):
                sc.late_withdrawal_sensitivity(evs, cx, bad)


class R07_DuplicateRecords(unittest.TestCase):
    def run_release(self, recs):
        import json
        d = Path(tempfile.mkdtemp(prefix="qisha_dup_"))
        self.addCleanup(shutil.rmtree, d, True)
        h.make_release(d / "rel", "enrollment", recs)
        res = ingest.run(d / "rel", d / "out")
        out = d / "out" / res["output_dir"]
        rd = lambda n: [json.loads(x) for x in (out / n).read_text(encoding="utf-8").splitlines() if x]  # noqa: E731
        return rd("clean.jsonl"), t.load_taint(rd("taint.jsonl")), res

    def test_identical_replay_adds_nothing_and_new_transport_duplicates_become_unknown_never_zero(self):
        base = [h.ev("e1", "registration", -3, -3, "reg"), h.ev("e1", "vle_opportunity", 1, 1, "o1", 1), h.ev("e1", "vle_activity", 1, 1, "a1", 5)]
        c0, t0, _ = self.run_release(base)
        c1, t1, r1 = self.run_release(base + [dict(base[2])])
        c2, t2, r2 = self.run_release(base + [dict(base[2], transport_id="T-NEW")])
        f = lambda c, tt: t.classify("e1", c, ctx(), as_of=28, tainted=tt.get("e1", frozenset()))  # noqa: E731
        self.assertEqual(r1["report"]["identical_duplicates"], 1)
        self.assertEqual(f(c0, t0)["features"], f(c1, t1)["features"])
        self.assertEqual(f(c1, t1)["features"]["F-T01-ACT-DAYS"], 1)
        self.assertEqual(r2["report"]["errors_by_code"], {"E-GRAIN-DUP-NEW-TRANSPORT": 2})
        self.assertEqual(t2, {"e1": frozenset({"vle_activity"})})
        quarantined = f(c2, t2)
        self.assertIsNone(quarantined["features"]["F-T01-ACT-DAYS"])  # not 0: the quarantined activity might have been real
        self.assertEqual(quarantined["reasons"]["F-T01-ACT-DAYS"], "quarantined_event_may_hide_signal")
        self.assertEqual(t.classify("e1", c2, ctx(), as_of=28)["features"]["F-T01-ACT-DAYS"], 0)  # without the taint the old reading was a silent zero

    def test_taint_input_is_closed_and_typed(self):
        for bad in ([{"enrollment_key": "e", "event_type": "login"}], [{"enrollment_key": "e"}], [{"enrollment_key": "", "event_type": "vle_activity"}],
                    ["x"], [{"enrollment_key": "e", "event_type": "vle_activity", "extra": 1}]):
            with self.assertRaises(ValueError):
                t.load_taint(bad)
        self.assertEqual(t.classify("e1", [], ctx(), tainted=["login"])["state"], "REJECTED_DEFINITION")
        self.assertEqual(t.classify("e1", [], ctx(), tainted="vle_activity")["state"], "REJECTED_DEFINITION")


class R08_LabelMaturity(unittest.TestCase):
    def test_labels_unavailable_before_their_availability_day_and_timeline_enforced(self):
        evs, cx = world()
        cx2 = {k: dict(v, label_available_day=140) for k, v in cx.items()}
        s = sn.build_snapshot(evs, cx2, bound(evs, cx2))
        for as_of, expect in ((100, "label_not_yet_available"), (139, "label_not_yet_available")):
            lab = sn.build_labels(evs, cx2, s, label_as_of=as_of)
            kinds = {r["label_reason"] for r in lab["rows"] if r["status"] == "UNKNOWN_LABEL"}
            self.assertEqual(kinds, {expect})
        lab = sn.build_labels(evs, cx2, s, label_as_of=140)
        self.assertEqual({r["status"] for r in lab["rows"]} & {"UNKNOWN_LABEL"}, set())
        cal = {k: dict(v, label_available_day=140) for k, v in CAL.items()}
        rows = [{"enrollment_key": r["enrollment_key"], "learner_key": "L" + r["enrollment_key"], "presentation_key": "P%d" % (1 + i % 4),
                 "state": r["status"], "label": r["label"], "label_available_day": 140} for i, r in enumerate(lab["rows"])]
        m = pt.partition(rows, cal)
        with self.assertRaises(pt.Refused):
            pt.check_timeline(cal, m, {"fit_day": 250, "lock_day": 550, "eval_day": 750})  # fit before train labels were actually available


class R09_RevokedOrInvalidVersions(unittest.TestCase):
    def test_revoked_dataset_rights_or_binding_blocks_use_and_changed_content_invalidates(self):
        evs, cx = world()
        s = snap(evs, cx)
        self.assertTrue(sc.require_not_revoked(s, {"dataset_version": {"OTHER"}}))
        for k, v in (("dataset_version", s["inputs"]["dataset_version"]), ("rights_version", s["inputs"]["rights_version"]),
                     ("binding_sha256", s["inputs"]["binding_sha256"])):
            with self.assertRaises(sc.Refused):
                sc.require_not_revoked(s, {k: {v}})
        for bad in ([], {"bogus": set()}):
            with self.assertRaises(sc.Refused):
                sc.require_not_revoked(s, bad)
        self.assertFalse(sn.verify_snapshot(s, bound(evs, cx, dataset_version="SYN-v2"), evs, cx)[0])
        cmp = sn.compare_reports({"inputs": s["inputs"], "blocked": False, "value": 1}, {"inputs": bound(evs, cx, dataset_version="SYN-v2"), "blocked": False, "value": 1})
        self.assertEqual(cmp["result"], "WITHHELD")


class R10_LeakageAndPartitionIntegrity(unittest.TestCase):
    def test_leakage_probes_do_not_move_the_frozen_x(self):
        evs, cx = world()
        probes = sc.leakage_battery(evs, cx, bound(evs, cx))
        self.assertEqual(probes, {"post_cutoff_event": True, "first_visible_after_cutoff": True, "future_withdrawal": True})

    def test_a_probe_that_does_leak_is_detected(self):
        evs, cx = world()
        base = snap(evs, cx)
        leak = evs + [ev("e01", "vle_activity", 5, 5, "in-window", 99)]  # genuinely inside the window: must change X
        s = snap(leak, cx)
        self.assertNotEqual(s["x_sha256"], base["x_sha256"])

    def test_features_and_ids_are_separated_in_the_model_matrix(self):
        evs, cx = world()
        s = snap(evs, cx)
        flat = str(sn.model_matrix(s))
        for banned in ("e0", "L1", "P1"):
            self.assertNotIn(banned, flat)


if __name__ == "__main__":
    unittest.main()
