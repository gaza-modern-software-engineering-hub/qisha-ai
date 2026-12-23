"""v1.21: base layer (safe paths, signed contexts, hashed files, event chain), objectives and routing, indexed views, point-in-time datasets."""
import copy
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from q21_testkit import Base, ROOT, SP, WD, World, bs, dt, make_link, ob, sim  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_store as st  # noqa: E402


class SafePaths(Base):
    def test_unsafe_identifiers_are_refused(self):
        for bad in ("../x", "a/b", "a\\b", "", ".hidden", "x" * 97, "a b", None, 5, "a:b"):
            with self.assertRaises(bs.Refused):
                bs.safe_id(bad)

    def test_path_components_cannot_traverse(self):
        fs = bs.FileStore(os.path.join(self.tmp, "fs1"))
        for parts in (("..", "x"), ("a", "..", "b"), ("a/b",), ("",), ("a\\..\\b",)):
            with self.assertRaises(bs.Denied):
                fs.path(*parts)

    def test_files_are_hash_bound_and_altered_files_are_refused(self):
        fs = bs.FileStore(os.path.join(self.tmp, "fs2"))
        fs.write(("d", "a.json"), {"k": 1})
        self.assertEqual(fs.read(("d", "a.json")), {"k": 1})
        p = fs.path("d", "a.json")
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        doc["payload"]["k"] = 2
        with open(p, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc))
        with self.assertRaises(bs.Refused):
            fs.read(("d", "a.json"))
        with open(p, "w", encoding="utf-8") as f:
            f.write("{trunc")
        with self.assertRaises(bs.Refused):
            fs.read(("d", "a.json"))

    def test_exclusive_write_claims_once(self):
        fs = bs.FileStore(os.path.join(self.tmp, "fs3"))
        fs.write(("d", "r.json"), {"a": 1}, exclusive=True)
        with self.assertRaises(FileExistsError):
            fs.write(("d", "r.json"), {"a": 2}, exclusive=True)

    def test_a_link_or_junction_in_the_path_is_refused(self):
        fs = bs.FileStore(os.path.join(self.tmp, "fs4"))
        os.makedirs(os.path.join(self.tmp, "outside"), exist_ok=True)
        fs.write(("real", "a.json"), {"a": 1})
        if not make_link(os.path.join(fs.root, "linked"), os.path.join(self.tmp, "outside")):
            self.skipTest("neither a symbolic link nor a junction can be created here")
        with self.assertRaises(bs.Denied):
            fs.path("linked", "x.json")

    def test_a_link_as_root_is_refused(self):
        os.makedirs(os.path.join(self.tmp, "tgt"), exist_ok=True)
        link = os.path.join(self.tmp, "rootlink")
        if not make_link(link, os.path.join(self.tmp, "tgt")):
            self.skipTest("neither a symbolic link nor a junction can be created here")
        with self.assertRaises(bs.Denied):
            bs.FileStore(link)


class Contexts(Base):
    def test_context_is_immutable_and_forgery_is_detected(self):
        s = bs.Signer(os.urandom(32))
        c = bs.Ctx("T1", "p1", ("institution_requester",), s.sign("T1", "p1", ("institution_requester",)))
        self.assertTrue(s.verify(c))
        with self.assertRaises(AttributeError):
            c.tenant = "T2"
        forged = bs.Ctx("T2", "p1", ("institution_requester",), c._sig)
        self.assertFalse(s.verify(forged))
        escalated = bs.Ctx("T1", "p1", ("institution_requester", "platform_reviewer"), c._sig)
        self.assertFalse(s.verify(escalated))
        self.assertFalse(bs.Signer(os.urandom(32)).verify(c))
        self.assertFalse(s.verify("T1"))


class Chain(Base):
    def test_event_chain_detects_a_rewritten_event(self):
        fs = bs.FileStore(os.path.join(self.tmp, "ch"))
        for i in range(4):
            bs.chain_append(fs, "T1", "E%d" % i, n=i)
        self.assertTrue(bs.chain_verify(fs, "T1"))
        p = fs.path("tenants", "T1", "events", "e00000001.json")
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        doc["payload"]["type"] = "FORGED"
        doc["payload_sha256"] = bs.sha(doc["payload"])  # the file hash is repaired; the chain is not
        with open(p, "w", encoding="utf-8") as f:
            f.write(bs.canon(doc))
        self.assertFalse(bs.chain_verify(fs, "T1"))

    def test_a_removed_event_breaks_the_chain(self):
        fs = bs.FileStore(os.path.join(self.tmp, "ch2"))
        for i in range(3):
            bs.chain_append(fs, "T1", "E", n=i)
        os.remove(fs.path("tenants", "T1", "events", "e00000001.json"))
        self.assertFalse(bs.chain_verify(fs, "T1"))


class Objectives(Base):
    def test_measurement_objectives_never_have_a_model(self):
        for o in ("SKILL_IMPROVEMENT", "ENGAGEMENT_ANALYTICS"):
            with self.assertRaises(bs.Refused):
                ob.prediction_objective(o)
        with self.assertRaises(bs.Refused):
            ob.objective("NOT_AN_OBJECTIVE")

    def test_each_prediction_objective_has_its_own_target(self):
        targets = {n: o["target_id"] for n, o in ob.OBJECTIVES.items() if o["kind"] == "PREDICTION"}
        self.assertEqual(len(set(targets.values())), len(targets))

    def test_target_routing(self):
        self.assertEqual(ob.target_route("qale21-target/withdrawal/1", WD)["status"], "COMPATIBLE")
        self.assertEqual(ob.target_route("qale21-target/non_completion/1", WD)["status"], "INCOMPATIBLE")
        self.assertEqual(ob.target_route("T01_WITHDRAWAL_AFTER_DAY28", WD)["status"], "INCOMPATIBLE")  # OULAD T01 is a different definition
        self.assertEqual(ob.target_route("UPV_INSTITUTIONAL_DROPOUT", WD)["status"], "UNRESOLVED_SEMANTICS")
        self.assertEqual(ob.target_route("nonsense", WD)["status"], "UNKNOWN_TARGET")
        eq = {"T01_WITHDRAWAL_AFTER_DAY28>WITHDRAWAL_RISK": "EVIDENCE-1"}
        self.assertEqual(ob.target_route("T01_WITHDRAWAL_AFTER_DAY28", WD, eq)["status"], "COMPATIBLE_BY_DOCUMENTED_EQUIVALENCE")

    def test_profile_compatibility_is_explicit(self):
        prof = ob.make_profile(["O-ACTIVE-DAYS"], [], pf.DICTIONARY_VERSION, {"O-ACTIVE-DAYS": "std"}, 14.0)
        av = {"O-ACTIVE-DAYS": {"status": "AVAILABLE"}}
        self.assertTrue(ob.profile_compatibility(prof, av, {"O-ACTIVE-DAYS": "std"})["compatible"])
        self.assertIn("required_feature_unavailable:O-ACTIVE-DAYS", ob.profile_compatibility(prof, {"O-ACTIVE-DAYS": {"status": "UNAVAILABLE"}}, {})["reasons"])
        self.assertTrue(any(r.startswith("semantic_signature_differs") for r in ob.profile_compatibility(prof, av, {"O-ACTIVE-DAYS": "other"})["reasons"]))
        bad = dict(prof, dictionary_version="old")
        self.assertIn("dictionary_version_differs", ob.profile_compatibility(bad, av, {"O-ACTIVE-DAYS": "std"})["reasons"])

    def test_attendance_and_lms_clicks_are_never_equated(self):
        self.assertEqual(pf.map_source("LMS_CLICKS", "F-ATTENDANCE-RATE"), "INCOMPATIBLE")
        # the same common feature means different things at an LMS institution and at an attendance institution
        lms = World(self.tmp, "T-L", train=False, sizes=(20, 5, 5))
        att = World(self.tmp, "T-A", train=False, sizes=(30, 3, 3), sp=sim.spec(kind="FACE_TO_FACE", days=10), domains=("FACE_TO_FACE",))
        a = ob.semantic_signatures(lms.P._view("T-L"))["C-PARTICIPATION-DAYS"]
        b = ob.semantic_signatures(att.P._view("T-A"))["C-PARTICIPATION-DAYS"]
        self.assertNotEqual(a, b)


class IndexedViews(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.w = World(cls.tmp, "T-V", train=False, sizes=(25, 5, 5), domains=("VOCATIONAL",), sp=sim.spec(kind="VOCATIONAL", days=20, outcomes=("COMPLETION",)), objective="NON_COMPLETION_RISK")

    def test_fast_availability_equals_the_v120_function(self):
        v = self.w.P._view("T-V")
        profiles = pf.select_profiles(["VOCATIONAL", "ONLINE", "UNIVERSITY", "FACE_TO_FACE"])
        for as_of in (None, 0.0, 5.0, 40.0, 130.0, 1e9):
            self.assertEqual(v.availability(profiles, as_of), pf.availability(self.w.P.canon.view("T-V"), profiles, as_of), "as_of=%s" % as_of)

    def test_indexed_records_equal_the_store_view(self):
        v, raw = self.w.P._view("T-V"), self.w.P.canon.view("T-V")
        lid = self.w.ids[1][0]
        for ent, where in (("attendance_event", {"learner_id": lid}), ("enrollment", {"learner_id": lid}), ("training_session", {"course_id": "C-T-V-1"}), ("assessment", {"course_id": "C-T-V-1"}),
                           ("outcome_event", {"learner_id": lid, "outcome_type": "COMPLETION"})):
            self.assertEqual(v.records(ent, available_at=150.0, **where), raw.records(ent, available_at=150.0, **where))

    def test_revoked_learners_and_sources_disappear_from_the_view(self):
        raw = self.w.P.canon.view("T-V")
        lid = self.w.ids[1][0]
        v = dt.FilteredView(raw, revoked_sources=["register"], revoked_learners=[lid])
        self.assertEqual(v.records("attendance_event"), [])
        self.assertEqual(v.records("enrollment", learner_id=lid), [])
        self.assertTrue(v.records("enrollment"))


def tiny_store(outcomes, extra=()):
    store = st.CanonicalStore()
    env = {"tenant_id": "T", "source_id": "s", "source_version": "1", "provenance": {}, "rights_context": "SYNTHETIC_ONLY", "coverage_status": "OBSERVED"}
    store.ingest("enrollment", dict(env, learner_id="L1", course_id="C1", enrolled_at=0.0, engagement_coverage="OBSERVED", event_time=0.0, availability_time=0.0), "T")
    for t in (1.0, 3.0, 20.0):
        store.ingest("engagement_event", dict(env, learner_id="L1", course_id="C1", kind="LMS_ACTIVITY", count=2, event_time=t, availability_time=t), "T")
    for o in outcomes:
        store.ingest("outcome_event", dict(env, learner_id="L1", course_id="C1", outcome_type="WITHDRAWAL", **o), "T")
    for entity, rec in extra:
        store.ingest(entity, dict(env, **rec), "T")
    return dt.FilteredView(store.view("T"))


def mature(version, value, event, avail, maturity="MATURE"):
    return {"value": value, "outcome_version": version, "maturity": maturity, "event_time": event, "availability_time": avail}


class PointInTime(Base):
    def rows(self, view, known, **kw):
        return dt.build_rows(view, WD, ["ONLINE"], 10.0, known, now=known, **kw)

    def test_only_mature_outcomes_after_the_prediction_are_labels(self):
        rows, _, excl = self.rows(tiny_store([mature(1, True, 50.0, 55.0)]), 100.0)
        self.assertEqual([r["label"] for r in rows], [1])
        pend, _, e2 = self.rows(tiny_store([mature(1, True, 50.0, 55.0, "PENDING")]), 100.0)
        self.assertEqual(pend, [])
        self.assertIn("outcome_pending", e2)
        early, _, e3 = self.rows(tiny_store([mature(1, True, 5.0, 6.0)]), 100.0)  # withdrew before the prediction time: not a prediction target
        self.assertEqual(early, [])
        self.assertIn("outcome_not_after_prediction", e3)

    def test_a_late_arriving_outcome_is_absent_until_it_is_available(self):
        v = tiny_store([mature(1, True, 50.0, 90.0)])
        self.assertEqual(self.rows(v, 80.0)[0], [])
        self.assertEqual([r["label"] for r in self.rows(v, 95.0)[0]], [1])

    def test_a_correction_supersedes_only_when_it_is_available(self):
        v = tiny_store([mature(1, True, 50.0, 55.0), mature(2, False, 50.0, 200.0)])
        self.assertEqual(self.rows(v, 100.0)[0][0]["label"], 1)
        r = self.rows(v, 250.0)[0][0]
        self.assertEqual((r["label"], r["outcome_version"]), (0, 2))

    def test_a_pending_version_superseded_by_a_mature_one(self):
        v = tiny_store([mature(1, False, 20.0, 20.0, "PENDING"), mature(2, True, 50.0, 60.0)])
        self.assertEqual(self.rows(v, 40.0, include_unlabelled=True)[0][0]["label_status"], "PENDING")
        self.assertEqual(self.rows(v, 70.0)[0][0]["label"], 1)

    def test_features_cannot_see_records_after_the_cutoff(self):
        a = self.rows(tiny_store([mature(1, True, 50.0, 55.0)]), 100.0)[0][0]
        b = self.rows(tiny_store([mature(1, True, 50.0, 55.0)], extra=[("engagement_event", {"learner_id": "L1", "course_id": "C1", "kind": "LMS_ACTIVITY", "count": 9, "event_time": 30.0,
                                                                                         "availability_time": 30.0})]), 100.0)[0][0]
        self.assertEqual(a["features"], b["features"])
        self.assertEqual(a["snapshot_sha"], b["snapshot_sha"])

    def test_a_record_that_arrives_late_does_not_enter_an_earlier_cutoff(self):
        a = self.rows(tiny_store([mature(1, True, 50.0, 55.0)]), 100.0)[0][0]
        late = tiny_store([mature(1, True, 50.0, 55.0)], extra=[("engagement_event", {"learner_id": "L1", "course_id": "C1", "kind": "LMS_ACTIVITY", "count": 9, "event_time": 4.0,
                                                                                      "availability_time": 60.0})])
        b = self.rows(late, 100.0)[0][0]
        self.assertEqual(a["features"], b["features"])  # arrived at 60, after the cut-off at 10

    def test_partition_enforces_time_and_learner_isolation(self):
        def row(l, as_of, avail):
            return {"learner_id": l, "course_id": "C", "as_of": as_of, "outcome_available_at": avail, "label": 1, "snapshot_sha": "x", "outcome_version": 1}
        rows = [row("A", 10, 20), row("B", 12, 90), row("A", 150, 160), row("C", 150, 160), row("D", 90, 95)]
        dev, ev, ex = dt.partition(rows, {"dev_cutoff": 100, "eval_from": 120, "eval_to": 200})
        self.assertEqual({r["learner_id"] for r in dev}, {"A", "B", "D"})
        self.assertEqual([r["learner_id"] for r in ev], ["C"])  # A is in development: excluded
        self.assertEqual(ex["learner_in_development"], 1)
        self.assertTrue(all(r["outcome_available_at"] <= 100 for r in dev))
        with self.assertRaises(bs.Refused):
            dt.partition(rows, {"dev_cutoff": 100, "eval_from": 100, "eval_to": 200})
        with self.assertRaises(bs.Refused):
            dt.partition(rows, {"dev_cutoff": 100, "eval_from": 120})

    def test_fingerprint_and_diff_follow_labels(self):
        a = self.rows(tiny_store([mature(1, True, 50.0, 55.0)]), 100.0)[0]
        b = self.rows(tiny_store([mature(1, True, 50.0, 55.0), mature(2, False, 50.0, 70.0)]), 100.0)[0]
        self.assertNotEqual(dt.fingerprint(a), dt.fingerprint(b))
        d = dt.diff_rows(a, b)
        self.assertEqual((d["label_changed"], d["outcome_version_changed"]), (1, 1))

    def test_rows_are_never_built_from_predictions(self):
        import inspect
        src = inspect.getsource(dt.build_rows)
        self.assertNotIn("score_pipeline", src)
        self.assertNotIn(".predict(", src)
        self.assertNotIn("predictions", src)


if __name__ == "__main__":
    unittest.main()
