"""ML-031-B tests: B-P01 and B-N01..B-N05 plus time, strict-type, quarantine, idempotence and safe-output checks.
Synthetic data only. Test names carry the case id."""
import hashlib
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
FIX = h.ROOT / "fixtures" / "synthetic" / "pipeline"
SENTINEL = "SECRET-KEY-7731"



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
        d = tempfile.mkdtemp(prefix="qisha_pipe_")
        self.addCleanup(shutil.rmtree, d, True)
        return Path(d)

    def run_records(self, family, records, domains=None, **kw):
        base = self.tmp()
        h.make_release(base / "rel", family, records, domains=domains, **kw)
        out = base / "out"
        return ingest.run(base / "rel", out), out

    def rows(self, out, name):
        d = next(out.iterdir())
        return [json.loads(x) for x in (d / name).read_text(encoding="utf-8").splitlines() if x]

    def codes(self, res):
        return res["report"]["errors_by_code"]

    def assertAborted(self, res, code, out=None):
        self.assertEqual(res["status"], "ABORTED", res)
        self.assertEqual(res["error"]["code"], code)
        if out is not None:
            self.assertFalse(out.exists() and any(out.iterdir()), "durable write happened before abort")


class FixtureIntegrity(Base):
    def test_fixture_hashes_fail_closed(self):
        lines = (FIX / "fixture-hashes.tsv").read_text(encoding="utf-8").splitlines()[1:]
        listed = {}
        for ln in lines:
            p, d = ln.split("\t")
            listed[p] = d
            self.assertEqual(hashlib.sha256((FIX / p).read_bytes()).hexdigest(), d, p)
        actual = {p.relative_to(FIX).as_posix() for p in FIX.rglob("*") if p.is_file() and p.name != "fixture-hashes.tsv"}
        self.assertEqual(actual, set(listed))


class PositiveB_P01(Base):
    def test_B_P01_enrollment_fixture_key_and_fate(self):
        out = self.tmp()
        r = ingest.run(FIX / "positive-enrollment", out)
        self.assertEqual(r["status"], "WRITTEN")
        rep = r["report"]
        self.assertEqual((rep["records_read"], rep["clean"], rep["quarantined"], rep["rejected"]), (7, 6, 0, 0))
        self.assertEqual(rep["identical_duplicates"], 1)
        keys = [(x["enrollment_key"], x["event_type"], x["source_grain_key"]) for x in self.rows(out, "clean.jsonl")]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), len(set(keys)))

    def test_B_P01_replay_is_byte_identical_and_does_not_double(self):
        out = self.tmp()
        a = ingest.run(FIX / "positive-enrollment", out)
        before = {p.name: p.read_bytes() for p in next(out.iterdir()).iterdir()}
        b = ingest.run(FIX / "positive-enrollment", out)
        self.assertEqual((a["status"], b["status"]), ("WRITTEN", "UNCHANGED"))
        self.assertEqual(len(list(out.iterdir())), 1)
        self.assertEqual(before, {p.name: p.read_bytes() for p in next(out.iterdir()).iterdir()})
        self.assertEqual(a["report"], b["report"])

    def test_B_P01_identical_replayed_record_does_not_multiply(self):
        rec = h.ev("e1", "registration", 0, 0, "g")
        one, _ = self.run_records("enrollment", [rec])
        many, _ = self.run_records("enrollment", [rec, dict(rec), dict(rec)])
        self.assertEqual(many["report"]["clean"], 1)
        self.assertEqual(many["report"]["identical_duplicates"], 2)
        self.assertEqual(one["report"]["clean"], many["report"]["clean"])

    def test_B_P01_wide_and_tidy_meet_only_after_grain_domain_and_instrument(self):
        out = self.tmp()
        r = ingest.run(FIX / "positive-measurement", out)
        self.assertEqual(r["status"], "WRITTEN")
        rows = {x["participant_key"]: x for x in self.rows(out, "clean.jsonl")}
        self.assertEqual(rows["p1"]["representations"], ["tidy", "wide"])
        self.assertEqual(rows["p1"]["value"], "50")
        self.assertEqual(r["report"]["clean"], 4)

    def test_B_P01_missing_is_not_zero(self):
        out = self.tmp()
        r = ingest.run(FIX / "positive-measurement", out)
        rows = {x["participant_key"]: x for x in self.rows(out, "clean.jsonl")}
        self.assertIsNone(rows["p2"]["value"])
        self.assertEqual(rows["p3"]["value"], "0")
        self.assertEqual((r["report"]["missing_value"], r["report"]["zero_value"]), (1, 1))
        rep = ingest.run(FIX / "positive-enrollment", self.tmp())["report"]
        self.assertEqual((rep["missing_value"], rep["zero_value"]), (1, 1))

    def test_B_P01_golden_output_digests(self):
        out = self.tmp()
        r = ingest.run(FIX / "positive-enrollment", out)
        d = next(out.iterdir())
        proc = json.loads((d / "processing-record.json").read_text(encoding="utf-8"))
        self.assertEqual(proc["input_digest"], r["input_digest"])
        self.assertEqual(proc["pipeline_version"], ingest.PIPELINE_VERSION)
        self.assertEqual(proc["outputs"]["clean.jsonl"], hashlib.sha256((d / "clean.jsonl").read_bytes()).hexdigest())

    def test_B_P01_record_order_does_not_change_outputs(self):
        recs = h.enrollment_positive()
        a, oa = self.run_records("enrollment", recs)
        b, ob = self.run_records("enrollment", list(reversed(recs)))
        for name in ("clean.jsonl", "quality-report.json"):
            self.assertEqual((next(oa.iterdir()) / name).read_bytes(), (next(ob.iterdir()) / name).read_bytes())

    def test_B_P01_reproducible_in_a_separate_process(self):
        out1, out2 = self.tmp(), self.tmp()
        ingest.run(FIX / "positive-enrollment", out1)
        code = ("import sys;sys.path.insert(0,r'%s');import pipeline_helpers as h;"
                "print(h.ingest.run(r'%s', r'%s')['input_digest'])" % (Path(__file__).resolve().parent, FIX / "positive-enrollment", out2))
        p = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(next(out1.iterdir()).name, next(out2.iterdir()).name)
        self.assertEqual((next(out1.iterdir()) / "clean.jsonl").read_bytes(), (next(out2.iterdir()) / "clean.jsonl").read_bytes())


class NegativeB_N01(Base):
    def abort(self, mutate, code):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        mutate(rel)
        out = base / "out"
        self.assertAborted(ingest.run(rel, out), code, out)

    def test_B_N01_digest_mismatch(self):
        self.abort(lambda r: (r / "data" / "records.json").write_bytes((r / "data" / "records.json").read_bytes() + b" "), "E-SIZE-MISMATCH")

    def test_B_N01_same_size_changed_byte_digest_mismatch(self):
        def m(r):
            p = r / "data" / "records.json"
            b = bytearray(p.read_bytes())
            b[b.index(b"e1")] = ord("f")
            p.write_bytes(bytes(b))
        self.abort(m, "E-DIGEST-MISMATCH")

    def _edit(self, name, **ch):
        def m(r):
            d = json.loads((r / name).read_text(encoding="utf-8"))
            d.update(ch)
            (r / name).write_bytes(h.enc(d))
        return m

    def test_B_N01_rights_mismatch_variants(self):
        for ch in ({"rights_version": "RV-2"}, {"version": "v2"}, {"source_id": "OTHER"}, {"decision": "METADATA_ONLY"},
                   {"decision": "READY_FOR_G_ML_02_EVALUATION"}, {"decision": "HOLD"}):
            with self.subTest(ch=ch):
                self.abort(self._edit("rights.json", **ch), "E-RIGHTS-MISMATCH")

    def test_B_N01_release_not_synthetic_or_bad_schema(self):
        self.abort(self._edit("release.json", data_kind="REAL"), "E-NOT-SYNTHETIC")
        self.abort(self._edit("release.json", extra="x"), "E-RELEASE-SCHEMA")
        self.abort(self._edit("rights.json", extra="x"), "E-RIGHTS-SCHEMA")

    def test_B_N01_unexpected_missing_and_refused_paths(self):
        self.abort(lambda r: (r / "data" / "extra.json").write_bytes(b"{}"), "E-UNEXPECTED-FILE")
        self.abort(lambda r: (r / "data" / "records.json").unlink(), "E-MISSING-FILE")
        for bad in ("../x.json", "/abs.json", "C:/x.json", "data/../r.json", "release.json", "m.pkl"):
            with self.subTest(bad=bad):
                def m(r, bad=bad):
                    d = json.loads((r / "release.json").read_text(encoding="utf-8"))
                    d["files"][0]["path"] = bad
                    (r / "release.json").write_bytes(h.enc(d))
                self.abort(m, "E-PATH-REFUSED")

    def test_B_N01_missing_release_dir_and_files(self):
        out = self.tmp() / "out"
        self.assertAborted(ingest.run(self.tmp() / "nope", out), "E-MISSING-FILE", out)
        empty = self.tmp()
        self.assertAborted(ingest.run(empty, out), "E-MISSING-FILE", out)

    def test_B_N01_link_inside_release_refused(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        outside = self.tmp()
        link = rel / "lnk"
        made = False
        if os.name == "nt":
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True).returncode == 0
        else:
            try:
                os.symlink(outside, link, target_is_directory=True)
                made = True
            except OSError:
                pass
        if not made:
            self.skipTest("link creation refused by host (NOT_RUN)")
        self.addCleanup(rm_link, link)
        self.assertAborted(ingest.run(rel, base / "out"), "E-PATH-REFUSED", base / "out")


class NegativeB_N02(Base):
    def raw(self, raw, code):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")], raw_override={"data/records.json": raw})
        out = base / "out"
        self.assertAborted(ingest.run(rel, out), code, out)

    def test_B_N02_duplicate_json_key(self):
        self.raw(b'{"family":"enrollment","family":"enrollment","records":[]}', "E-DUPLICATE-KEY")
        rec = ('{"enrollment_key":"e1","enrollment_key":"e2","event_type":"registration","event_time":0,"available_time":0,'
               '"source_grain_key":"g","value":null}')
        self.raw(('{"family":"enrollment","records":[%s]}' % rec).encode(), "E-DUPLICATE-KEY")

    def test_B_N02_duplicate_key_in_release_manifest(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        txt = (rel / "release.json").read_text(encoding="utf-8").replace('"namespace"', '"namespace": "A",\n "namespace"', 1)
        (rel / "release.json").write_text(txt, encoding="utf-8")
        self.assertAborted(ingest.run(rel, base / "out"), "E-DUPLICATE-KEY", base / "out")

    def test_B_N02_unknown_field(self):
        rec = h.ev("e1", "registration", 0, 0, "g")
        rec[SENTINEL] = 1
        res, out = self.run_records("enrollment", [rec])
        self.assertAborted(res, "E-DATA-SCHEMA", out)
        self.assertNotIn(SENTINEL, json.dumps(res))

    def test_B_N02_nonstandard_numeric_constants(self):
        for c in (b"NaN", b"Infinity", b"-Infinity"):
            with self.subTest(c=c):
                rec = b'{"enrollment_key":"e1","event_type":"vle_activity","event_time":0,"available_time":0,"source_grain_key":"g","value":' + c + b"}"
                self.raw(b'{"family":"enrollment","records":[' + rec + b"]}", "E-NONSTANDARD-NUMBER")

    def test_B_N02_invalid_json_encoding_and_roots(self):
        for raw in (b"not json", b"", b"\xff\xfe", b"\xef\xbb\xbf{}", b"[]", b"5", b"null", b"[" * 100000):
            with self.subTest(raw=raw[:12]):
                base = self.tmp()
                rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")], raw_override={"data/records.json": raw})
                res = ingest.run(rel, base / "out")
                self.assertEqual(res["status"], "ABORTED")
                self.assertIn(res["error"]["code"], {"E-JSON-INVALID", "E-DATA-SCHEMA"})
                self.assertFalse((base / "out").exists())

    def test_B_N02_strict_types(self):
        good = h.ev("e1", "vle_activity", 5, 5, "g", 3)
        for field, bad in [("event_time", True), ("event_time", 5.0), ("event_time", "5"), ("available_time", 1.5), ("value", -1), ("value", 2.5),
                           ("value", True), ("value", "3"), ("enrollment_key", " "), ("enrollment_key", 5), ("event_type", "login"),
                           ("source_grain_key", ""), ("transport_id", " x")]:
            rec = dict(good)
            rec[field] = bad
            with self.subTest(field=field, bad=bad):
                res, out = self.run_records("enrollment", [rec])
                self.assertAborted(res, "E-DATA-SCHEMA", out)

    def test_B_N02_measurement_strict_types(self):
        for field, bad in [("value", 5), ("value", 5.5), ("value", True), ("value", "NaN"), ("value", "1e3"), ("value", ""), ("value", "0x10"),
                           ("representation", "pivot"), ("unit", 3)]:
            rec = h.ms("p1", "skill_post", "post", "wide", "5")
            rec[field] = bad
            with self.subTest(field=field, bad=bad):
                res, out = self.run_records("measurement", [rec], domains=h.DOMAINS)
                self.assertAborted(res, "E-DATA-SCHEMA", out)

    def test_B_N02_family_mismatch_and_empty(self):
        base = self.tmp()
        files = {"data/a.json": {"family": "enrollment", "records": [h.ev("e1", "registration", 0, 0, "g")]},
                 "data/b.json": {"family": "measurement", "records": [h.ms("p1", "skill_post", "post", "wide", "5")]}}
        rel = h.make_release(base / "rel", None, None, domains=h.DOMAINS, files=files)
        self.assertAborted(ingest.run(rel, base / "out"), "E-FAMILY-MISMATCH", base / "out")
        res, out = self.run_records("enrollment", [])
        self.assertAborted(res, "E-DATA-SCHEMA", out)

    def test_B_N02_invalid_domain_bounds(self):
        dom = {"skill_post": dict(h.DOMAINS["skill_post"], min="100", max="0")}
        res, out = self.run_records("measurement", [h.ms("p1", "skill_post", "post", "wide", "5")], domains=dom)
        self.assertAborted(res, "E-DOMAIN-INVALID", out)


class NegativeB_N03(Base):
    def test_B_N03_exact_but_out_of_range_is_rejected_even_when_representations_agree(self):
        recs = [h.ms("p1", "skill_post", "post", "wide", "101"), h.ms("p1", "skill_post", "post", "tidy", "101")]
        res, out = self.run_records("measurement", recs, domains=h.DOMAINS)
        self.assertEqual(res["status"], "WRITTEN")
        self.assertEqual(res["report"]["rejected"], 2)
        self.assertEqual(res["report"]["clean"], 0)
        self.assertEqual({q["disposition"] for q in self.rows(out, "quarantine.jsonl")}, {"REJECTED"})
        self.assertEqual(self.codes(res), {"E-OUT-OF-RANGE": 2})

    def test_B_N03_bounds_inclusive_and_negative(self):
        for v, ok in [("0", True), ("100", True), ("100.0000001", False), ("-0.0000001", False), ("-1", False), ("99.999", True)]:
            with self.subTest(v=v):
                res, _ = self.run_records("measurement", [h.ms("p1", "skill_post", "post", "wide", v)], domains=h.DOMAINS)
                self.assertEqual(res["report"]["clean"], 1 if ok else 0)


class NegativeB_N04_N05(Base):
    def test_B_N04_duplicate_grain_with_changed_transport_id(self):
        recs = [h.ms("p1", "skill_post", "post", "tidy", "50", transport="T1"), h.ms("p1", "skill_post", "post", "tidy", "50", transport="T2")]
        res, out = self.run_records("measurement", recs, domains=h.DOMAINS)
        self.assertEqual(self.codes(res), {"E-GRAIN-DUP-NEW-TRANSPORT": 2})
        self.assertEqual(res["report"]["clean"], 0)
        ev = [h.ev("e1", "registration", 0, 0, "g", transport="T1"), h.ev("e1", "registration", 0, 0, "g", transport="T2")]
        res, _ = self.run_records("enrollment", ev)
        self.assertEqual(self.codes(res), {"E-GRAIN-DUP-NEW-TRANSPORT": 2})

    def test_B_N04_same_transport_replay_is_not_an_error(self):
        recs = [h.ms("p1", "skill_post", "post", "tidy", "50", transport="T1")] * 2
        res, _ = self.run_records("measurement", recs, domains=h.DOMAINS)
        self.assertEqual((res["report"]["clean"], res["report"]["quarantined"], res["report"]["identical_duplicates"]), (1, 0, 1))

    def test_B_N04_conflicting_duplicate_and_orphan_and_chronology(self):
        res, _ = self.run_records("enrollment", [h.ev("e1", "registration", 0, 0, "g"), h.ev("e1", "vle_activity", 3, 3, "a", 1), h.ev("e1", "vle_activity", 3, 3, "a", 2)])
        self.assertEqual(self.codes(res), {"E-GRAIN-CONFLICT": 2})
        self.assertEqual(res["report"]["clean"], 1)
        res, _ = self.run_records("enrollment", [h.ev("e9", "vle_activity", 3, 3, "a", 1)])
        self.assertEqual(self.codes(res), {"E-ORPHAN": 1})
        res, _ = self.run_records("enrollment", [h.ev("e1", "registration", 5, 5, "g"), h.ev("e1", "vle_activity", 2, 2, "a", 1)])
        self.assertEqual(self.codes(res), {"E-BEFORE-REGISTRATION": 1})
        res, _ = self.run_records("enrollment", [h.ev("e1", "registration", 5, 4, "g")])
        self.assertEqual(self.codes(res), {"E-TIME-ORDER": 1})

    def test_B_N05_identity_or_unit_mismatch(self):
        for rec, field in [(h.ms("p1", "skill_post", "post", "wide", "5", unit="pct"), "unit"),
                           (h.ms("p1", "skill_post", "post", "wide", "5", instrument="INS-9"), "instrument")]:
            with self.subTest(field=field):
                res, out = self.run_records("measurement", [rec], domains=h.DOMAINS)
                self.assertEqual(self.codes(res), {"E-IDENTITY-UNIT-MISMATCH": 1})
                self.assertEqual(self.rows(out, "quarantine.jsonl")[0]["field"], field)

    def test_B_N05_long_is_always_quarantined(self):
        res, _ = self.run_records("measurement", [h.ms("p1", "skill_post", "post", "long", "5")], domains=h.DOMAINS)
        self.assertEqual(self.codes(res), {"E-LONG-QUARANTINED": 1})
        res, _ = self.run_records("measurement", [h.ms("p1", "skill_post", "post", "long", "5"), h.ms("p1", "skill_post", "post", "wide", "5")], domains=h.DOMAINS)
        self.assertEqual((res["report"]["clean"], res["report"]["quarantined"]), (1, 1))

    def test_B_N05_wide_tidy_conflict_and_unknown_outcome(self):
        res, _ = self.run_records("measurement", [h.ms("p1", "skill_post", "post", "wide", "5"), h.ms("p1", "skill_post", "post", "tidy", "6")], domains=h.DOMAINS)
        self.assertEqual(self.codes(res), {"E-WIDE-TIDY-CONFLICT": 2})
        res, _ = self.run_records("measurement", [h.ms("p1", "other", "post", "wide", "5")], domains=h.DOMAINS)
        self.assertEqual(self.codes(res), {"E-UNKNOWN-OUTCOME": 1})
        res, _ = self.run_records("measurement", [h.ms("p1", "skill_post", "post", "wide", None), h.ms("p1", "skill_post", "post", "tidy", "0")], domains=h.DOMAINS)
        self.assertEqual(self.codes(res), {"E-WIDE-TIDY-CONFLICT": 2}, "missing must never equal zero")


class UnknownTimeAndSafety(Base):
    def test_unknown_time_is_kept_unverified_never_defaulted(self):
        res, out = self.run_records("enrollment", [h.ev("e1", "registration", 0, 0, "g"), h.ev("e1", "vle_activity", None, None, "a", 1), h.ev("e1", "vle_activity", 2, None, "b", 1)])
        rows = {r["source_grain_key"]: r for r in self.rows(out, "clean.jsonl")}
        self.assertFalse(rows["a"]["time_verified"] or rows["b"]["time_verified"])
        self.assertIsNone(rows["a"]["event_time"])
        self.assertEqual(res["report"]["time_unverified"], 2)

    def test_output_conflict_never_overwrites(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        out = base / "out"
        r = ingest.run(rel, out)
        d = out / r["output_dir"]
        (d / "clean.jsonl").write_bytes(b"tampered\n")
        res = ingest.run(rel, out)
        self.assertEqual(res["error"]["code"], "E-OUTPUT-CONFLICT")
        self.assertEqual((d / "clean.jsonl").read_bytes(), b"tampered\n")

    def test_quarantine_and_report_and_errors_carry_no_values_or_identifiers(self):
        recs = [h.ev(SENTINEL, "vle_activity", 3, 3, SENTINEL + "-g", 9, transport=SENTINEL + "-t")]
        res, out = self.run_records("enrollment", recs)
        d = next(out.iterdir())
        blob = (d / "quarantine.jsonl").read_text(encoding="utf-8") + (d / "quality-report.json").read_text(encoding="utf-8") + json.dumps(res["report"])
        self.assertNotIn(SENTINEL, blob)
        self.assertEqual(res["report"]["quarantined"], 1)
        self.assertEqual(set(self.rows(out, "quarantine.jsonl")[0]), {"code", "disposition", "family", "file", "index", "field"})
        res, out = self.run_records("measurement", [h.ms(SENTINEL, "skill_post", "post", "wide", "987654")], domains=h.DOMAINS)
        self.assertNotIn(SENTINEL, json.dumps(res))
        self.assertNotIn("987654", json.dumps(res) + (next(out.iterdir()) / "quarantine.jsonl").read_text(encoding="utf-8"))

    def test_nothing_written_to_stdout_or_outside_output_dir(self):
        base = self.tmp()
        rel = h.make_release(base / "rel", "enrollment", [h.ev("e1", "registration", 0, 0, "g")])
        before = {p.relative_to(base).as_posix() for p in base.rglob("*")}
        code = ("import sys;sys.path.insert(0,r'%s');import pipeline_helpers as h;h.ingest.run(r'%s', r'%s')" % (Path(__file__).resolve().parent, rel, base / "out"))
        p = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual((p.stdout, p.stderr), ("", ""))
        new = {p.relative_to(base).as_posix() for p in base.rglob("*")} - before
        self.assertTrue(all(n.startswith("out") for n in new), new)

    def test_all_error_codes_are_registered(self):
        src = (h.ROOT / "pipeline" / "l2" / "normalize" / "ingest.py").read_text(encoding="utf-8")
        import re
        used = set(re.findall(r'"(E-[A-Z0-9-]+)"', src))
        self.assertEqual(used, ingest.CODES)

    def test_pipeline_source_has_no_network_or_unsafe_imports(self):
        for f in ("ingest.py", "schema_validator.py"):
            src = (h.ROOT / "pipeline" / "l2" / "normalize" / f).read_text(encoding="utf-8")
            for banned in ("import pickle", "import socket", "import urllib", "import requests", "import subprocess", "eval(", "exec(", "import joblib"):
                self.assertNotIn(banned, src, (f, banned))


if __name__ == "__main__":
    unittest.main()
