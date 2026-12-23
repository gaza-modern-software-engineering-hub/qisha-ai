"""ML-032-B partition/timeline/train-only checks and ML-050-B protocol-lock witnesses, hardened in v1.4 (adversarial cases)."""
import copy
import unittest
from fractions import Fraction

from common import CAL, TIMELINE, bound, ctx, enrollment, pt, sn, t


def rows(spec, la=100):
    """spec: list of (key, learner, presentation, state, label)"""
    return [{"enrollment_key": k, "learner_key": lk, "presentation_key": p, "state": s, "label": lab, "label_available_day": la if lab is not None else None}
            for k, lk, p, s, lab in spec]


P, N = "ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE"
SPEC = [("a1", "L1", "P1", N, 0), ("a2", "L2", "P1", P, 1), ("b1", "L3", "P2", N, 0), ("c1", "L4", "P3", P, 1), ("d1", "L5", "P4", N, 0),
        ("d2", "L6", "P4", P, 1), ("x1", "L7", "P2", "UNKNOWN_LABEL", None), ("x2", "L8", "P3", "EXCLUDED_WITHDREW_BEFORE_CUTOFF", None)]
INPUT_BIND = "9" * 64


def vp_of(spec=SPEC, cal=CAL):
    r = rows(spec)
    return pt.validate_partition(pt.partition(r, cal), r, cal)


class Split(unittest.TestCase):
    def test_latest_presentation_is_test_and_timeline_is_explicit(self):
        m = pt.partition(rows(SPEC), CAL)
        self.assertEqual(m["roles"], {"P1": "train", "P2": "train", "P3": "dev", "P4": "test"})
        self.assertEqual(m["enrollments"], {"train": ["a1", "a2", "b1"], "dev": ["c1"], "test": ["d1", "d2"]})
        self.assertEqual({u["enrollment_key"]: u["reason"] for u in m["unassigned"]}, {"x1": "UNKNOWN_LABEL", "x2": "EXCLUDED_WITHDREW_BEFORE_CUTOFF"})
        self.assertTrue(pt.check_timeline(CAL, m, TIMELINE))
        self.assertEqual(m, pt.partition(list(reversed(rows(SPEC))), CAL))

    def test_n10_shared_learner_is_purged_from_earlier_partitions_and_never_overlaps(self):
        spec = SPEC + [("a9", "L5", "P1", N, 0), ("c9", "L6", "P3", N, 0)]
        m = pt.partition(rows(spec), CAL)
        self.assertEqual({p["enrollment_key"]: p["reason"] for p in m["purged"]}, {"a9": "learner_in_later_partition", "c9": "learner_in_later_partition"})
        pt.assert_no_overlap(m)
        for part, field, val in (("train", "learners", "L5"), ("dev", "enrollments", "a1")):
            bad = copy.deepcopy(m)
            bad[field][part].append(val)
            with self.assertRaises(pt.Refused):
                pt.assert_no_overlap(bad)

    def test_calendar_must_prove_order_availability_and_have_three_presentations(self):
        with self.assertRaises(pt.Refused):
            pt.partition(rows(SPEC), {k: dict(v, origin=0) for k, v in CAL.items()})
        with self.assertRaises(pt.Refused):
            pt.partition(rows(SPEC), {k: CAL[k] for k in ("P3", "P4")})
        for bad in (dict(CAL, P1={"origin": True, "horizon_day": 100, "label_available_day": 100}),
                    dict(CAL, P1={"origin": 0, "horizon_day": 100}),  # actual label availability is mandatory
                    dict(CAL, P1={"origin": 0, "horizon_day": 100, "label_available_day": 99}),  # cannot precede the horizon
                    dict(CAL, P1={"origin": 0, "horizon_day": 10, "label_available_day": 100}), {}, None):
            with self.subTest(str(bad)[:60]):
                with self.assertRaises(pt.Refused):
                    pt.partition(rows(SPEC), bad)

    def test_label_availability_dates_not_horizon_alone_drive_the_timeline(self):
        late = {k: dict(v, label_available_day=v["label_available_day"] + (60 if k == "P2" else 0)) for k, v in CAL.items()}
        r2 = rows(SPEC)
        for r in r2:
            if r["presentation_key"] == "P2" and r["label"] is not None:
                r["label_available_day"] = 160  # the actual proven availability of these labels
        m = pt.partition(r2, late)
        self.assertEqual(pt.maturity(late, "P2"), 360)
        self.assertEqual(m["label_maturity_day"]["train"], 360)
        with self.assertRaises(pt.Refused):  # fit at day 350 is before P2's labels were actually available (origin 200 + 160)
            pt.check_timeline(late, m, TIMELINE)
        self.assertTrue(pt.check_timeline(late, m, dict(TIMELINE, fit_day=360)))
        # v1.5: actual dates are bound into the partition hash; earlier proven availability gives an earlier maturity, a changed date a new hash
        m_early = pt.partition(rows(SPEC), late)
        self.assertEqual(m_early["label_maturity_day"]["train"], 300)
        self.assertNotEqual(m_early["partition_sha256"], m["partition_sha256"])
        for tl in (dict(TIMELINE, fit_day=99), dict(TIMELINE, fit_day=450), dict(TIMELINE, lock_day=450), dict(TIMELINE, lock_day=650),
                   dict(TIMELINE, eval_day=699), {"fit_day": 350}, dict(TIMELINE, eval_day=True)):
            with self.subTest(tl):
                with self.assertRaises(pt.Refused):
                    pt.check_timeline(CAL, pt.partition(rows(SPEC), CAL), tl)
        r = rows(SPEC)
        r[0]["label_available_day"] = 500  # a row claiming availability after its presentation's calendar entry
        with self.assertRaises(pt.Refused):
            pt.partition(r, CAL)


class RowValidation(unittest.TestCase):
    def mutate(self, **kw):
        r = rows(SPEC)
        r[0].update(kw)
        return r

    def test_non_integer_inconsistent_or_missing_labels_and_identities_are_refused(self):
        for kw in ({"label": 1.0}, {"label": True}, {"label": "0"}, {"label": None}, {"label": 1}, {"label": 2}, {"label": -1},
                   {"state": "ELIGIBLE_POSITIVE"}, {"state": "UNKNOWN_LABEL", "label": 0}, {"state": "WHATEVER"},
                   {"enrollment_key": ""}, {"enrollment_key": None}, {"learner_key": None}, {"learner_key": ""}, {"presentation_key": None},
                   {"presentation_key": "P9"}, {"enrollment_key": 5}, {"label_available_day": None}, {"label_available_day": 100.0}):
            with self.subTest(kw):
                with self.assertRaises(pt.Refused):
                    pt.partition(self.mutate(**kw), CAL)
        for bad in (None, "x", [None], [[1]], [{}]):
            with self.assertRaises(pt.Refused):
                pt.partition(bad, CAL)

    def test_duplicate_enrollment_is_refused_not_merged(self):
        r = rows(SPEC) + [dict(rows(SPEC)[0], learner_key="LZ")]
        with self.assertRaises(pt.Refused):
            pt.partition(r, CAL)


class ValidatedPartitionAndTamper(unittest.TestCase):
    def setUp(self):
        self.r = rows(SPEC)
        self.m = pt.partition(self.r, CAL)

    def regenerate(self, m):
        m["partition_sha256"] = pt.partition_hash(m)
        return m

    def test_membership_edit_without_digest_regeneration_is_detected(self):
        bad = copy.deepcopy(self.m)
        bad["enrollments"]["test"].remove("d2")
        bad["enrollments"]["train"].append("d2")
        with self.assertRaises(pt.Refused):
            pt.validate_partition(bad, self.r, CAL)

    def test_membership_edit_with_regenerated_digest_is_still_detected_from_content(self):
        bad = copy.deepcopy(self.m)
        bad["enrollments"]["test"] = ["d1"]
        bad["enrollments"]["train"] = sorted(bad["enrollments"]["train"] + ["d2"])
        bad["learners"]["test"] = ["L5"]
        bad["learners"]["train"] = sorted(bad["learners"]["train"] + ["L6"])
        with self.assertRaises(pt.Refused):
            pt.validate_partition(self.regenerate(bad), self.r, CAL)
        swapped = copy.deepcopy(self.m)
        swapped["roles"] = {"P1": "test", "P2": "train", "P3": "dev", "P4": "train"}
        with self.assertRaises(pt.Refused):
            pt.validate_partition(self.regenerate(swapped), self.r, CAL)

    def test_changed_rows_calendar_or_stored_fields_do_not_validate(self):
        r2 = copy.deepcopy(self.r)
        r2[3]["label"], r2[3]["state"] = 0, N  # relabelled row under the old manifest
        with self.assertRaises(pt.Refused):
            pt.validate_partition(self.m, r2, CAL)
        with self.assertRaises(pt.Refused):
            pt.validate_partition(self.m, self.r, dict(CAL, P4={"origin": 601, "horizon_day": 100, "label_available_day": 100}))
        for bad in (None, {}, dict(self.m, partition_sha256="0" * 64), {k: v for k, v in self.m.items() if k != "roles"}):
            with self.assertRaises(pt.Refused):
                pt.validate_partition(bad, self.r, CAL)
        overlap = copy.deepcopy(self.m)
        overlap["learners"]["dev"].append("L1")
        with self.assertRaises(pt.Refused):
            pt.validate_partition(self.regenerate(overlap), self.r, CAL)

    def test_validated_partition_cannot_be_forged_or_mutated(self):
        with self.assertRaises(pt.Refused):
            pt.ValidatedPartition(object(), self.m, CAL)
        vp = vp_of()
        with self.assertRaises(pt.Refused):
            vp.manifest = {}
        vp.manifest["enrollments"]["test"].append("zz")  # caller-side mutation of its own copy
        self.assertIn("d1", vp.keys("test"))
        self.assertEqual(vp.calendar, CAL)

    def test_usage_must_come_from_the_matching_partition(self):
        vp = vp_of()
        for purpose, ok in (("fit", ["a1", "a2"]), ("calibration", ["c1"]), ("selection", ["c1"]), ("threshold", ["c1"]), ("scoring", ["d1", "d2"])):
            self.assertTrue(pt.check_usage(vp, purpose, ok))
        for purpose, bad in (("calibration", ["d1"]), ("selection", ["d1", "c1"]), ("threshold", ["d2"]), ("fit", ["c1"]), ("fit", ["d1"]), ("scoring", ["a1"]),
                             ("scoring", ["c1"]), ("fit", []), ("fit", ["zz"]), ("tuning", ["a1"])):
            with self.subTest(purpose + str(bad)):
                with self.assertRaises(pt.Refused):
                    pt.check_usage(vp, purpose, bad)
        with self.assertRaises(pt.Refused):
            pt.check_usage(self.m, "fit", ["a1"])  # an unvalidated manifest is not accepted


class TrainOnlyBoundToPartition(unittest.TestCase):
    def test_fit_uses_train_membership_only_and_ignores_dev_test_values(self):
        vp = vp_of()
        base = {"a1": 0, "a2": 4, "b1": 2, "c1": 1000, "d1": -500, "d2": 7}
        sc = pt.TrainOnlyScaler().fit(vp, base)
        self.assertEqual(sc.transform(1), Fraction(1, 4))
        changed = dict(base, c1=99999, d1=-99999, d2=123)
        sc2 = pt.TrainOnlyScaler().fit(vp, changed)
        self.assertEqual((sc.lo, sc.hi), (sc2.lo, sc2.hi))
        self.assertEqual((sc.lo, sc.hi), (0, 4))
        self.assertIsNone(sc.transform(None))
        self.assertEqual(pt.TrainOnlyScaler().fit(vp, dict(base, a1=None)).lo, 2)  # unknown values are skipped, not zero

    def test_unvalidated_unknown_or_bad_inputs_fail_closed(self):
        vp = vp_of()
        for bad in (({"train": [0, 1]}, {"a1": 1}), (vp.manifest, {"a1": 1}), (vp, {"a1": 1, "ghost": 3}), (vp, []), (vp, {"a1": True}), (vp, {"a1": 1.5}),
                    (vp, {"c1": 1}), (vp, {}), (vp, {"a1": None, "a2": None, "b1": None})):
            with self.subTest(str(bad)[:60]):
                with self.assertRaises(pt.Refused):
                    pt.TrainOnlyScaler().fit(*bad)
        with self.assertRaises(pt.Refused):
            pt.TrainOnlyScaler().transform(1)


def protocol(vp, **kw):
    p = {"mode": "prospective", "hypothesis_id": "H-T01-1", "baseline_id": "BASELINE-NAMED", "metrics": ["metric_a"],
         "threshold_policy": "fixed_on_dev_before_lock", "calibration_set": "dev", "selection_set": "dev",
         "feature_allowlist": list(t.FEATURES), "excluded_features": list(t.NEVER_FEATURES), "seed": 7, "timeline": dict(TIMELINE),
         "partition_sha256": vp.manifest["partition_sha256"], "stopping_rules": ["stop_if_label_unavailable"]}
    p.update(kw)
    return p


def lock(p, vp, day=550, binding=INPUT_BIND):
    return pt.lock_protocol(p, vp, day, binding, t.FEATURES, t.NEVER_FEATURES)


class Protocol(unittest.TestCase):  # ML-050-B synthetic witnesses
    def setUp(self):
        self.vp = vp_of()
        self.p = protocol(self.vp)

    def test_valid_protocol_locks_and_verifies(self):
        self.assertTrue(pt.validate_protocol(self.p, t.FEATURES, t.NEVER_FEATURES))
        lk = lock(self.p, self.vp)
        self.assertEqual(pt.verify_lock(lk, self.p, self.vp, INPUT_BIND, today=700), (True, "ok"))

    def test_lock_validates_the_complete_protocol_internally(self):
        for k, v in (("calibration_set", "test"), ("selection_set", "test"), ("mode", "both"), ("threshold_policy", "tuned_on_test"),
                     ("feature_allowlist", list(t.FEATURES) + ["F-T01-CTX"]), ("excluded_features", []), ("seed", True), ("stopping_rules", []),
                     ("metrics", []), ("metrics", ["a", "a"]), ("partition_sha256", "XYZ"), ("hypothesis_id", 5)):
            with self.subTest(k):
                with self.assertRaises(pt.Refused):  # lock_protocol is the gate: nothing relies on a prior caller-side validate call
                    lock(protocol(self.vp, **{k: v}), self.vp)
        with self.assertRaises(pt.Refused):
            lock({k: v for k, v in self.p.items() if k != "seed"}, self.vp)
        with self.assertRaises(pt.Refused):
            lock(dict(self.p, extra=1), self.vp)

    def test_placeholder_or_missing_mandatory_fields_refused_in_final_lock_but_allowed_in_draft(self):
        for k, v in (("hypothesis_id", "TO_BE_SET_BY_OWNER"), ("baseline_id", "TBD"), ("baseline_id", ""), ("metrics", ["TO_BE_SET_BY_OWNER"]),
                     ("stopping_rules", ["<fill in>"]), ("hypothesis_id", " to be set "), ("baseline_id", "N/A"), ("metrics", ["TODO"])):
            with self.subTest(k + str(v)):
                with self.assertRaises(pt.Refused):
                    lock(protocol(self.vp, **{k: v}), self.vp)
        draft = protocol(self.vp, hypothesis_id="TO_BE_SET_BY_OWNER", baseline_id="TO_BE_SET_BY_OWNER")
        self.assertTrue(pt.validate_protocol(draft, t.FEATURES, t.NEVER_FEATURES, final=False))
        with self.assertRaises(pt.Refused):
            pt.validate_protocol(draft, t.FEATURES, t.NEVER_FEATURES, final=True)

    def test_lock_requires_validated_partition_matching_digest_timeline_and_day(self):
        with self.assertRaises(pt.Refused):
            lock(self.p, self.vp.manifest)  # a raw manifest dict is not a validated partition
        with self.assertRaises(pt.Refused):
            lock(dict(self.p, partition_sha256="0" * 64), self.vp)
        with self.assertRaises(pt.Refused):
            lock(dict(self.p, timeline=dict(TIMELINE, lock_day=650)), self.vp, 650)
        with self.assertRaises(pt.Refused):
            lock(self.p, self.vp, 551)
        for bad in ("short", None, "G" * 64):
            with self.assertRaises(pt.Refused):
                lock(self.p, self.vp, binding=bad)

    def test_every_protected_content_change_invalidates_the_lock(self):
        lk = lock(self.p, self.vp)
        ok = lambda *a, **k: pt.verify_lock(lk, *a, **k)  # noqa: E731
        self.assertEqual(ok(dict(self.p, metrics=["metric_b"]), self.vp, INPUT_BIND, 700), (False, "protocol_changed_after_lock"))
        self.assertEqual(ok(dict(self.p, timeline=dict(TIMELINE, eval_day=800)), self.vp, INPUT_BIND, 700)[1], "protocol_changed_after_lock")
        self.assertEqual(ok(self.p, self.vp, "8" * 64, 700), (False, "inputs_changed_after_lock"))
        other_cal = {k: dict(v) for k, v in CAL.items()}
        other_cal["P4"]["horizon_day"] = 120
        other_cal["P4"]["label_available_day"] = 120
        other_vp = vp_of(cal=other_cal)
        self.assertEqual(ok(self.p, other_vp, INPUT_BIND, 700)[1], "calendar_changed_after_lock")
        swapped = vp_of([x for x in SPEC if x[0] != "d2"])  # test membership changed
        self.assertEqual(ok(self.p, swapped, INPUT_BIND, 700), (False, "partition_changed_after_lock"))
        forged = dict(lk, locked_at_day=100)
        self.assertEqual(ok(self.p, self.vp, INPUT_BIND, 700)[0], True)
        self.assertEqual(pt.verify_lock(forged, self.p, self.vp, INPUT_BIND, 700), (False, "lock_record_altered"))
        regen = dict(lk, membership_sha256="1" * 64)
        regen["lock_sha256"] = pt.sha({k: v for k, v in regen.items() if k != "lock_sha256"})
        self.assertEqual(pt.verify_lock(regen, self.p, self.vp, INPUT_BIND, 700), (False, "membership_changed_after_lock"))
        late = dict(lk, locked_at_day=600)
        late["lock_sha256"] = pt.sha({k: v for k, v in late.items() if k != "lock_sha256"})
        self.assertEqual(pt.verify_lock(late, self.p, self.vp, INPUT_BIND, 700), (False, "lock_not_before_test_origin"))
        self.assertEqual(ok(self.p, self.vp, INPUT_BIND, 540), (False, "lock_in_future"))
        self.assertEqual(ok(self.p, self.vp.manifest, INPUT_BIND, 700), (False, "partition_not_validated"))
        self.assertEqual(pt.verify_lock({}, self.p, self.vp, INPUT_BIND, 700)[0], False)
        self.assertEqual(pt.verify_lock(None, self.p, self.vp, INPUT_BIND, 700)[0], False)


class EndToEnd(unittest.TestCase):
    def test_snapshot_to_partition_pipeline_is_deterministic_isolated_and_locked(self):
        evs, cx = [], {}
        for i in range(12):
            k = "e%d" % i
            evs += enrollment(k, wd=40 if i % 2 == 0 else None)
            cx[k] = ctx(learner="L%d" % (i % 4), pres="P%d" % (1 + i % 4))
        inputs = bound(evs, cx)
        snap = sn.build_snapshot(evs, cx, inputs)
        lab = {r["enrollment_key"]: r for r in sn.build_labels(evs, cx, snap)["rows"]}
        diag = dict(zip(snap["identifiers"], snap["diagnostics"]))
        rs = [{"enrollment_key": k, "learner_key": diag[k]["learner_key"], "presentation_key": diag[k]["presentation_key"], "state": lab[k]["status"],
               "label": lab[k]["label"], "label_available_day": lab[k]["label_available_day"]} for k in snap["identifiers"]]
        m1, m2 = pt.partition(rs, CAL), pt.partition(list(reversed(rs)), CAL)
        self.assertEqual(m1, m2)
        vp = pt.validate_partition(m1, rs, CAL)
        pt.assert_no_overlap(m1)
        p = protocol(vp)
        lk = lock(p, vp, binding=inputs["binding_sha256"])
        self.assertEqual(pt.verify_lock(lk, p, vp, inputs["binding_sha256"], 700), (True, "ok"))


if __name__ == "__main__":
    unittest.main()
