"""ML-032-B snapshot checks: B-P02, B-N06..B-N09, B-N12/N13, plus v1.4 content-binding, separation and immutability."""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from common import CAL, RIGHTS, bound, ctx, enrollment, ev, sn, t


def world():
    evs = enrollment("e1") + enrollment("e2", wd=40) + enrollment("e3", wd=10)
    return evs, {"e1": ctx(), "e2": ctx(learner="L2"), "e3": ctx(learner="L3")}


def snap_of(evs, cx):
    return sn.build_snapshot(evs, cx, bound(evs, cx))


class Positive(unittest.TestCase):  # B-P02
    def test_future_event_does_not_change_earlier_features_and_replay_is_exact(self):
        evs, cx = world()
        s1 = snap_of(evs, cx)
        later = evs + [ev("e1", "vle_activity", 5, 40, "a5", 9), ev("e1", "vle_activity", 60, 60, "a60", 9), ev("e1", "withdrawal", 70, 70, "w")]
        s2 = snap_of(later, cx)
        self.assertEqual(s1["x_sha256"], s2["x_sha256"])  # model-visible content unchanged by the later release
        self.assertNotEqual(s1["snapshot_sha256"], s2["snapshot_sha256"])  # a new, separately bound snapshot, not a rewrite
        self.assertEqual(s1, snap_of(evs, cx))  # replay: identical X and manifest
        self.assertEqual(s1["identifiers"], ["e1", "e2"])
        self.assertEqual(s1["not_in_cohort"], {"e3": "EXCLUDED_WITHDREW_BEFORE_CUTOFF"})
        self.assertEqual(sn.verify_snapshot(s1, bound(evs, cx), evs, cx), (True, "ok"))
        self.assertTrue(sn.verify_snapshot(s1, bound(later, cx), later, cx)[1].startswith("input_changed:"))  # old snapshot stays bound to its release

    def test_cohort_frozen_before_labels_and_labels_are_a_separate_table(self):
        evs, cx = world()
        s = snap_of(evs, cx)
        lab = sn.build_labels(evs, cx, s)
        self.assertEqual({r["enrollment_key"]: r["label"] for r in lab["rows"]}, {"e1": 0, "e2": 1})
        self.assertEqual(lab["snapshot_sha256"], s["snapshot_sha256"])
        self.assertNotIn("label", json.dumps({k: s[k] for k in ("features", "unknown_reasons", "diagnostics", "identifiers")}))

    def test_late_valid_event_does_not_flip_an_older_decision_but_appears_in_later_label_version(self):
        evs, cx = world()
        evs += [ev("e1", "withdrawal", 12, 70, "wl")]  # happened day 12, first visible day 70
        s = snap_of(evs, cx)
        self.assertIn("e1", s["identifiers"])
        lab = {r["enrollment_key"]: r for r in sn.build_labels(evs, cx, s)["rows"]}
        self.assertEqual(lab["e1"]["status"], "ELIGIBILITY_RETRACTED_LATE_EVENT")
        early = {r["enrollment_key"]: r for r in sn.build_labels(evs, cx, s, label_as_of=60)["rows"]}
        self.assertEqual((early["e1"]["status"], early["e1"]["label_reason"]), ("UNKNOWN_LABEL", "label_not_yet_observable"))

    def test_late_conflicting_registration_does_not_rewrite_frozen_cohort(self):
        evs, cx = world()
        s = snap_of(evs, cx)
        later = evs + [ev("e1", "registration", 0, 60, "reg-late")]
        s2 = snap_of(later, cx)
        self.assertEqual((s["x_sha256"], s["identifiers"]), (s2["x_sha256"], s2["identifiers"]))
        lab = {r["enrollment_key"]: r for r in sn.build_labels(later, cx, s2)["rows"]}
        self.assertEqual(lab["e1"]["status"], "ELIGIBILITY_RETRACTED_LATE_EVENT")


class Separation(unittest.TestCase):
    def test_model_matrix_contains_features_only(self):
        evs, cx = world()
        s = snap_of(evs, cx)
        self.assertEqual(sn.model_matrix(s), [[1, "1/2", 1], [1, "1/2", 1]])
        flat = json.dumps(sn.model_matrix(s))
        for banned in ("e1", "e2", "L1", "P1", "label", "reason"):
            self.assertNotIn(banned, flat)
        self.assertEqual(set(s["features"][0]), set(t.FEATURES))
        self.assertEqual(set(s["diagnostics"][0]), {"presentation_key", "learner_key"})

    def test_label_reasons_and_label_state_never_enter_snapshot_tables(self):
        evs, cx = world()
        s = snap_of(evs, cx)
        for tbl in (s["unknown_reasons"], s["features"], s["diagnostics"]):
            self.assertNotIn("label", json.dumps(tbl))
        evs2 = evs + [ev("e1", "withdrawal", 40, None, "wx")]
        s2 = snap_of(evs2, cx)
        self.assertEqual((s["x_sha256"], s["reasons_sha256"], s["diagnostics_sha256"]), (s2["x_sha256"], s2["reasons_sha256"], s2["diagnostics_sha256"]))
        lab = {r["enrollment_key"]: r for r in sn.build_labels(evs2, cx, s2)["rows"]}
        self.assertEqual(lab["e1"]["label_reason"], "withdrawal_availability_unverified")


class Negative(unittest.TestCase):
    def test_n06_pre_registration_activity_is_excluded_and_logged(self):
        evs, cx = world()
        evs2 = evs + [ev("e1", "vle_activity", -10, -10, "apre", 50)]
        s, base = snap_of(evs2, cx), snap_of(evs, cx)
        self.assertEqual(s["x_sha256"], base["x_sha256"])
        self.assertEqual(s["exclusion_log"]["e1"]["pre_registration_event"], 1)

    def test_n07_label_or_outcome_in_x_refused(self):
        evs, cx = world()
        for field in ("label", "outcome", "final_result", "grade"):
            with self.subTest(field):
                bad = [dict(e, **{field: 1}) if i == 0 else e for i, e in enumerate(evs)]
                s = snap_of(bad, cx)
                self.assertNotIn("e1", s["identifiers"])
                self.assertEqual(s["not_in_cohort"]["e1"], "REJECTED_DEFINITION")

    def test_n08_unverified_availability_leaves_value_unknown(self):
        evs, cx = world()
        evs2 = evs + [ev("e1", "vle_activity", 3, None, "ax", 4)]
        s = snap_of(evs2, cx)
        self.assertIsNone(s["features"][0]["F-T01-ACT-DAYS"])
        self.assertEqual(s["exclusion_log"]["e1"]["unverified_time_event"], 1)

    def test_n09_deadline_alone_creates_no_submission_and_unknown_coverage_abstains(self):
        evs = [e for e in enrollment("e1") if e["event_type"] != "assessment_submission"] + [ev("e1", "assessment_due", 10, 10, "due")]
        s = snap_of(evs, {"e1": ctx()})
        self.assertEqual(s["not_in_cohort"]["e1"], "REJECTED_DEFINITION")
        plain = [e for e in enrollment("e1") if e["event_type"] != "assessment_submission"]
        self.assertIsNone(snap_of(plain, {"e1": ctx(submission_coverage_verified=False)})["features"][0]["F-T01-SUBMITTED"])
        self.assertEqual(snap_of(plain, {"e1": ctx()})["features"][0]["F-T01-SUBMITTED"], 0)

    def test_n12_changed_digest_rights_or_version_invalidates(self):
        evs, cx = world()
        s = snap_of(evs, cx)
        variants = {"schema_sha256": dict(schema=b"altered"), "outcomespec_sha256": dict(outcomespec=b"altered"),
                    "rights_sha256": dict(rights=dict(RIGHTS, authorizing_party="OTHER")), "rights_version": dict(rights=dict(RIGHTS, rights_version="RV-2")),
                    "dataset_version": dict(dataset_version="SYN-v2"), "calendar_sha256": dict(cal={"P1": CAL["P1"]})}
        for k, kw in variants.items():
            with self.subTest(k):
                cur = bound(evs, cx, **kw)
                ok, why = sn.verify_snapshot(s, cur, evs, cx)
                self.assertFalse(ok)
                self.assertTrue(why.startswith("input_changed:"), why)
        mod = bytes(DICT_ALTERED)
        with self.assertRaises(sn.Refused):  # a dictionary that is not v1.1 cannot be bound at all
            bound(evs, cx, dictionary=mod)

    def test_stored_digests_are_not_trusted_content_is_recomputed(self):
        evs, cx = world()
        s = snap_of(evs, cx)
        inputs = bound(evs, cx)
        tam = copy.deepcopy(s)
        tam["features"][0]["F-T01-ACT-DAYS"] = 99
        self.assertEqual(sn.verify_snapshot(tam, inputs, evs, cx), (False, "x_hash_mismatch"))
        regenerated = copy.deepcopy(tam)  # attacker also regenerates every digest consistently
        regenerated["x_sha256"] = sn.sha({"ids": regenerated["identifiers"], "features": regenerated["features"]})
        regenerated["snapshot_sha256"] = sn._snapshot_hash(regenerated)
        self.assertEqual(sn.verify_snapshot(regenerated, inputs, evs, cx), (False, "content_rebuild_mismatch"))
        tam = copy.deepcopy(s)
        tam["snapshot_sha256"] = "0" * 64
        self.assertEqual(sn.verify_snapshot(tam, inputs, evs, cx), (False, "snapshot_hash_mismatch"))
        tam = copy.deepcopy(s)
        tam["diagnostics"][0]["learner_key"] = "Lx"
        self.assertEqual(sn.verify_snapshot(tam, inputs, evs, cx), (False, "side_table_hash_mismatch"))
        # inputs that claim digests of content that is not the supplied content
        self.assertEqual(sn.verify_snapshot(s, inputs, evs[:-1], cx)[1], "current_inputs_not_bound_to_supplied_content")
        with self.assertRaises(sn.Refused):
            sn.build_snapshot(evs[:-1], cx, inputs)
        fake = dict(inputs, input_sha256="f" * 64)
        with self.assertRaises(sn.Refused):  # hand-edited digest breaks the binding
            sn.build_snapshot(evs, cx, fake)

    def test_n13_blocked_number_not_compared_across_versions(self):
        evs, cx = world()
        a = {"inputs": bound(evs, cx), "blocked": True, "value": 1}
        b = {"inputs": bound(evs, cx, dataset_version="SYN-v2"), "blocked": False, "value": 1}
        self.assertEqual(sn.compare_reports(a, b)["result"], "WITHHELD")
        self.assertEqual(sn.compare_reports(a, dict(a))["reason"], "blocked_value")
        self.assertTrue(sn.compare_reports(dict(a, blocked=False), dict(a, blocked=False))["equal"])

    def test_manifest_fields_digest_form_and_seed_type_strict(self):
        evs, cx = world()
        good = bound(evs, cx)
        for bad in (dict(good, seed=True), dict(good, seed="7"), {k: v for k, v in good.items() if k != "seed"}, dict(good, extra=1),
                    dict(good, rights_version=""), dict(good, schema_sha256="A" * 64), dict(good, schema_sha256="abc"), dict(good, dictionary_version="1.0"),
                    dict(good, dataset_version=" x")):
            with self.subTest(str(bad)[:40]):
                with self.assertRaises(sn.Refused):
                    sn.build_snapshot(evs, cx, bad)
        with self.assertRaises(sn.Refused):
            sn.bind_inputs(schema=b"", outcomespec=b"", dictionary=DICT_ALTERED_V10, events=evs, contexts=cx, calendar=CAL, rights=RIGHTS,
                           dataset_version="v", environment_label="e", seed=1)
        with self.assertRaises(sn.Refused):
            bound(evs, cx, rights=dict(RIGHTS, decision="APPROVED"))


class Immutable(unittest.TestCase):
    def test_stored_snapshots_are_write_once_and_tamper_evident(self):
        d = Path(tempfile.mkdtemp(prefix="qisha_snap_"))
        self.addCleanup(shutil.rmtree, d, True)
        evs, cx = world()
        s = snap_of(evs, cx)
        store = sn.SnapshotStore(d)
        self.assertEqual(store.put(s), "WRITTEN")
        self.assertEqual(store.put(s), "UNCHANGED")
        self.assertEqual(store.get(s["snapshot_sha256"]), s)
        forged = copy.deepcopy(s)
        forged["features"][0]["F-T01-SUBMITTED"] = 7
        with self.assertRaises(sn.Refused):
            store.put(forged)  # recomputed hash differs from the claimed one
        forged["x_sha256"] = sn.sha({"ids": forged["identifiers"], "features": forged["features"]})
        forged["snapshot_sha256"] = sn._snapshot_hash(forged)
        self.assertEqual(store.put(forged), "WRITTEN")  # a different snapshot gets a different name; the old one is untouched
        self.assertEqual(store.get(s["snapshot_sha256"]), s)
        path = d / (s["snapshot_sha256"] + ".json")
        path.write_bytes(path.read_bytes().replace(b'"F-T01-SUBMITTED":1', b'"F-T01-SUBMITTED":2', 1))
        with self.assertRaises(sn.Refused):
            store.get(s["snapshot_sha256"])
        planted = sn.SnapshotStore(d / "other")
        (d / "other").mkdir()
        (d / "other" / (s["snapshot_sha256"] + ".json")).write_bytes(b"planted")
        with self.assertRaises(sn.Refused):  # a pre-existing different file under the same name is never replaced
            planted.put(s)
        self.assertEqual((d / "other" / (s["snapshot_sha256"] + ".json")).read_bytes(), b"planted")
        self.assertEqual([p.name for p in (d / "other").iterdir()], [s["snapshot_sha256"] + ".json"])  # temp file removed
        for bad in ("../x", "abc", None, "G" * 64):
            with self.assertRaises(sn.Refused):
                store.get(bad)


DICT_ALTERED_V10 = (Path(__file__).resolve().parents[2] / "contracts" / "feature-dictionary.tsv").read_bytes().replace(b"1.1\t", b"1.0\t")
DICT_ALTERED = DICT_ALTERED_V10

if __name__ == "__main__":
    unittest.main()
