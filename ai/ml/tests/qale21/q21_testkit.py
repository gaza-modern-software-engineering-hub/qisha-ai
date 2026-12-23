"""Shared fixtures for the v1.21 QALE tests (synthetic only; small cohorts so the whole layer stays fast)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for sub in ("qale21", "canonical", "xai", "skill", "training"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
import q21_base as bs  # noqa: E402
import q21_data as dt  # noqa: E402
import q21_objectives as ob  # noqa: E402
import q21_platform as pl  # noqa: E402
import q21_sim as sim  # noqa: E402
import q21_train as tr  # noqa: E402

POLICY = dict(sim.POLICY, min_labelled=40, min_positives=8, min_negatives=8, min_new_mature_labels=30, min_eval_labelled=30, min_eval_positives=6, min_eval_negatives=6, bootstrap_resamples=40,
              drift_null_repeats=20, min_distinct_periods=1)
WD = "WITHDRAWAL_RISK"
SP = sim.spec(kind="ONLINE", b_theta=2.2, b_ab=0.8, c1=1.3, days=25)
PART1 = {"dev_cutoff": 295, "eval_from": 300, "eval_to": 395}


class World:
    """One platform with one tenant, cohorts 1-3 ingested, dataset v1 built; optionally trained, approved and activated."""

    def __init__(self, tmp, tenant="T-X", train=True, activate=True, sp=SP, sizes=(40, 40, 90), seed=3, domains=("ONLINE",), policy=None, extra_objectives=(), objective=WD, part=None):
        self.P = pl.Platform(os.path.join(tmp, "p-" + tenant), policy or POLICY, nonce="TEST-" + tenant)
        self.T = tenant
        P = self.P
        P.register_tenant(tenant)
        P.set_rights(tenant, "SYNTHETIC_ONLY")
        self.req = P.issue_context(tenant, tenant + "-req", ["institution_requester"])
        self.rev = P.issue_context(tenant, tenant + "-rev", ["institution_reviewer"])
        self.plat = P.issue_context(tenant, tenant + "-plat", ["platform_reviewer"])
        self.obj = objective
        P.configure_institution(self.req, list(domains), sorted({objective, WD} | set(extra_objectives)), 14.0)
        for e, r in sim.institution_records(tenant, list(domains)):
            P.ingest(self.req, e, r)
        self.sp, self.seed = sp, seed
        self.ids = {}
        for p, n in zip((1, 2, 3), sizes):
            recs, self.ids[p] = sim.cohort_records(tenant, p, n, seed, sp)
            P.ingest_many(self.req, recs)
        P.set_clock(395)
        self.ds1 = P.build_dataset(self.req, objective)["manifest"]["dataset_id"]
        self.result = None
        if train:
            self.result = P.request_training(self.req, objective, [self.ds1], "B_INSTITUTION_ONLY", part or PART1, "test")
            self.v1 = self.result.get("version")
            if activate and self.result.get("decision") == "PASS":
                P.review(self.rev, self.v1, "APPROVE", "t")
                P.review(self.rev, self.v1, "ACTIVATE", "t")

    def add_cohort(self, p, n, sp=None, clock=None):
        recs, ids = sim.cohort_records(self.T, p, n, self.seed, sp or self.sp)
        self.P.ingest_many(self.req, recs)
        self.ids[p] = ids
        if clock is not None:
            self.P.set_clock(clock)
        return ids

    def tenant_path(self, *parts):
        return os.path.join(self.P.fs.root, "tenants", self.T, *parts)


def make_link(link, target):
    """Symbolic link, or an NTFS junction on Windows without privileges. Returns False when neither can be created."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True, text=True)
        return r.returncode == 0
    return False


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="q21t")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
