"""v1.4 Task 1: regression tests, one group per reported ML-031-B defect (D1..D8). Synthetic data only."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline_helpers as h  # noqa: E402

ingest = h.ingest
SENT = "SECRET-KEY-7731"



def rm_link(path):
    """Remove a symlink or junction without following it, on Windows and POSIX (never recurses into the target)."""
    try:
        if os.path.islink(path):
            os.unlink(path)
        elif os.path.lexists(path):
            os.rmdir(path) if os.path.isdir(path) else os.remove(path)
    except OSError:
        pass


class Base(unittest.TestCase):
    def tmp(self):
        d = tempfile.mkdtemp(prefix="qisha_v14_")
        self.addCleanup(shutil.rmtree, d, True)
        return Path(d)

    def go(self, records, family="enrollment", **kw):
        base = self.tmp()
        h.make_release(base / "rel", family, records, **kw)
        res = ingest.run(base / "rel", base / "out")
        return res, base

    def clean(self, res, base):
        d = base / "out" / res["output_dir"]
        return [json.loads(x) for x in (d / "clean.jsonl").read_text(encoding="utf-8").splitlines() if x], \
               [json.loads(x) for x in (d / "quarantine.jsonl").read_text(encoding="utf-8").splitlines() if x]

    def junction(self, link, target):
        if os.name == "nt":
            ok = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0
        else:
            try:
                os.symlink(target, link, target_is_directory=True)
                ok = True
            except OSError:
                ok = False
        if not ok:
            self.skipTest("link creation refused by host (NOT_RUN)")
        self.addCleanup(self._unlink, link)

    @staticmethod
    def _unlink(link):
        rm_link(link)

    def assertAborted(self, res, code):
        self.assertEqual(res["status"], "ABORTED", res)
        self.assertEqual(res["error"]["code"], code, res)


class D1_ActivityOfInvalidRegistration(Base):
    def test_activity_of_a_chronologically_invalid_registration_never_enters_clean(self):
        res, base = self.go([h.ev("e1", "registration", 5, 1, "g-reg"), h.ev("e1", "vle_activity", 6, 6, "g-a", 3),
                             h.ev("e1", "withdrawal", 40, 40, "g-w"), h.ev("e2", "registration", 0, 0, "g-reg"), h.ev("e2", "vle_activity", 1, 1, "g-a", 1)])
        clean, quar = self.clean(res, base)
        self.assertEqual({r["enrollment_key"] for r in clean}, {"e2"})
        self.assertEqual(sorted(q["code"] for q in quar), ["E-REGISTRATION-INVALID", "E-REGISTRATION-INVALID", "E-TIME-ORDER"])

    def test_no_registration_at_all_is_still_an_orphan(self):
        res, base = self.go([h.ev("e1", "vle_activity", 6, 6, "g-a", 3), h.ev("e2", "registration", 0, 0, "g", None)])
        self.assertEqual(res["report"]["errors_by_code"], {"E-ORPHAN": 1})


class D2_ConflictingRegistrations(Base):
    def test_conflicting_registrations_are_all_quarantined_with_their_dependents(self):
        recs = [h.ev("e1", "registration", 0, 0, "g-reg-a"), h.ev("e1", "registration", 3, 3, "g-reg-b"), h.ev("e1", "vle_activity", 5, 5, "g-a", 2),
                h.ev("e2", "registration", 0, 0, "g-reg"), h.ev("e2", "vle_activity", 1, 1, "g-a", 2)]
        res, base = self.go(recs)
        clean, quar = self.clean(res, base)
        self.assertEqual({r["enrollment_key"] for r in clean}, {"e2"})
        self.assertEqual(res["report"]["errors_by_code"], {"E-REGISTRATION-CONFLICT": 2, "E-REGISTRATION-INVALID": 1})

    def test_identical_replay_of_one_registration_is_not_a_conflict(self):
        res, base = self.go([h.ev("e1", "registration", 0, 0, "g"), h.ev("e1", "registration", 0, 0, "g")])
        self.assertEqual(res["report"]["errors_by_code"], {})
        self.assertEqual(res["report"]["identical_duplicates"], 1)

    def test_same_content_different_grain_is_still_a_conflict(self):
        res, _ = self.go([h.ev("e1", "registration", 0, 0, "g1"), h.ev("e1", "registration", 0, 0, "g2")])
        self.assertEqual(res["report"]["errors_by_code"], {"E-REGISTRATION-CONFLICT": 2})


class D3_D4_PathSafety(Base):
    def test_link_as_release_root_refused(self):
        base = self.tmp()
        real = h.make_release(base / "real", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        self.junction(base / "rel", real)
        self.assertAborted(ingest.run(base / "rel", base / "out"), "E-ROOT-REFUSED")
        self.assertFalse((base / "out").exists())

    def test_link_as_output_root_refused_and_outside_target_untouched(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        outside = self.tmp()
        (outside / "victim.txt").write_text("keep", encoding="utf-8")
        self.junction(base / "out", outside)
        self.assertAborted(ingest.run(rel, base / "out"), "E-OUTPUT-PATH-REFUSED")
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["victim.txt"])

    def test_preexisting_link_at_target_or_tmp_name_never_followed_modified_or_deleted(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        first = ingest.run(rel, base / "out")
        name = first["output_dir"]
        shutil.rmtree(base / "out" / name)
        outside = self.tmp()
        (outside / "victim.txt").write_text("keep", encoding="utf-8")
        self.junction(base / "out" / name, outside)
        self.assertAborted(ingest.run(rel, base / "out"), "E-OUTPUT-PATH-REFUSED")
        self.assertEqual((outside / "victim.txt").read_text(encoding="utf-8"), "keep")
        rm_link(base / "out" / name)
        self.junction(base / "out" / (name + ".tmp"), outside)  # the old implementation emptied "<name>.tmp"
        res = ingest.run(rel, base / "out")
        self.assertEqual(res["status"], "WRITTEN")
        self.assertEqual((outside / "victim.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["victim.txt"])

    def test_roots_outside_workspace_nested_or_malformed_are_refused_typed(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        ws = base / "ws"
        ws.mkdir()
        self.assertAborted(ingest.run(rel, ws / "out", workspace=ws), "E-ROOT-REFUSED")  # release outside the declared workspace
        self.assertAborted(ingest.run(rel, rel / "out"), "E-ROOT-REFUSED")  # output inside the release tree
        self.assertAborted(ingest.run(base, rel), "E-ROOT-REFUSED")  # release contains the output tree
        for bad in (None, 5, b"x", "", "a\x00b", ["x"]):
            with self.subTest(repr(bad)):
                self.assertAborted(ingest.run(bad, base / "out"), "E-ROOT-REFUSED")
                self.assertAborted(ingest.run(rel, bad), "E-ROOT-REFUSED")
        self.assertEqual(sorted(p.name for p in base.iterdir()), ["rel", "ws"])

    def test_link_file_listed_in_manifest_refused(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        outside = self.tmp()
        self.junction(rel / "extra", outside)
        self.assertAborted(ingest.run(rel, base / "out"), "E-PATH-REFUSED")


class D5_PurposeAndActionRights(Base):
    def test_receipt_for_other_purpose_or_action_grants_nothing(self):
        recs = [h.ev("e1", "registration", 0, 0, "g")]
        for over, code in (({"purpose": "something_else"}, "E-RIGHTS-PURPOSE"), ({"action": "redacted_evidence"}, "E-RIGHTS-ACTION")):
            with self.subTest(over):
                res, base = self.go(recs, rights_over=over)
                self.assertAborted(res, code)
                self.assertFalse((base / "out").exists())

    def test_caller_purpose_and_action_must_match_the_receipt(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        self.assertAborted(ingest.run(rel, base / "out", purpose="research_training"), "E-RIGHTS-PURPOSE")
        self.assertAborted(ingest.run(rel, base / "out", action="inventory"), "E-RIGHTS-ACTION")
        self.assertAborted(ingest.run(rel, base / "out", purpose=""), "E-RIGHTS-PURPOSE")
        self.assertAborted(ingest.run(rel, base / "out", action=None), "E-RIGHTS-PURPOSE")
        self.assertAborted(ingest.run(rel, base / "out", action="publish"), "E-RIGHTS-ACTION")
        self.assertEqual(ingest.run(rel, base / "out")["status"], "WRITTEN")

    def test_non_synthetic_decision_still_refused(self):
        res, _ = self.go([h.ev("e1", "registration", 0, 0, "g")], rights_over={"decision": "APPROVED"})
        self.assertEqual(res["status"], "ABORTED")


class D6_NestedDatasetValidation(Base):
    def test_bad_nested_record_aborts_with_index_and_field_before_any_write(self):
        recs = [h.ev("e1", "registration", 0, 0, "g"), dict(h.ev("e1", "vle_activity", 1, 1, "g2", 1), event_time=True)]
        res, base = self.go(recs)
        self.assertAborted(res, "E-DATA-SCHEMA")
        self.assertEqual(res["error"]["index"], 1)
        self.assertIn("records[1]", res["error"]["field"])
        self.assertFalse((base / "out").exists())

    def test_wrong_family_record_inside_dataset_aborts(self):
        res, _ = self.go([h.ms("p", "skill_post", "post", "wide", "1")], family="enrollment")
        self.assertAborted(res, "E-DATA-SCHEMA")

    def test_family_missing_or_not_a_string_is_a_typed_abort(self):
        for doc in ({"records": [{}]}, {"family": ["enrollment"], "records": [{}]}, [1], {"family": 5, "records": []}):
            with self.subTest(repr(doc)[:40]):
                base = self.tmp()
                rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")], files={"data/r.json": doc})
                self.assertAborted(ingest.run(rel, base / "out"), "E-DATA-SCHEMA")


class D7_NoIdentifierLeakage(Base):
    def test_file_names_never_reach_errors_quarantine_or_logs(self):
        name = "data/%s.json" % SENT
        ds = {"family": "enrollment", "records": [h.ev("e1", "vle_activity", 1, 1, "g", 1)]}
        res, base = self.go(None, files={name: ds})
        clean, quar = self.clean(res, base)
        self.assertNotIn(SENT, json.dumps(res) + json.dumps(quar))
        self.assertEqual(quar[0]["file"], "file-000000")
        # error paths: digest mismatch, size mismatch, missing file, refused path, unexpected file
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", None, files={name: ds}, raw_override={name: b'{"family":"enrollment","records":[]}\n'})
        r = ingest.run(rel, base / "out")
        self.assertEqual(r["status"], "ABORTED")
        self.assertNotIn(SENT, json.dumps(r))
        (rel / "data" / ("x" + SENT + ".json")).write_bytes(b"{}")
        r = ingest.run(rel, base / "out")
        self.assertEqual((r["error"]["code"], r["error"]["file"]), ("E-UNEXPECTED-FILE", "unlisted"))
        self.assertNotIn(SENT, json.dumps(r))
        base2 = self.tmp()
        h.make_release(base2 / "rel", "enrollment", None, files={"data/../" + SENT + ".json": ds})
        r = ingest.run(base2 / "rel", base2 / "out")
        self.assertNotIn(SENT, json.dumps(r))
        self.assertEqual(r["error"]["code"], "E-PATH-REFUSED")

    def test_output_names_are_only_digest_and_fixed_names(self):
        res, base = self.go([h.ev(SENT, "registration", 0, 0, SENT)])
        names = {p.relative_to(base / "out").as_posix() for p in (base / "out").rglob("*")}
        self.assertNotIn(SENT, " ".join(names))
        self.assertEqual({n.split("/")[-1] for n in names if "/" in n}, {"clean.jsonl", "quarantine.jsonl", "taint.jsonl", "quality-report.json", "processing-record.json"})


class D9_QuarantineIsNotZero(Base):
    """A quarantined record must never look like 'nothing happened': the affected (enrollment, event type) is tainted for downstream."""
    def taint(self, res, base):
        d = base / "out" / res["output_dir"]
        return [json.loads(x) for x in (d / "taint.jsonl").read_text(encoding="utf-8").splitlines() if x]

    def test_every_quarantine_path_records_a_taint_pair_and_the_report_stays_value_free(self):
        recs = [h.ev("e1", "registration", 0, 0, "g"), h.ev("e1", "vle_activity", 1, 1, "a1", 1, transport="T1"), h.ev("e1", "vle_activity", 1, 1, "a1", 1, transport="T2"),
                h.ev("e2", "registration", 0, 0, "g"), h.ev("e2", "vle_activity", 1, 1, "a1", 1), h.ev("e2", "vle_activity", 1, 1, "a1", 2),
                h.ev("e3", "registration", 5, 1, "g"), h.ev("e3", "assessment_submission", 6, 6, "s", 1), h.ev("e4", "vle_activity", 1, 1, "a", 1),
                h.ev("e5", "registration", 5, 5, "g"), h.ev("e5", "withdrawal", 2, 2, "w")]
        res, base = self.go(recs)
        pairs = {(r["enrollment_key"], r["event_type"]) for r in self.taint(res, base)}
        self.assertEqual(pairs, {("e1", "vle_activity"), ("e2", "vle_activity"), ("e3", "registration"), ("e3", "assessment_submission"),
                                 ("e4", "vle_activity"), ("e5", "withdrawal")})
        self.assertNotIn("_taint", json.dumps(res["report"]))
        self.assertNotIn("e1", json.dumps(res["report"]))

    def test_clean_replays_have_no_taint_and_measurement_has_an_empty_file(self):
        res, base = self.go([h.ev("e1", "registration", 0, 0, "g"), h.ev("e1", "vle_activity", 1, 1, "a", 1), h.ev("e1", "vle_activity", 1, 1, "a", 1)])
        self.assertEqual(self.taint(res, base), [])
        res, base = self.go([h.ms("p", "skill_post", "post", "wide", "1")], family="measurement", domains=h.DOMAINS)
        self.assertEqual(self.taint(res, base), [])


class D8_TypedFailClosed(Base):
    def test_io_failure_returns_typed_error_and_leaves_no_partial_output(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        real = Path.write_bytes

        def boom(self, data):
            if self.name == "quarantine.jsonl":
                raise PermissionError(13, "denied for " + SENT)
            return real(self, data)
        Path.write_bytes = boom
        try:
            res = ingest.run(rel, base / "out")
        finally:
            Path.write_bytes = real
        self.assertAborted(res, "E-IO-ERROR")
        self.assertNotIn(SENT, json.dumps(res))
        self.assertEqual([p.name for p in (base / "out").iterdir()], [])  # tmp removed, target never created

    def test_unexpected_defect_fails_closed_with_no_message(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        orig = ingest.process_enrollment
        ingest.process_enrollment = lambda items: (_ for _ in ()).throw(KeyError(SENT))
        try:
            res = ingest.run(rel, base / "out")
        finally:
            ingest.process_enrollment = orig
        self.assertAborted(res, "E-INTERNAL")
        self.assertNotIn(SENT, json.dumps(res))
        self.assertFalse((base / "out").exists())

    def test_release_files_that_are_directories_or_unreadable_are_typed(self):
        base = self.tmp()
        rel = base / "rel"
        (rel / "release.json").mkdir(parents=True)
        self.assertAborted(ingest.run(rel, base / "out"), "E-IO-ERROR")
        self.assertAborted(ingest.run(base / "missing", base / "out"), "E-ROOT-REFUSED" if False else "E-MISSING-FILE")
        f = base / "afile"
        f.write_text("x", encoding="utf-8")
        self.assertAborted(ingest.run(f, base / "out"), "E-MISSING-FILE")

    def test_all_new_codes_registered_and_abort_set_consistent(self):
        for c in ("E-REGISTRATION-CONFLICT", "E-REGISTRATION-INVALID", "E-RIGHTS-PURPOSE", "E-RIGHTS-ACTION", "E-IO-ERROR", "E-INTERNAL",
                  "E-ROOT-REFUSED", "E-OUTPUT-PATH-REFUSED"):
            self.assertIn(c, ingest.CODES)
        self.assertTrue(ingest.BATCH_ABORT <= ingest.CODES)


if __name__ == "__main__":
    unittest.main()
