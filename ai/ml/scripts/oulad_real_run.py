"""Real-data research driver (v1.16). Runs ONE gated stage of the OULAD study for one season and records the stage's evidence.
    python scripts/oulad_real_run.py <B|J> <status|prepare|partition|lock|develop|sensitivity|evaluate>
It builds the run authorization from the decision records on file (never from code), takes every research setting from the owner-adopted settings file (hash checked),
and calls pipeline/l2/oulad/research_run.py, which re-checks the gate at each boundary. Restricted working data live under research-RESTRICTED/ and ledger-RESTRICTED/
(never packaged). After a stage it writes that stage's evidence artifact and decision record (stage outputs only; owner decisions are never created here):
  prepare -> FEATURES_PREPARED, partition -> PARTITION_BUILT (ML engineer, chat basis); lock -> PROTOCOL_LOCKED, develop -> MODEL_SELECTION_FROZEN (owner-amendment basis, hash-bound).
Prints only hashes and development-side aggregates; the 2014 holdout is read only by `evaluate`, once."""
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _s in ("oulad", "training"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / _s))
import adapter as ad  # noqa: E402
import evidence_discovery as disc  # noqa: E402
import gate  # noqa: E402
import research_run as rr  # noqa: E402

SETTINGS = ROOT / "planning" / "decisions" / "pending" / "Proposed_Research_Settings_v1.15.json"
SETTINGS_SHA = "22e7ea8ee17f16a5ec54685e31eb759066c6bcda2dbb61e0884cf086088e4190"  # adopted by QISHA-PO-ML-AUTH-016
PURPOSE, DATASET_ID = "retrospective_portability_withdrawal_day28", "OULAD"
PIN = ROOT / "planning" / "decisions" / "artifacts" / "DATASET_PINNED.oulad-uci349.json"
ENV_EVIDENCE = ROOT / "verification" / "l2" / "research-environment-validation-v1.13.json"
STAGES = ("status", "prepare", "partition", "lock", "develop", "sensitivity", "evaluate")
ANALYST, CONTROLLER = "Rand", "Ahmed"  # holdout support declaration: analyst and controller must differ
ENGINEER, OWNER = "Rand", "Ahmed"


def _w(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes((json.dumps(obj, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _art(season, name):
    return "planning/decisions/artifacts/season-%s/%s" % (season, name)


def _record(season, item, role, authority, basis, art_rel, applies):
    rel = "planning/decisions/records/%s.%s.season-%s.record.json" % (item, date.today().isoformat(), season)
    if (ROOT / rel).exists():
        raise SystemExit("refusing to overwrite " + rel)
    pin = json.loads(PIN.read_text(encoding="utf-8"))
    rec = {"action": gate.ITEMS[item][1], "applies_to": applies, "artifact_sha256": _sha(ROOT / art_rel), "authority": authority, "authority_role": role, "basis": basis,
           "dataset_id": DATASET_ID, "dataset_version": pin["dataset_version"], "decision": "APPROVED", "expires_on": None, "issued_on": date.today().isoformat(),
           "item": item, "purpose": PURPOSE, "schema": gate.RECORD_SCHEMA}
    _w(ROOT / rel, rec)
    return rel


def _artifacts(season):
    a = dict(disc.LOCK_ARTIFACTS, DATASET_PINNED=PIN.relative_to(ROOT).as_posix(), G_ML_02_READY="planning/decisions/artifacts/G_ML_02_READY.decision.json")
    for item, name in (("FEATURES_PREPARED", "features-prepared.json"), ("PARTITION_BUILT", "partition-built.json"), ("PROTOCOL_LOCKED", "protocol-locked.json"),
                       ("MODEL_SELECTION_FROZEN", "model-selection-frozen.json")):
        a[item] = _art(season, name)
    return a


def build_cfg(season):
    if _sha(SETTINGS) != SETTINGS_SHA:
        raise SystemExit("settings file differs from the owner-adopted one")
    st = json.loads(SETTINGS.read_text(encoding="utf-8"))
    pin = json.loads(PIN.read_text(encoding="utf-8"))
    found = disc.discover(str(ROOT), date.today().isoformat(), PURPOSE, DATASET_ID, pin["dataset_version"], artifact_root=str(ROOT), artifacts=_artifacts(season))
    ctx = dict(found["ctx"], revoked=sorted(found["ctx"].get("revoked", ())))
    d = ROOT / "research-RESTRICTED" / ("season-" + season)
    work = d / "dev"
    req = {"mode": "RESEARCH", "dataset_manifest_sha256": pin["dataset_manifest_sha256"], "dataset_version": pin["dataset_version"]}
    lock_f, freeze_f = work / "research" / "lock-record.json", work / "research" / "freeze-record.json"
    if lock_f.exists():
        req["protocol_sha256"] = json.loads(lock_f.read_text(encoding="utf-8"))["protocol_sha256"]
    if freeze_f.exists():
        req["selection_sha256"] = json.loads(freeze_f.read_text(encoding="utf-8"))["selection_sha256"]
    sp = st["split"]
    tl = st["timeline"][season]
    return {"data_dir": str(ROOT / "data-RESTRICTED" / "oulad-uci349" / "raw"), "work_dir": str(work), "custody_root": str(d / "custody"), "ledger_root": str(ROOT / "ledger-RESTRICTED" / ("season-" + season)),
            "calendar": st["calendar"], "policy": {k: st["availability_policy"][k] for k in ad.POLICY_KEYS}, "season_code": season, "k_folds": sp["k_folds"], "seed": sp["seed"],
            "min_cell": sp["min_cell"], "data_kind": "RESEARCH_AUTHORIZED", "protocol": str(ROOT / _art(season, "protocol.json")),
            "run": {"evidence": found["evidence"], "ctx": ctx, "request": req}, "support": st["support_limits"],
            "holdout_declaration": {"analyst": ANALYST, "controller": CONTROLLER}, "lock": {"day": tl["lock_day"], "recorded_on": date.today().isoformat()},
            "freeze": {"frozen_on": date.today().isoformat()}, "evaluate": {"evaluated_on": date.today().isoformat()},
            "environment_evidence": {k: json.loads(ENV_EVIDENCE.read_text(encoding="utf-8"))[k] for k in ("status", "implementation", "python", "lock_sha256")}}, st


def write_protocol(season, cfg, st):
    info = json.loads((Path(cfg["work_dir"]) / "research" / "prepare-record.json").read_text(encoding="utf-8"))
    prot = {"mode": "retrospective_portability", "season": season, "hypothesis_id": "H-T01-OULAD-" + season, "baseline_id": "M0-prevalence",
            "metrics": ["average_precision", "roc_auc", "brier"], "threshold_policy": "fixed_on_validation_fold_before_lock", "calibration_set": "validation_fold",
            "selection_set": "validation_fold", "feature_allowlist": list(rr.season.OULAD_FEATURES), "excluded_features": list(rr.season.OULAD_EXCLUDED), "seed": st["split"]["seed"],
            "timeline": st["timeline"][season], "design_sha256": info["design_sha256"], "support": st["support_limits"], "availability_policy_sha256": info["policy_sha256"],
            "stopping_rules": st["stopping_rules"], "model_config": st["model_config"]}
    p = Path(cfg["protocol"])
    if p.exists() and json.loads(p.read_text(encoding="utf-8")) != prot:
        raise SystemExit("a different protocol file already exists; it is never overwritten")
    _w(p, prot)


def main(season, stage):
    cfg, st = build_cfg(season)
    pre = ("S5_TEMPORAL_PARTITIONING", "S6_PROTOCOL_LOCK", "S7_DEVELOPMENT_TRAINING", "S8_HOLDOUT_EVALUATION")
    res = rr.STAGES[stage](cfg) if stage != "lock" else None
    if stage == "prepare":
        src = Path(cfg["work_dir"]) / "research" / "features-prepared-evidence.json"
        (ROOT / _art(season, "features-prepared.json")).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / _art(season, "features-prepared.json")).write_bytes(src.read_bytes())
        _record(season, "FEATURES_PREPARED", "ML_ENGINEER", ENGINEER, "chat_asserted_unsigned", _art(season, "features-prepared.json"), list(pre))
    elif stage == "partition":
        (ROOT / _art(season, "partition-built.json")).write_bytes((Path(cfg["work_dir"]) / "research" / "partition-evidence.json").read_bytes())
        _record(season, "PARTITION_BUILT", "ML_ENGINEER", ENGINEER, "chat_asserted_unsigned", _art(season, "partition-built.json"), list(pre[1:]))
    elif stage == "lock":
        write_protocol(season, cfg, st)
        res = rr.stage_lock(cfg)
        _w(ROOT / _art(season, "protocol-locked.json"), {"protocol_sha256": res["protocol_sha256"], "lock_sha256": res["lock_sha256"]})
        _record(season, "PROTOCOL_LOCKED", gate.AMENDED_ROLE, OWNER, gate.AMENDMENT_BASIS, _art(season, "protocol-locked.json"), list(pre[2:]))
    elif stage == "develop" and res.get("selected"):
        fr = json.loads((Path(cfg["work_dir"]) / "research" / "freeze-record.json").read_text(encoding="utf-8"))
        _w(ROOT / _art(season, "model-selection-frozen.json"), {"selection_sha256": fr["selection_sha256"]})
        _record(season, "MODEL_SELECTION_FROZEN", gate.AMENDED_ROLE, OWNER, gate.AMENDMENT_BASIS, _art(season, "model-selection-frozen.json"), [pre[3]])
    print(json.dumps({"season": season, "stage": stage, "result": "OK", "output": res if stage in ("status", "develop", "lock", "prepare", "partition") else "see research-RESTRICTED"},
                     indent=1, sort_keys=True, default=str))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("B", "J") or sys.argv[2] not in STAGES:
        raise SystemExit(__doc__)
    try:
        main(sys.argv[1], sys.argv[2])
    except (rr.Refused, rr.wf.Refused, rr.models.Refused, ad.Refused, rr.season.Refused) as err:
        print(json.dumps({"season": sys.argv[1], "stage": sys.argv[2], "result": "REFUSED", "code": str(err)}))
        sys.exit(2)
