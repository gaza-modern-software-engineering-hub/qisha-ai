"""v1.6 regression tests for the five defects reproduced by independent QA, run through the real ingestion chain (synthetic only)."""
import copy
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common15 import CAL, Ingested, chain, ctx, ev, pt, sn, t, world, bound  # noqa: E402
from test_v15_end_to_end import run_chain  # noqa: E402

TESTS = Path(__file__).resolve().parents[1]


class D1_IngestedArtifactsAreVerified(unittest.TestCase):
    def setUp(self):
        events, self.contexts = world(wd_keys=("p4-a",))
        self.ing = Ingested(self, events + [ev("p1-a", "vle_activity", 6, 6, "a6", 3), ev("p1-a", "vle_activity", 6, 6, "a6", 4)])
        self.d, self.res = self.ing.dir, self.ing.res

    def load(self, **kw):
        return chain.load_ingest_output(self.d, self.res["input_digest"], self.res["processing_record_sha256"], **kw)

    def rewrite(self, name, fn):
        raw = (self.d / name).read_text(encoding="utf-8").splitlines()
        (self.d / name).write_text("\n".join(fn(raw)) + "\n", encoding="utf-8")

    def test_untouched_output_loads_and_is_immutable(self):
        v = self.load()
        self.assertEqual(v.input_digest, self.res["input_digest"])
        events, taint = v
        events.append({"x": 1})
        taint["zz"] = frozenset()
        self.assertEqual(len(v.events), len(self.ing.events))
        self.assertNotIn("zz", v.taint)
        with self.assertRaises(chain.Refused):
            v.input_digest = "x"

    def test_modified_clean_data_is_rejected(self):
        def edit(lines):
            row = json.loads(lines[0]); row["value"] = 999
            return [json.dumps(row, sort_keys=True)] + lines[1:]
        self.rewrite("clean.jsonl", edit)
        with self.assertRaises(chain.Refused) as cm:
            self.load()
        self.assertEqual(str(cm.exception), "ingest_artifact_modified")

    def test_modified_or_removed_taint_is_rejected(self):
        self.rewrite("taint.jsonl", lambda lines: [])  # dropping the taint would turn unknown into zero
        with self.assertRaises(chain.Refused) as cm:
            self.load()
        self.assertEqual(str(cm.exception), "ingest_artifact_modified")

    def test_other_files_extra_or_missing_are_rejected(self):
        for name in ("quarantine.jsonl", "quality-report.json"):
            with self.subTest(name):
                p = self.d / name
                keep = p.read_bytes()
                p.write_bytes(keep + b" ")
                with self.assertRaises(chain.Refused):
                    self.load()
                p.write_bytes(keep)
                self.assertTrue(self.load())
        (self.d / "extra.txt").write_text("x")
        with self.assertRaises(chain.Refused):
            self.load()
        (self.d / "extra.txt").unlink()
        (self.d / "taint.jsonl").unlink()
        with self.assertRaises(chain.Refused):
            self.load()

    def test_consistent_forgery_of_files_and_record_is_caught_by_the_run_result(self):
        # an attacker edits taint AND rewrites the record hashes: only the digest returned by the original run exposes it
        self.rewrite("taint.jsonl", lambda lines: [])
        rec = json.loads((self.d / "processing-record.json").read_text(encoding="utf-8"))
        import hashlib
        rec["outputs"]["taint.jsonl"] = hashlib.sha256((self.d / "taint.jsonl").read_bytes()).hexdigest()
        (self.d / "processing-record.json").write_text(json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
        with self.assertRaises(chain.Refused) as cm:
            self.load()
        self.assertEqual(str(cm.exception), "processing_record_not_the_one_produced")
        self.assertTrue(chain.load_ingest_output(self.d))  # without the anchor a self-consistent forgery cannot be told apart: the anchor is mandatory in the workflow

    def test_directory_must_match_its_recorded_input(self):
        other = self.d.parent / ("0" * 16)
        self.d.rename(other)
        with self.assertRaises(chain.Refused):
            chain.load_ingest_output(other)


class D2_LateRegistrationThroughTheRealIngestionChain(unittest.TestCase):
    def test_registration_version_is_kept_by_ingest_and_cohort_membership_is_preserved(self):
        events, contexts = world(wd_keys=("p4-a",))
        v1 = Ingested(self, events)
        inputs1, snap1, labels1, vp1, _ = run_chain(v1.events, contexts, v1.taint)
        corr = ev("p1-c", "registration", -9, 70, "reg")  # same source grain, corrected and first available on day 70
        v2 = Ingested(self, events + [corr])
        regs = [e for e in v2.events if e["enrollment_key"] == "p1-c" and e["event_type"] == "registration"]
        self.assertEqual(sorted(e["available_time"] for e in regs), [-3, 70])
        self.assertEqual(v2.taint, {})  # a correction of one grain is not a conflict
        self.assertEqual(v2.res["report"]["quarantined"] if "quarantined" in v2.res["report"] else 0, 0)
        inputs2, snap2, labels2, vp2, _ = run_chain(v2.events, contexts, v2.taint)
        self.assertEqual((snap2["identifiers"], snap2["features"], snap2["x_sha256"]), (snap1["identifiers"], snap1["features"], snap1["x_sha256"]))
        self.assertIn("p1-c", snap2["identifiers"])
        row = next(r for r in labels2["rows"] if r["enrollment_key"] == "p1-c")
        self.assertEqual((row["status"], row["label"]), ("ELIGIBILITY_RETRACTED_LATE_EVENT", None))  # visible in the label table only
        self.assertEqual(vp2.manifest["enrollments"]["train"].count("p1-c"), 0)
        self.assertNotEqual(inputs1["binding_sha256"], inputs2["binding_sha256"])
        self.assertTrue(sn.verify_snapshot(snap1, inputs1, v1.events, contexts, v1.taint)[0])

    def test_two_different_registration_grains_are_still_a_conflict(self):
        events, contexts = world()
        ing = Ingested(self, events + [ev("p2-a", "registration", -5, -5, "reg-other")])
        self.assertIn("p2-a", ing.taint)
        self.assertEqual(ing.taint["p2-a"], frozenset(t.EVENT_TYPES) & ing.taint["p2-a"])
        inputs, snap, labels, vp, rows = run_chain(ing.events, contexts, ing.taint)
        self.assertNotIn("p2-a", snap["identifiers"])  # no registration survives: not in any cohort


class D3_LabelsAreBoundToVersionedEvidence(unittest.TestCase):
    def setUp(self):
        self.events, self.contexts = world()
        self.v1 = Ingested(self, self.events)
        self.inputs, self.snap, self.base, self.vp, _ = run_chain(self.v1.events, self.contexts, self.v1.taint)
        late = ev("p1-a", "withdrawal", 50, 400, "w")  # inside the horizon, first reported on day 400
        self.v2 = Ingested(self, self.events + [late])

    def test_unbound_source_change_is_rejected(self):
        with self.assertRaises(sn.Refused) as cm:
            sn.build_labels(self.v2.events, self.contexts, self.snap, taint=self.v2.taint)  # different release, no evidence
        self.assertEqual(str(cm.exception), "unbound_source_change")
        with self.assertRaises(sn.Refused):
            sn.label_evidence(self.snap, self.v2.events, self.contexts, self.v2.taint)
        ev0 = sn.label_evidence(self.snap, self.v1.events, self.contexts, self.v1.taint, ingest_record_sha256=self.v1.res["processing_record_sha256"])
        changed = copy.deepcopy(self.v1.events)
        changed[1]["value"] = 9
        with self.assertRaises(sn.Refused):
            sn.build_labels(changed, self.contexts, self.snap, taint=self.v1.taint, evidence=ev0)
        cx = copy.deepcopy(self.contexts)
        cx["p1-a"]["horizon_day"] = 90
        with self.assertRaises(sn.Refused):
            sn.build_labels(self.v1.events, cx, self.snap, taint=self.v1.taint, evidence=ev0)
        with self.assertRaises(sn.Refused):  # a taint that is not the bound one
            sn.build_labels(self.v1.events, self.contexts, self.snap, taint={"p1-a": frozenset({"withdrawal"})}, evidence=ev0)

    def test_forged_or_foreign_evidence_is_rejected(self):
        ev0 = sn.label_evidence(self.snap, self.v1.events, self.contexts, self.v1.taint)
        forged = dict(ev0, source_version="SYN-v9")
        with self.assertRaises(sn.Refused):
            sn.build_labels(self.v1.events, self.contexts, self.snap, taint=self.v1.taint, evidence=forged)
        events2, contexts2 = world(wd_keys=("p1-b",))
        other_ing = Ingested(self, events2)
        _, snap_other, *_ = run_chain(other_ing.events, contexts2, other_ing.taint)
        with self.assertRaises(sn.Refused):
            sn.build_labels(self.v1.events, self.contexts, snap_other, taint=self.v1.taint, evidence=ev0)

    def new_evidence(self, version="SYN-v2"):
        ev0 = sn.label_evidence(self.snap, self.v1.events, self.contexts, self.v1.taint)
        return sn.label_evidence(self.snap, self.v2.events, self.contexts, self.v2.taint, source_version=version, parent=ev0,
                                 ingest_record_sha256=self.v2.res["processing_record_sha256"]), ev0

    def test_later_evidence_reports_but_never_silently_relabels(self):
        ev1, ev0 = self.new_evidence()
        self.assertEqual((ev1["sequence"], ev1["parent_evidence_sha256"]), (1, ev0["evidence_sha256"]))
        with self.assertRaises(sn.Refused):
            self.new_evidence("SYN-v1")  # not a new version name
        out = sn.build_labels(self.v2.events, self.contexts, self.snap, taint=self.v2.taint, evidence=ev1, base_labels=self.base, later_as_of=500)
        self.assertEqual(out["rows"], self.base["rows"])  # frozen labels preserved
        self.assertEqual([(c["enrollment_key"], c["frozen_label"], c["later_label"], c["applied"]) for c in out["late_corrections"]], [("p1-a", 0, 1, False)])
        self.assertEqual(out["relabeled"], [])
        with self.assertRaises(sn.Refused):  # base labels are mandatory for later evidence
            sn.build_labels(self.v2.events, self.contexts, self.snap, taint=self.v2.taint, evidence=ev1, later_as_of=500)

    def test_relabeling_needs_a_valid_bound_authorization(self):
        ev1, _ = self.new_evidence()
        kw = dict(taint=self.v2.taint, evidence=ev1, base_labels=self.base, later_as_of=500)
        with self.assertRaises(sn.Refused) as cm:
            sn.build_labels(self.v2.events, self.contexts, self.snap, apply_relabel=True, **kw)
        self.assertEqual(str(cm.exception), "unauthorized_relabel")
        auth = {"snapshot_sha256": self.snap["snapshot_sha256"], "base_labels_sha256": self.base["labels_sha256"], "new_evidence_sha256": ev1["evidence_sha256"],
                "authorized_by": "SYNTHETIC-TEST-AUTHORITY", "decision": "RELABEL_APPROVED"}
        for bad in (dict(auth, base_labels_sha256="0" * 64), dict(auth, new_evidence_sha256="1" * 64), dict(auth, decision="HOLD"),
                    dict(auth, authorized_by="TO_BE_SET_BY_OWNER"), dict(auth, snapshot_sha256="2" * 64), {k: v for k, v in auth.items() if k != "decision"}):
            with self.subTest(str(bad)[:50]):
                with self.assertRaises(sn.Refused):
                    sn.build_labels(self.v2.events, self.contexts, self.snap, apply_relabel=True, relabel_authorization=bad, **kw)
        with self.assertRaises(sn.Refused):  # an authorization alone is not an instruction to relabel
            sn.build_labels(self.v2.events, self.contexts, self.snap, relabel_authorization=auth, **kw)
        ok = sn.build_labels(self.v2.events, self.contexts, self.snap, apply_relabel=True, relabel_authorization=auth, **kw)
        self.assertEqual(ok["relabeled"], ["p1-a"])
        self.assertEqual(next(r for r in ok["rows"] if r["enrollment_key"] == "p1-a")["label"], 1)
        self.assertEqual(ok["base_labels_sha256"], self.base["labels_sha256"])
        self.assertNotEqual(ok["labels_sha256"], self.base["labels_sha256"])  # a relabel is a new, traceable table, never an edit of the base
        self.assertEqual(self.base["rows"][0]["label"] in (0, 1, None), True)


class D4_LabelMaturityForPositivesAndNegatives(unittest.TestCase):
    def cx(self, **kw):
        return ctx(**kw)

    def test_positive_is_not_visible_before_horizon_or_label_availability(self):
        events = [ev("e", "registration", -3, -3, "reg"), ev("e", "withdrawal", 50, 50, "w")]
        c = self.cx(label_available_day=160)
        got = {a: t.classify("e", events, c, as_of=a)["state"] for a in (28, 60, 99, 100, 159, 160, 300)}
        self.assertEqual(got, {28: "UNKNOWN_LABEL", 60: "UNKNOWN_LABEL", 99: "UNKNOWN_LABEL", 100: "UNKNOWN_LABEL", 159: "UNKNOWN_LABEL",
                               160: "ELIGIBLE_POSITIVE", 300: "ELIGIBLE_POSITIVE"})
        self.assertEqual(t.classify("e", events, c, as_of=60)["reasons"]["label"], "label_not_yet_observable")
        self.assertEqual(t.classify("e", events, c, as_of=120)["reasons"]["label"], "label_not_yet_available")

    def test_negative_follows_the_same_rule(self):
        events = [ev("n", "registration", -3, -3, "reg")]
        c = self.cx(label_available_day=160)
        got = {a: t.classify("n", events, c, as_of=a)["state"] for a in (60, 100, 159, 160)}
        self.assertEqual(got, {60: "UNKNOWN_LABEL", 100: "UNKNOWN_LABEL", 159: "UNKNOWN_LABEL", 160: "ELIGIBLE_NEGATIVE"})

    def test_unproven_availability_blocks_both(self):
        for name, evs in (("pos", [ev("e", "registration", -3, -3, "reg"), ev("e", "withdrawal", 50, 50, "w")]), ("neg", [ev("e", "registration", -3, -3, "reg")])):
            with self.subTest(name):
                c = self.cx()
                c["label_available_day"] = None
                r = t.classify("e", evs, c, as_of=500)
                self.assertEqual((r["state"], r["label"], r["reasons"]["label"]), ("UNKNOWN_LABEL", None, "label_availability_unproven"))

    def test_through_the_chain_the_early_label_table_has_no_positive(self):
        events, contexts = world(wd_keys=("p1-a",))
        ing = Ingested(self, events)
        inputs, snap, labels, vp, _ = run_chain(ing.events, contexts, ing.taint)
        for early in (60, 99):
            lt = sn.build_labels(ing.events, contexts, snap, label_as_of=early, taint=ing.taint)
            self.assertEqual({r["label"] for r in lt["rows"]}, {None})
        self.assertEqual(next(r for r in labels["rows"] if r["enrollment_key"] == "p1-a")["label"], 1)


class D5_PortableLinkCleanup(unittest.TestCase):
    def test_no_bare_os_rmdir_in_tests_outside_the_helper(self):
        bad = []
        for p in TESTS.rglob("*.py"):
            if "venv" in p.parts or p.name == "test_v16_reproduced_defects.py":
                continue
            lines = p.read_text(encoding="utf-8").splitlines()
            for n, line in enumerate(lines, 1):
                if re.search(r"\bos\.rmdir\(", line) and "os.rmdir(path) if os.path.isdir(path)" not in line:
                    bad.append("%s:%d" % (p.name, n))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
