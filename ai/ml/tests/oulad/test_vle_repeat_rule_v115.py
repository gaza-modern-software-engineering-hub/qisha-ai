"""v1.15: repeated studentVle keys block research preparation unless the independent reviewer's artifact-bound decision names a rule. SYNTHETIC data, TEST authorities."""
import csv
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_fixture as fixture  # noqa: E402
import adapter as ad  # noqa: E402
import workflow as wf  # noqa: E402
from common import FULL  # noqa: E402

_REAL_WRITE = fixture.ms.write


def _write_with_repeats(directory, data, *a, **kw):
    """The synthetic release plus, for one early activity row, one identical copy and one same-key row with a different count."""
    out = _REAL_WRITE(directory, data, *a, **kw)
    p = Path(directory) / "studentVle.csv"
    with open(p, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    base = next(r for r in rows[1:] if r[4] and int(r[4]) <= ad.CUTOFF and r[5])
    other = base[:5] + [str(int(base[5]) + 1)]
    with open(p, "a", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([base, other])
    return out


class ReviewerRule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="qvr"))
        with mock.patch.object(fixture.ms, "write", _write_with_repeats):
            cls.fx = fixture.Fixture(cls.out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def decide(self, rule, manifest=None):
        self.fx.record_output("G_ML_02_READY", {"schema": ad.G_ML_02_DECISION_SCHEMA, "dataset_manifest_sha256": manifest or self.fx.manifest,
                                                "studentvle_repeated_keys": rule})
        self.fx.sync()

    def fresh(self):
        run = Path(tempfile.mkdtemp(dir=self.out))
        self.fx.cfg.update(work_dir=str(run / "dev"), custody_root=str(run / "custody"))

    def test_blocked_without_a_decision_for_this_release(self):
        for rule, manifest in (("SOMETHING_ELSE", None), ("SUM_ALL_ROWS", "0" * 64)):
            self.fresh()
            self.decide(rule, manifest)
            with self.assertRaisesRegex(wf.Refused, "integrity_blocking"):
                fixture.rr.stage_prepare(self.fx.cfg)

    def test_each_named_rule_opens_preparation_and_is_recorded(self):
        for rule in ad.VLE_REPEAT_RULES:
            self.fresh()
            self.decide(rule)
            self.assertEqual(fixture.rr.stage_prepare(self.fx.cfg)["studentvle_repeated_keys"], rule)

    def test_streamed_and_materialized_tables_agree_under_both_rules(self):
        totals = {}
        for rule in ad.VLE_REPEAT_RULES:
            got = []
            for stream in (False, True):
                tables, _m, _i = ad.load_tables(str(self.out / "data"), stream_vle=stream)
                events = ad.build_events(tables, ad.policy(**FULL), vle_rule=rule)[0]
                got.append(sorted((e["enrollment_key"], e["event_time"], e["value"]) for e in events if e["event_type"] == "vle_activity"))
            self.assertEqual(got[0], got[1])
            totals[rule] = got[0]
        a, b = totals["SUM_ALL_ROWS"], totals["DROP_IDENTICAL_ROWS"]
        self.assertEqual([x[:2] for x in a], [x[:2] for x in b])  # the same active days
        self.assertGreater(sum(x[2] for x in a if x[2] is not None), sum(x[2] for x in b if x[2] is not None))


if __name__ == "__main__":
    unittest.main()
