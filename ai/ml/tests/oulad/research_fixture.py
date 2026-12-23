"""TEST-ONLY harness (v1.13): drives the REAL research-mode branch (data_kind RESEARCH_AUTHORIZED, mode RESEARCH) end to end on a SYNTHETIC OULAD-shaped generator,
with decision records issued by TEST authorities in a temporary evidence root. Nothing here is evidence for any real decision and nothing it produces is a research
result: the dataset id is TESTFIX-OULAD, every authority is named TEST-*, and the data are produced by tests/oulad/make_synthetic.py.
v1.12 never executed this branch (R12-01 was found by an independent run, not by our tests)."""
import copy
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
for _s in ("oulad", "training"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / _s))
import adapter as ad  # noqa: E402
import gate  # noqa: E402
import make_synthetic as ms  # noqa: E402
import research_run as rr  # noqa: E402
from common import FULL, LOCK_SUPPORT, MODEL_CONFIG, TL  # noqa: E402

PURPOSE = "test_purpose_retrospective_portability"
DATASET_ID = "TESTFIX-OULAD"
AUTH = {"TEST-Owner": ["PRODUCT_OWNER"], "TEST-Rights": ["RIGHTS_AUTHORITY"], "TEST-ML": ["ML_ENGINEER"], "TEST-Reviewer": ["INDEPENDENT_REVIEWER"]}
LOCK_SRC = ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt"
ALL_STAGES = list(gate.STAGE_IDS)


def _w(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, sort_keys=True, indent=1) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


class Fixture:
    """Builds records lazily: external decisions first, stage outputs as each stage completes."""

    def __init__(self, out, with_dependency=True):
        self.out = Path(out)
        self.ev_root = self.out / "evidence"
        self.art = self.out / "artifacts"
        self.art.mkdir(parents=True, exist_ok=True)
        (self.ev_root / "planning").mkdir(parents=True, exist_ok=True)
        ms.write(self.out / "data", ms.build(per=140, pool=900))
        tables, dm, _ = ad.load_tables(str(self.out / "data"))
        self.manifest = dm["dataset_manifest_sha256"]
        self.version = self.manifest[:16]
        self.evidence = {}
        self.artifacts = {}
        self.with_dependency = with_dependency
        (self.art / "lock.txt").write_bytes(LOCK_SRC.read_bytes())
        self.lock_sha = hashlib.sha256(LOCK_SRC.read_bytes()).hexdigest()
        for item in ("RIGHTS_RECEIPT", "DATASET_ACCESS_AUTHORIZED", "RESEARCH_ENV_AUTHORIZED", "G_ML_03_AUTHORIZED", "AI_R02_AUTHORIZED", "T01_R_AUTHORIZED", "AVAILABILITY_POLICY_ADOPTED",
                     "SPLIT_DESIGN_ADOPTED", "SUPPORT_LIMITS_SET", "REVIEWER_AVAILABLE"):
            self.record(item)
        if with_dependency:
            self.record("DEPENDENCY_AMENDMENT_APPROVED", artifact_file="lock.txt")
        self.record_output("DATASET_PINNED", {"dataset_manifest_sha256": self.manifest})
        self.record_output("G_ML_02_READY", {"assessment": "TEST_FIXTURE_ONLY", "dataset_manifest_sha256": self.manifest})
        self.cfg = {"data_dir": str(self.out / "data"), "work_dir": str(self.out / "dev"), "custody_root": str(self.out / "custody"), "ledger_root": str(self.out / "ledger"),
                    "calendar": ms.CALENDAR, "policy": FULL, "season_code": "B", "k_folds": 3, "seed": 11, "min_cell": 3, "data_kind": "RESEARCH_AUTHORIZED", "protocol": str(self.out / "protocol.json"),
                    "support": LOCK_SUPPORT, "holdout_declaration": {"analyst": "analyst-A", "controller": "controller-B"}, "lock": {"day": 300, "recorded_on": "2027-01-05"},
                    "freeze": {"frozen_on": "2027-01-10"}, "evaluate": {"evaluated_on": "2027-01-12"},
                    "environment_evidence": {"status": "PASS", "implementation": "cpython", "python": "3.13.14", "lock_sha256": self.lock_sha}}
        self.request = {"mode": "RESEARCH", "dataset_manifest_sha256": self.manifest, "dataset_version": self.version}
        self.sync()

    # -- records ------------------------------------------------------------------------------------------------------------------------
    def record(self, item, artifact_file=None, artifact_sha=None, basis=None, **over):
        desc, action, role, _p, min_basis = gate.ITEMS[item]
        name = {"PRODUCT_OWNER": "TEST-Owner", "RIGHTS_AUTHORITY": "TEST-Rights", "ML_ENGINEER": "TEST-ML", "INDEPENDENT_REVIEWER": "TEST-Reviewer"}[role]
        art = artifact_sha
        if artifact_file is not None:
            art = hashlib.sha256((self.art / artifact_file).read_bytes()).hexdigest()
            self.artifacts[item] = "artifacts/" + artifact_file
        rec = {"schema": gate.RECORD_SCHEMA, "item": item, "action": action, "purpose": PURPOSE, "dataset_id": DATASET_ID, "dataset_version": self.version, "applies_to": ALL_STAGES,
               "authority": name, "authority_role": role, "basis": basis or "signed", "decision": "APPROVED", "issued_on": "2026-01-01", "expires_on": None, "artifact_sha256": art}
        rec.update(over)
        rel = "planning/%s.record.json" % item
        sha = _w(self.ev_root / rel, rec)
        self.evidence[item] = {"record_path": rel, "decision_record_sha256": sha}
        return rec

    def record_output(self, item, content):
        fn = item.lower() + ".json"
        _w(self.art / fn, content)
        return self.record(item, artifact_file=fn)

    def sync(self):
        _w(self.ev_root / "authority_registry.json", {"schema": "qisha-authority-registry/1", "authorities": AUTH})
        ctx = {"evidence_root": str(self.ev_root), "now": "2026-12-06", "purpose": PURPOSE, "dataset_id": DATASET_ID, "dataset_version": self.version, "authorities": AUTH,
               "artifact_root": str(self.out), "artifacts": dict(self.artifacts)}
        self.cfg["run"] = {"evidence": copy.deepcopy(self.evidence), "ctx": ctx, "request": dict(self.request)}

    def set_request(self, **kw):
        self.request.update(kw)
        self.sync()

    # -- stages -------------------------------------------------------------------------------------------------------------------------
    def prepare(self):
        info = rr.stage_prepare(self.cfg)
        self.record_output("FEATURES_PREPARED", json.loads((Path(self.cfg["work_dir"]) / "research" / "features-prepared-evidence.json").read_text(encoding="utf-8")))
        self.sync()
        return info

    def partition(self):
        part = rr.stage_partition(self.cfg)
        pe = json.loads((Path(self.cfg["work_dir"]) / "research" / "partition-evidence.json").read_text(encoding="utf-8"))
        self.record_output("PARTITION_BUILT", pe)
        self.sync()
        return part

    def write_protocol(self, design_sha, policy_sha, **over):
        prot = {"mode": "retrospective_portability", "season": "B", "hypothesis_id": "H-TESTFIX-B", "baseline_id": "M0-prevalence", "metrics": ["average_precision", "brier"],
                "threshold_policy": "fixed_on_validation_fold_before_lock", "calibration_set": "validation_fold", "selection_set": "validation_fold",
                "feature_allowlist": ["F-T01-ACT-DAYS", "F-T01-SUBMITTED"], "excluded_features": ["F-T01-REG-DAY", "F-T01-ACT-OPP", "F-T01-CTX", "F-T01-GRADE", "F-T01-ACT-EXPOSURE"],
                "seed": 11, "timeline": dict(TL), "design_sha256": design_sha, "support": LOCK_SUPPORT, "availability_policy_sha256": policy_sha,
                "stopping_rules": ["stop_if_support_not_met"], "model_config": copy.deepcopy(MODEL_CONFIG)}
        prot.update(over)
        Path(self.cfg["protocol"]).write_text(json.dumps(prot), encoding="utf-8")
        return prot

    def lock(self):
        # S6 needs only the protocol and S5 evidence; the PROTOCOL_LOCKED record is produced by this stage
        lock = rr.stage_lock(self.cfg)
        self.record_output("PROTOCOL_LOCKED", {"protocol_sha256": lock["protocol_sha256"], "lock_sha256": lock["lock_sha256"]})
        self.set_request(protocol_sha256=lock["protocol_sha256"])
        return lock

    def develop(self):
        out = rr.stage_develop(self.cfg)
        if out["selected"]:
            fr = json.loads((Path(self.cfg["work_dir"]) / "research" / "freeze-record.json").read_text(encoding="utf-8"))
            self.record_output("MODEL_SELECTION_FROZEN", {"selection_sha256": fr["selection_sha256"]})
            self.set_request(selection_sha256=fr["selection_sha256"])
        return out

    def evaluate(self):
        return rr.stage_evaluate(self.cfg)


def run_to_lock(out, with_dependency=True):
    fx = Fixture(out, with_dependency)
    info = fx.prepare()
    part = fx.partition()
    pre = json.loads((Path(fx.cfg["work_dir"]) / "research" / "prepare-record.json").read_text(encoding="utf-8"))
    fx.write_protocol(pre["design_sha256"], pre["policy_sha256"])
    fx.lock()
    return fx, info, part


if __name__ == "__main__":
    fx, info, part = run_to_lock(sys.argv[1])
    dev = fx.develop()
    rep = fx.evaluate() if dev["selected"] else None
    print(json.dumps({"label": "TEST_FIXTURE_NOT_A_RESEARCH_RESULT", "selected": dev["selected"], "holdout_n": None if rep is None else rep["n"]}, sort_keys=True))
