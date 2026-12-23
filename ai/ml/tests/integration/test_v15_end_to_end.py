"""v1.5 end-to-end regression: Ingestion -> Features -> Snapshot -> Labels -> Partition -> Protocol Lock (synthetic only)."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common15 import CAL, Ingested, TIMELINE, bound, chain, ctx, ev, h, pt, sn, t, world  # noqa: E402


def protocol(vp, **kw):
    p = {"mode": "prospective", "hypothesis_id": "H-T01-1", "baseline_id": "BASELINE-NAMED", "metrics": ["metric_a"],
         "threshold_policy": "fixed_on_dev_before_lock", "calibration_set": "dev", "selection_set": "dev",
         "feature_allowlist": list(t.FEATURES), "excluded_features": list(t.NEVER_FEATURES), "seed": 7, "timeline": dict(TIMELINE),
         "partition_sha256": vp.manifest["partition_sha256"], "stopping_rules": ["stop_if_label_unavailable"]}
    p.update(kw)
    return p


def run_chain(events, contexts, taint, later_as_of=None, cal=CAL):
    inputs = bound(events, contexts, taint=taint)
    snap = sn.build_snapshot(events, contexts, inputs, taint)
    labels = sn.build_labels(events, contexts, snap, taint=taint, later_as_of=later_as_of)
    vp, rows = chain.build_partition(snap, labels, contexts, cal)
    return inputs, snap, labels, vp, rows


class HappyChain(unittest.TestCase):
    def test_full_chain_locks_and_verifies(self):
        events, contexts = world(wd_keys=("p1-a", "p2-a", "p3-a", "p4-a"))
        ing = Ingested(self, events)
        inputs, snap, labels, vp, rows = run_chain(ing.events, contexts, ing.taint)
        self.assertEqual(len(snap["identifiers"]), 12)
        self.assertEqual({r["status"] for r in labels["rows"]}, {"ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE"})
        self.assertEqual(sorted(vp.manifest["enrollments"]["test"]), ["p4-a", "p4-b", "p4-c"])
        p = protocol(vp)
        lock = pt.lock_protocol(p, vp, 550, inputs["binding_sha256"], t.FEATURES, t.NEVER_FEATURES)
        self.assertEqual(pt.verify_lock(lock, p, vp, inputs["binding_sha256"], 600), (True, "ok"))
        # deterministic: the same ingest output gives byte-identical artifacts
        again = run_chain(ing.events, contexts, ing.taint)
        self.assertEqual((again[1], again[2], again[3].manifest), (snap, labels, vp.manifest))
        # nothing but feature values reaches the model matrix
        self.assertTrue(all(len(r) == 3 for r in sn.model_matrix(snap)))

    def test_changed_input_content_invalidates_the_whole_chain(self):
        events, contexts = world()
        ing = Ingested(self, events)
        inputs, snap, labels, vp, rows = run_chain(ing.events, contexts, ing.taint)
        p = protocol(vp)
        lock = pt.lock_protocol(p, vp, 550, inputs["binding_sha256"], t.FEATURES, t.NEVER_FEATURES)
        changed = copy.deepcopy(ing.events)
        changed[1]["value"] = 9
        ok, why = sn.verify_snapshot(snap, bound(changed, contexts, taint=ing.taint), changed, contexts, ing.taint)
        self.assertFalse(ok)
        new_binding = bound(changed, contexts, taint=ing.taint)["binding_sha256"]
        self.assertEqual(pt.verify_lock(lock, p, vp, new_binding, 600), (False, "inputs_changed_after_lock"))


class TaintPropagation(unittest.TestCase):
    """Task 1.1: a quarantined event must never silently become zero, in features, snapshot, labels or the partition."""
    def setUp(self):
        events, self.contexts = world(wd_keys=("p4-a",))
        bad = ev("p1-a", "vle_activity", 6, 6, "a6", 3)  # two conflicting records of one grain -> both quarantined (taint)
        bad2 = ev("p1-a", "vle_activity", 6, 6, "a6", 4)
        # a quarantined withdrawal record for a would-be negative: conflicting grain on the withdrawal
        w1, w2 = ev("p2-b", "withdrawal", 60, 60, "w"), ev("p2-b", "withdrawal", 59, 60, "w")  # same grain, same availability, different content
        self.ing = Ingested(self, events + [bad, bad2, w1, w2])

    def test_ingest_emits_taint_and_no_clean_record_for_the_conflicting_grain(self):
        self.assertEqual(self.ing.taint["p1-a"], frozenset({"vle_activity"}))
        self.assertEqual(self.ing.taint["p2-b"], frozenset({"withdrawal"}))
        self.assertFalse([e for e in self.ing.events if e["source_grain_key"] in ("a6",)])

    def test_snapshot_features_unknown_not_zero(self):
        inputs, snap, labels, vp, rows = run_chain(self.ing.events, self.contexts, self.ing.taint)
        i = snap["identifiers"].index("p1-a")
        self.assertIsNone(snap["features"][i]["F-T01-ACT-DAYS"])
        self.assertEqual(snap["unknown_reasons"][i]["F-T01-ACT-DAYS"], "quarantined_event_may_hide_signal")

    def test_labels_unknown_when_withdrawal_quarantined_and_partition_excludes_them(self):
        inputs, snap, labels, vp, rows = run_chain(self.ing.events, self.contexts, self.ing.taint)
        row = next(r for r in labels["rows"] if r["enrollment_key"] == "p2-b")
        self.assertEqual((row["status"], row["label"], row["label_reason"]), ("UNKNOWN_LABEL", None, "withdrawal_quarantined"))
        self.assertIn("p2-b", {u["enrollment_key"] for u in vp.manifest["unassigned"]})
        self.assertNotIn("p2-b", vp.keys("train") | vp.keys("dev") | vp.keys("test"))

    def test_taint_must_be_bound_and_cannot_be_dropped(self):
        events, contexts, taint = self.ing.events, self.contexts, self.ing.taint
        inputs = bound(events, contexts, taint=taint)
        with self.assertRaises(sn.Refused):  # building without the taint that was bound
            sn.build_snapshot(events, contexts, inputs, None)
        no_taint = bound(events, contexts)
        self.assertNotEqual(no_taint["taint_sha256"], inputs["taint_sha256"])
        snap = sn.build_snapshot(events, contexts, inputs, taint)
        ok, why = sn.verify_snapshot(snap, no_taint, events, contexts, None)
        self.assertFalse(ok)  # a snapshot built under taint cannot be passed off as taint-free
        with self.assertRaises(sn.Refused):
            sn.build_labels(events, contexts, snap, taint=None)
        with self.assertRaises(sn.Refused):
            sn.bind_inputs(**dict(schema=b"x", outcomespec=b"x", dictionary=b"x", events=[], contexts={}, calendar={}, rights={},
                                  dataset_version="v", environment_label="e", seed=1, taint={"k": ["bogus"]}))
        base = [dict(e) for e in events]
        self.assertTrue(sn.verify_snapshot(snap, inputs, base, contexts, taint)[0])
        # the same features without taint look known (zero-like): proves the taint is what protects them
        plain = sn.build_snapshot(events, contexts, no_taint, None)
        j = plain["identifiers"].index("p1-a")
        self.assertIsNotNone(plain["features"][j]["F-T01-ACT-DAYS"])


class LateCorrections(unittest.TestCase):
    """Task 1.2: a late correction of the same source grain never rewrites an earlier as-of snapshot."""
    def test_older_snapshot_is_reproduced_and_correction_appears_only_in_a_later_version(self):
        events, contexts = world()
        v1 = Ingested(self, events)
        inputs1, snap1, labels1, vp1, _ = run_chain(v1.events, contexts, v1.taint)
        # same grain a1 re-issued on day 60 with another value (a versioned correction, not a conflict)
        corr = [ev("p1-b", "vle_activity", 1, 60, "a1", 0)]
        v2 = Ingested(self, events + corr)
        self.assertEqual(len([e for e in v2.events if e["source_grain_key"] == "a1" and e["enrollment_key"] == "p1-b"]), 2)
        self.assertEqual(v2.taint, {})
        inputs2, snap2, labels2, vp2, _ = run_chain(v2.events, contexts, v2.taint)
        # cutoff knowledge is identical: same features, same cohort, same X (inputs differ, so the snapshot hash differs)
        self.assertEqual((snap2["identifiers"], snap2["features"], snap2["x_sha256"]), (snap1["identifiers"], snap1["features"], snap1["x_sha256"]))
        self.assertNotEqual(inputs1["binding_sha256"], inputs2["binding_sha256"])
        self.assertNotEqual(snap1["snapshot_sha256"], snap2["snapshot_sha256"])
        self.assertTrue(sn.verify_snapshot(snap1, inputs1, v1.events, contexts, v1.taint)[0])  # the old snapshot still verifies against its own sources
        self.assertFalse(sn.verify_snapshot(snap1, inputs2, v2.events, contexts, v2.taint)[0])  # and is never silently re-pointed at the new release
        mine = [e for e in v2.events if e["enrollment_key"] == "p1-b"]
        a1 = lambda asof: [e["value"] for e in t.as_of_view(mine, asof) if e["source_grain_key"] == "a1"]
        self.assertEqual((a1(28), a1(59), a1(60)), ([5], [5], [0]))  # the correction exists only from its own availability day

    def test_late_registration_correction_never_rewrites_the_frozen_cohort(self):
        events, contexts = world()
        corr = [ev("p1-c", "registration", -9, 70, "reg")]  # same grain, corrected and first available on day 70
        inputs, snap, labels, vp, rows = run_chain(events + corr, contexts, {})
        self.assertIn("p1-c", snap["identifiers"])  # cohort as of the cutoff is unchanged
        i = snap["identifiers"].index("p1-c")
        self.assertEqual(snap["features"][i]["F-T01-ACT-DAYS"], 1)
        row = next(r for r in labels["rows"] if r["enrollment_key"] == "p1-c")
        self.assertEqual(row["status"], "ELIGIBILITY_RETRACTED_LATE_EVENT")  # reported in the label table only
        self.assertIn("p1-c", {u["enrollment_key"] for u in vp.manifest["unassigned"]})

    def test_same_grain_same_availability_with_different_content_is_still_a_conflict(self):
        events, contexts = world()
        ing = Ingested(self, events + [ev("p1-b", "vle_activity", 1, 60, "a1", 0), ev("p1-b", "vle_activity", 1, 60, "a1", 7)])
        self.assertIn("p1-b", ing.taint)


class LabelMaturityAndLateWithdrawal(unittest.TestCase):
    """Task 1.4: labels are decided at their actual availability day; a late withdrawal is reported, never written into a frozen label."""
    def test_late_withdrawal_reported_not_applied(self):
        events, contexts = world()
        late = ev("p1-a", "withdrawal", 50, 400, "w")  # happened inside the horizon but was only reported on day 400
        ing = Ingested(self, events + [late])
        inputs, snap, labels, vp, rows = run_chain(ing.events, contexts, ing.taint, later_as_of=500)
        row = next(r for r in labels["rows"] if r["enrollment_key"] == "p1-a")
        self.assertEqual((row["status"], row["label"]), ("ELIGIBLE_NEGATIVE", 0))  # frozen at its proven availability day
        self.assertEqual([(c["enrollment_key"], c["frozen_label"], c["later_label"], c["applied"]) for c in labels["late_corrections"]],
                         [("p1-a", 0, 1, False)])
        self.assertNotEqual(labels["late_corrections_sha256"], sn.sha([]))

    def test_label_not_available_before_its_availability_day(self):
        events, contexts = world()
        contexts["p4-a"] = ctx(learner="L-p4-a", pres="P4", label_available_day=160)
        ing = Ingested(self, events)
        cal = dict(CAL, P4={"origin": 600, "horizon_day": 100, "label_available_day": 160})
        inputs, snap, labels, _, _ = run_chain(ing.events, contexts, ing.taint, cal=cal)
        early = sn.build_labels(ing.events, contexts, snap, label_as_of=120, taint=ing.taint)
        row = next(r for r in early["rows"] if r["enrollment_key"] == "p4-a")
        self.assertEqual((row["status"], row["label"], row["label_reason"]), ("UNKNOWN_LABEL", None, "label_not_yet_available"))
        final = next(r for r in labels["rows"] if r["enrollment_key"] == "p4-a")
        self.assertEqual((final["status"], final["label_available_day"]), ("ELIGIBLE_NEGATIVE", 160))

    def test_actual_label_availability_is_bound_into_the_partition_hash(self):
        events, contexts = world()
        ing = Ingested(self, events)
        inputs, snap, labels, vp, rows = run_chain(ing.events, contexts, ing.taint)
        shifted = copy.deepcopy(rows)
        shifted[0]["label_available_day"] = 90  # earlier than the previous actual date, same labels and membership
        m2 = pt.partition(shifted, CAL)
        self.assertEqual(m2["enrollments"], vp.manifest["enrollments"])
        self.assertNotEqual(m2["partition_sha256"], vp.manifest["partition_sha256"])
        with self.assertRaises(pt.Refused):  # a stored manifest cannot be validated against rows with other availability dates
            pt.validate_partition(vp.manifest, shifted, CAL)
        self.assertEqual(vp.manifest["label_maturity_day"], {"train": 300, "dev": 500, "test": 700})


class PartitionImmutability(unittest.TestCase):
    """Task 1.3: ValidatedPartition cannot be altered and is revalidated before fit, calibration, selection, scoring and lock."""
    def setUp(self):
        events, self.contexts = world(wd_keys=("p1-a",))
        ing = Ingested(self, events)
        self.inputs, self.snap, self.labels, self.vp, self.rows = run_chain(ing.events, self.contexts, ing.taint)

    def test_exposed_views_are_copies_and_attributes_are_locked(self):
        m = self.vp.manifest
        m["enrollments"]["test"].append("p1-a")
        m["partition_sha256"] = "0" * 64
        self.assertNotIn("p1-a", self.vp.manifest["enrollments"]["test"])
        self.assertTrue(self.vp.assert_intact())
        for name in ("manifest", "_m", "_keys", "calendar", "extra"):
            with self.assertRaises((pt.Refused, AttributeError)):
                setattr(self.vp, name, {})
        with self.assertRaises(pt.Refused):
            del self.vp._m
        with self.assertRaises(pt.Refused):
            pt.ValidatedPartition(object(), self.vp.manifest, self.vp.calendar)

    def test_deep_tampering_is_caught_before_every_use(self):
        scaler = pt.TrainOnlyScaler()
        values = {k: 1 for k in self.vp.keys("train")}
        self.assertTrue(pt.check_usage(self.vp, "fit", self.vp.keys("train")))
        object.__setattr__(self.vp, "_keys", {"train": frozenset(self.vp.keys("train")) | self.vp.keys("test"), "dev": self.vp.keys("dev"), "test": self.vp.keys("test")})
        for purpose in ("fit", "calibration", "selection", "threshold", "scoring"):
            with self.assertRaises(pt.Refused):
                pt.check_usage(self.vp, purpose, ["p4-a"])
        with self.assertRaises(pt.Refused):
            scaler.fit(self.vp, values)
        with self.assertRaises(pt.Refused):
            pt.lock_protocol(protocol(self.vp), self.vp, 550, self.inputs["binding_sha256"], t.FEATURES, t.NEVER_FEATURES)

    def test_manifest_string_tampering_blocks_lock_and_verify(self):
        p = protocol(self.vp)
        lock = pt.lock_protocol(p, self.vp, 550, self.inputs["binding_sha256"], t.FEATURES, t.NEVER_FEATURES)
        raw = json.loads(self.vp._m)
        raw["enrollments"]["test"] = raw["enrollments"]["test"][:-1]
        object.__setattr__(self.vp, "_m", json.dumps(raw, sort_keys=True, separators=(",", ":")))
        self.assertEqual(pt.verify_lock(lock, p, self.vp, self.inputs["binding_sha256"], 600), (False, "partition_tampered"))
        with self.assertRaises(pt.Refused):
            self.vp.assert_intact()

    def test_full_revalidation_from_rows(self):
        self.assertTrue(self.vp.revalidate(self.rows))
        changed = copy.deepcopy(self.rows)
        changed[0]["label"], changed[0]["state"] = (1, "ELIGIBLE_POSITIVE") if changed[0]["label"] == 0 else (0, "ELIGIBLE_NEGATIVE")
        with self.assertRaises(pt.Refused):
            self.vp.revalidate(changed)

    def test_test_set_cannot_be_used_for_fit_calibration_or_selection(self):
        for purpose in ("fit", "calibration", "selection", "threshold"):
            with self.assertRaises(pt.Refused):
                pt.check_usage(self.vp, purpose, self.vp.keys("test"))
        self.assertTrue(pt.check_usage(self.vp, "scoring", self.vp.keys("test")))


class ChainHandOffs(unittest.TestCase):
    def test_labels_must_belong_to_the_snapshot_and_cohort(self):
        events, contexts = world()
        ing = Ingested(self, events)
        inputs, snap, labels, vp, rows = run_chain(ing.events, contexts, ing.taint)
        other = copy.deepcopy(labels)
        other["rows"][0]["label"] = 1 - (other["rows"][0]["label"] or 0)
        with self.assertRaises(chain.Refused):
            chain.partition_rows(snap, other, contexts)  # edited rows, stale digest
        other["labels_sha256"] = sn.sha(other["rows"])
        other2 = dict(other, snapshot_sha256="f" * 64)
        with self.assertRaises(chain.Refused):
            chain.partition_rows(snap, other2, contexts)
        short = dict(labels, rows=labels["rows"][:-1])
        short["labels_sha256"] = sn.sha(short["rows"])
        with self.assertRaises(chain.Refused):
            chain.partition_rows(snap, short, contexts)

    def test_incomplete_ingest_output_is_refused(self):
        events, contexts = world()
        ing = Ingested(self, events)
        (ing.dir / "taint.jsonl").unlink()
        with self.assertRaises(chain.Refused):
            chain.load_ingest_output(ing.dir)


if __name__ == "__main__":
    unittest.main()
