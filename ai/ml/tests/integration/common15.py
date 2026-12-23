import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data_contract"))
sys.path.insert(0, str(ROOT / "tests" / "temporal"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "integration"))
import pipeline_helpers as h  # noqa: E402
import chain  # noqa: E402
from common import CAL, RIGHTS, TIMELINE, bound, ctx, ev, pt, sn, t  # noqa: E402,F401

ingest = h.ingest
PRES = ("P1", "P2", "P3", "P4")


def world(wd_keys=(), extra=()):
    """3 enrollments per presentation, one learner each. wd_keys: enrollments withdrawing after the cutoff (label 1)."""
    events, contexts = [], {}
    for p in PRES:
        for j in "abc":
            k = "%s-%s" % (p.lower(), j)
            wd = 50 if k in wd_keys else None
            events += [ev(k, "registration", -3, -3, "reg"), ev(k, "vle_opportunity", 1, 1, "o1", 1), ev(k, "vle_opportunity", 2, 2, "o2", 1),
                       ev(k, "vle_activity", 1, 1, "a1", 5), ev(k, "assessment_submission", 4, 4, "s1", 1)]
            if wd is not None:
                events.append(ev(k, "withdrawal", wd, wd, "w"))
            contexts[k] = ctx(learner="L-" + k, pres=p)
    events += list(extra)
    return events, contexts


class Ingested:
    """Run ML-031-B on records in a temp workspace and expose (events, taint)."""
    def __init__(self, test, records):
        self.base = Path(tempfile.mkdtemp(prefix="qisha_e2e_"))
        test.addCleanup(shutil.rmtree, self.base, True)
        h.make_release(self.base / "rel", "enrollment", records)
        self.res = ingest.run(self.base / "rel", self.base / "out")
        assert self.res["status"] != "ABORTED", self.res
        self.dir = self.base / "out" / self.res["output_dir"]
        self.verified = chain.load_ingest_output(self.dir, self.res['input_digest'], self.res['processing_record_sha256'])
        self.events, self.taint = self.verified
