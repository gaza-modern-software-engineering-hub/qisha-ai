"""OULAD research execution entry point (v1.9). Standard library only.

Stages (each is a separate, resumable command; every stage re-checks the gate at use time):
  status   - print the exact blockers per gate stage for the evidence on record (never processes data)
  prepare  - (S4) acquire/validate/ingest: features + design built; dev-matrix is STAGED only (not usable for training)
  partition- (S5) re-authorizes S5 (needs FEATURES_PREPARED); promotes the staged dev-matrix after verifying its recorded hash
  lock     - custodian: lock the approved protocol (needs the independently controlled holdout-support declaration)
  develop  - development-only comparison bound to the locked protocol, selection, freeze, serialized model artifact with provenance
  evaluate - custodian: single-use locked holdout evaluation; returns the aggregate report only
A real run needs the gate evidence (rights, dataset pin, research authorization, environment, protocol lock ...). Without it the commands refuse and
list the blockers; nothing is fabricated. Synthetic runs (dataset id SYNTHETIC-*) are always labelled and are never research results.

Usage: python research_run.py <stage> --config CONFIG.json    (CONFIG schema: see `run_config_keys`)"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

_L2 = Path(__file__).resolve().parents[1]
for _s in ("oulad", "training"):
    sys.path.insert(0, str(_L2 / _s))
import adapter as ad  # noqa: E402
import gate  # noqa: E402
import models  # noqa: E402
import season  # noqa: E402
import workflow as wf  # noqa: E402

VERSION = "oulad-research-run/1"
run_config_keys = ("data_dir", "work_dir", "custody_root", "calendar", "policy", "season_code", "k_folds", "seed", "min_cell", "data_kind", "run", "protocol",
                   "support", "holdout_declaration", "lock", "freeze", "evaluate", "ledger_root", "environment_evidence")


class Refused(ValueError):
    pass


def _load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _put(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes((ad.canon(obj) + "\n").encode("utf-8"))


def _run_of(cfg):
    r = cfg["run"]
    if isinstance(r, str):
        r = _load(r)
    if not isinstance(r, dict) or set(r) != {"evidence", "ctx", "request"}:
        raise Refused("run_authorization_malformed")
    ctx = dict(r["ctx"])
    if "revoked" in ctx:
        ctx["revoked"] = set(ctx["revoked"])
    kind = cfg.get("data_kind", "SYNTHETIC")  # R12-04: the configured data kind and the request mode must agree at every stage
    if (kind == "RESEARCH_AUTHORIZED") != (r["request"].get("mode") == "RESEARCH"):
        raise Refused("research_mode_conflict:data_kind_%s_vs_request_mode_%s" % (str(kind).lower(), str(r["request"].get("mode")).lower()))
    return {"evidence": r["evidence"], "ctx": ctx, "request": r["request"]}


def _rdir(cfg):
    return Path(cfg["work_dir"]) / "research"


def _kind(cfg):
    k = cfg.get("data_kind", "SYNTHETIC")
    if k not in ("SYNTHETIC", "RESEARCH_AUTHORIZED"):
        raise Refused("real_data_not_authorized")
    return k


def stage_status(cfg):
    run = _run_of(cfg)
    kind = "REAL_AUTHORIZED" if _kind(cfg) == "RESEARCH_AUTHORIZED" else "SYNTHETIC"
    plan = gate.plan(run["evidence"], run["ctx"], kind)
    return {"stages": [{"stage": s["stage"], "may_start": s["may_start"], "authorization_blockers": [b["item"] for b in s["authorization_blockers"]],
                        "readiness_blockers": [b["item"] for b in s["readiness_blockers"]]} for s in plan["stages"]],
            "authentication": "NOT_PERFORMED", "acceptance": "HUMAN_REVIEW_REQUIRED"}


def stage_prepare(cfg):
    """S4 boundary. Research data: target and feature preparation ONLY (R12-05); the temporal partition, dev/holdout split and custody record belong to S5."""
    kind = _kind(cfg)
    if kind != "RESEARCH_AUTHORIZED":
        return _prepare_full(cfg)
    run = _run_of(cfg)
    fp = wf.run(cfg["data_dir"], cfg["work_dir"], pol=ad.policy(**cfg["policy"]), calendar=cfg["calendar"], season_code=cfg["season_code"], k_folds=cfg["k_folds"],
                seed=cfg["seed"], min_cell=cfg["min_cell"], data_kind=kind, research=run, support=cfg.get("support"), custody_root=cfg["custody_root"], phase="features")
    d = _rdir(cfg)
    _put(d / "features-prepared-evidence.json", fp)
    raw = (d / "features-prepared-evidence.json").read_bytes()
    return dict(fp, evidence_file="features-prepared-evidence.json", evidence_file_sha256=hashlib.sha256(raw).hexdigest(),
                note="record FEATURES_PREPARED bound to evidence_file_sha256; no partition was built")


def _prepare_full(cfg):
    kind = _kind(cfg)
    run = _run_of(cfg)
    support = cfg.get("support")
    decl = cfg.get("holdout_declaration")
    hd = season.make_holdout_declaration(decl["analyst"], decl["controller"], support) if decl else None
    res = wf.run(cfg["data_dir"], cfg["work_dir"], pol=ad.policy(**cfg["policy"]), calendar=cfg["calendar"], season_code=cfg["season_code"], k_folds=cfg["k_folds"],
                 seed=cfg["seed"], min_cell=cfg["min_cell"], data_kind=kind, research=run if kind == "RESEARCH_AUTHORIZED" else None, support=support,
                 holdout_declaration=hd, custody_root=cfg["custody_root"], ledger_root=cfg.get("ledger_root"))
    rows, y, learners, folds, feats = wf.dev_matrix(res)
    d = _rdir(cfg)
    matrix = {"rows": rows, "y": y, "learners": learners, "folds": folds, "features": feats}
    _put(d / "dev-matrix.staged.json", matrix)  # R-06: staged until S5 is authorized in `partition`
    info = {"policy_sha256": res["record"]["policy_sha256"], "dev_matrix_sha256": ad.sha(matrix), "version": VERSION, "data_kind": kind, "design_sha256": res["design"]["design_sha256"], "dev_membership_sha256": res["design"]["dev_membership_sha256"],
            "inputs_binding_sha256": res["inputs"]["binding_sha256"], "labels_sha256": res["record"]["labels_sha256"], "snapshot_sha256": res["record"]["snapshot_sha256"], "dataset_manifest_sha256": res["record"]["dataset_manifest"]["dataset_manifest_sha256"],
            "workflow_record_sha256": res["record"]["workflow_record_sha256"], "season": cfg["season_code"],
            "note": "complete the protocol with design_sha256, obtain the protocol lock evidence, then run `lock`"}
    _put(d / "prepare-record.json", info)
    return info


def _need_stage(cfg, stage, run=None):
    run = run or _run_of(cfg)
    if _kind(cfg) != "RESEARCH_AUTHORIZED":
        return run
    try:
        gate.authorize_execution(stage, run["evidence"], run["ctx"], run["request"])
    except gate.NotAuthorized as err:
        raise Refused("%s_not_authorized:%s" % (stage[:2].lower(), err.code)) from err
    return run


def stage_partition(cfg):
    """S5 boundary: the development matrix becomes usable only after S5 is authorized and the staged file still hashes to the prepare record.
    Research data: the partition is BUILT here (not in S4), from the same bytes that the FEATURES_PREPARED evidence names."""
    d = _rdir(cfg)
    _need_stage(cfg, "S5_TEMPORAL_PARTITIONING")
    research = _kind(cfg) == "RESEARCH_AUTHORIZED"
    if research:
        _prepare_full(cfg)
    info = _load(d / "prepare-record.json")
    staged = _load(d / "dev-matrix.staged.json")
    if ad.sha(staged) != info.get("dev_matrix_sha256"):
        raise Refused("dev_matrix_hash_mismatch")
    _put(d / "dev-matrix.json", staged)
    rec = {"dev_matrix_sha256": info["dev_matrix_sha256"], "design_sha256": info["design_sha256"], "dev_membership_sha256": info["dev_membership_sha256"]}
    _put(d / "partition-record.json", rec)
    if research:  # R12-02: independently bindable evidence (PARTITION_BUILT artifact): matrix, manifest, partition, feature configuration, labels
        pe = dict(rec, dataset_manifest_sha256=info["dataset_manifest_sha256"], policy_sha256=info["policy_sha256"], feature_list=staged["features"], labels_sha256=info["labels_sha256"],
                  snapshot_sha256=info["snapshot_sha256"], inputs_binding_sha256=info["inputs_binding_sha256"], version=VERSION)
        _put(d / "partition-evidence.json", pe)
        rec = dict(rec, evidence_file="partition-evidence.json", evidence_file_sha256=hashlib.sha256((d / "partition-evidence.json").read_bytes()).hexdigest())
    return rec


def _check_policy_binding(prot, info):
    """R-09: the availability policy APPLIED when the features were built must be the one the protocol (and so the approved lock) names."""
    if prot.get("availability_policy_sha256") != info.get("policy_sha256"):
        raise Refused("availability_policy_not_the_applied_policy")


def stage_lock(cfg):
    d = _rdir(cfg)
    info = _load(d / "prepare-record.json")
    prot = _load(cfg["protocol"])
    _check_policy_binding(prot, info)
    support = cfg["support"]
    if prot.get("support") != support:  # R12-09: the lock uses the protocol's OWN support requirements; a different configured set is never substituted
        raise Refused("protocol_support_differs_from_declared_support")
    decl = cfg["holdout_declaration"]
    hs = wf.custodian_support_check(cfg["custody_root"], support, season.make_holdout_declaration(decl["analyst"], decl["controller"], support))
    L = cfg["lock"]
    lock = wf.custodian_lock(cfg["custody_root"], cfg["calendar"], prot, L["day"], info["inputs_binding_sha256"], hs, L["recorded_on"],
                             run=_run_of(cfg) if _kind(cfg) == "RESEARCH_AUTHORIZED" else None)
    _put(d / "lock-record.json", lock)
    return lock


def stage_develop(cfg):
    d = _rdir(cfg)
    info, lock, prot = _load(d / "prepare-record.json"), _load(d / "lock-record.json"), _load(cfg["protocol"])
    m = _load(d / "dev-matrix.json")
    _check_policy_binding(prot, info)
    run = _run_of(cfg)
    part = _load(d / "partition-record.json") if (d / "partition-record.json").exists() else None
    expect = None
    if _kind(cfg) == "RESEARCH_AUTHORIZED":
        _need_stage(cfg, "S7_DEVELOPMENT_TRAINING", run)  # verifies PARTITION_BUILT is bound to the evidence FILE before that file is read
        pe = gate.artifact_json(run["ctx"], "PARTITION_BUILT")
        if pe is None or part is None:
            raise Refused("partition_evidence_missing")
        # R12-02: the expected hashes come from the INDEPENDENTLY recorded PARTITION_BUILT evidence, never from local prepare/partition metadata that can be recomputed
        if ad.sha(m) != pe.get("dev_matrix_sha256") or pe.get("dev_matrix_sha256") != part["dev_matrix_sha256"] or pe.get("dev_matrix_sha256") != info.get("dev_matrix_sha256"):
            raise Refused("dev_matrix_hash_mismatch")
        if pe.get("dataset_manifest_sha256") != info["dataset_manifest_sha256"] or pe.get("design_sha256") != info["design_sha256"] or pe.get("policy_sha256") != info["policy_sha256"]:
            raise Refused("partition_evidence_mismatch")
        if prot.get("design_sha256") != pe["design_sha256"] or not set(prot.get("feature_allowlist", ())) <= set(pe["feature_list"]) or sorted(m["features"]) != sorted(pe["feature_list"]):
            raise Refused("protocol_not_bound_to_partition_evidence")
        if pe.get("labels_sha256") != info.get("labels_sha256") or pe.get("snapshot_sha256") != info.get("snapshot_sha256"):
            raise Refused("partition_evidence_mismatch")
        expect = {"dev_matrix_sha256": pe["dev_matrix_sha256"], "dataset_manifest_sha256": pe["dataset_manifest_sha256"]}
    envev = cfg.get("environment_evidence")
    if _kind(cfg) == "RESEARCH_AUTHORIZED":  # R12-06: research artifacts carry the ACTUAL environment validation evidence, not a label
        if not isinstance(envev, dict) or envev.get("status") != "PASS" or not isinstance(envev.get("lock_sha256"), str) or envev.get("implementation") != "cpython":
            raise Refused("environment_validation_evidence_missing")
        dep = (run["ctx"].get("artifacts") or {}).get("DEPENDENCY_AMENDMENT_APPROVED")
        lockf = Path(run["ctx"].get("artifact_root", "")) / dep if dep else None
        if lockf is not None and (not lockf.is_file() or hashlib.sha256(lockf.read_bytes()).hexdigest() != envev["lock_sha256"]):
            raise Refused("environment_evidence_not_for_the_approved_lock")
    mc = prot["model_config"]
    tracker = models.Tracker(str(d / "experiment-log.jsonl")) if not (d / "experiment-log.jsonl").exists() else None
    out = models.develop(m["rows"], m["y"], m["learners"], m["folds"], m["features"], mc["candidate_grid"], mc["rule"], mc["calibration"], mc["threshold_rule"],
                         prot["seed"], run, tracker=tracker, bound={"protocol": prot, "lock": lock}, expect=expect)
    summary = {"results": out["results"], "selected": None, "note": out.get("note"), "authorization": out["authorization"], "imbalance": out["imbalance"],
               "selection_rule": out["selection_rule"]}
    if out["selected"] is None:
        _put(d / "development-result.json", summary)
        return summary
    fr = models.freeze(out["selected"], lock["protocol_sha256"], cfg["freeze"]["frozen_on"], info["dev_membership_sha256"])
    prov = {"scope": out["authorization"]["scope"], "research_result": out["authorization"]["scope"] != "SYNTHETIC_TEST_EVIDENCE", "dataset_manifest_sha256": info["dataset_manifest_sha256"],
            "protocol_sha256": lock["protocol_sha256"], "lock_sha256": lock["lock_sha256"], "selection_sha256": fr["selection_sha256"], "design_sha256": info["design_sha256"],
            "implementation": models.VERSION, "environment": envev or "stdlib-reference", "intended_use": "retrospective_portability_research_only_NOT_PRODUCTION_VALIDATED"}
    raw, digest = models.serialize(out["selected"], prov)
    (d / "model-artifact.json").write_bytes(raw)
    (d / "model-artifact.json.sha256").write_text("%s  model-artifact.json\n" % digest, encoding="utf-8", newline="\n")
    summary["selected"] = {"model": out["selected"]["model_name"], "params": out["selected"]["params"], "dev_oof_ap": out["selected"]["dev_oof_ap"], "artifact_sha256": digest}
    _put(d / "development-result.json", summary)
    _put(d / "freeze-record.json", fr)
    return summary


def stage_evaluate(cfg):
    d = _rdir(cfg)
    lock, prot, fr = _load(d / "lock-record.json"), _load(cfg["protocol"]), _load(d / "freeze-record.json")
    rep = wf.custodian_evaluate(cfg["custody_root"], cfg["calendar"], prot, lock, fr, _run_of(cfg), cfg["evaluate"]["evaluated_on"], ledger_root=cfg.get("ledger_root"))
    _put(d / "holdout-report.json", rep)
    return rep


def stage_sensitivity(cfg):
    """R12-10: the approved availability-lag sensitivity (A0 = 0/7/14 days). Two clearly separated outputs: (a) DESCRIPTIVE feature-availability counts; (b) MODEL-PERFORMANCE
    sensitivity = development out-of-fold average precision of the ALREADY-SELECTED candidate re-fitted under each lag. Development evidence only: the holdout is not read,
    nothing is re-selected, and no lag is preferred (reporting only; changing the approved availability policy would need a new owner decision)."""
    kind = _kind(cfg)
    run = _need_stage(cfg, "S7_DEVELOPMENT_TRAINING") if kind == "RESEARCH_AUTHORIZED" else _run_of(cfg)
    d = _rdir(cfg)
    res = _load(d / "development-result.json")
    if not res.get("selected"):
        raise Refused("sensitivity_needs_a_selected_candidate")
    prot = _load(cfg["protocol"])
    boot = prot["model_config"]["bootstrap"]
    boot = {"dev_resamples": boot["dev_resamples"], "dev_tail": boot["dev_tail"], "seed": prot["seed"]}
    tables, _dm, _issues = ad.load_tables(cfg["data_dir"], stream_vle=True)
    descriptive = ad.availability_sensitivity(tables, cfg["policy"], season_code=cfg["season_code"])
    out = {}
    for lag in ad.APPROVED_LAGS:
        sub = dict(cfg, work_dir=str(Path(cfg["work_dir"]) / ("sens-lag-%d" % lag)), custody_root=str(cfg["custody_root"]) + ".sens%d" % lag, policy=dict(cfg["policy"], availability_lag_days=lag))
        r = wf.run(sub["data_dir"], sub["work_dir"], pol=ad.policy(**sub["policy"]), calendar=cfg["calendar"], season_code=cfg["season_code"], k_folds=cfg["k_folds"], seed=cfg["seed"],
                   min_cell=cfg["min_cell"], data_kind=kind, research=run if kind == "RESEARCH_AUTHORIZED" else None, support=cfg.get("support"), custody_root=sub["custody_root"],
                   ledger_root=(str(cfg["ledger_root"]) + ".sens%d" % lag) if cfg.get("ledger_root") else None,  # v1.16: own ledger per lag, never the holdout ledger of the primary run (a different lag is a different custody identity, and no holdout is evaluated here)
                   bind_features=False)  # labelled sensitivity re-run: authorized, but not the evidenced primary features
        rows, y, learners, folds, feats = wf.dev_matrix(r)
        name, params = res["selected"]["model"], res["selected"]["params"]
        oof = [None] * len(rows)
        for f in sorted(set(folds)):
            tr = [i for i in range(len(rows)) if folds[i] != f]
            va = [i for i in range(len(rows)) if folds[i] == f]
            pre = models.fit_preprocessor([rows[i] for i in tr], feats)
            m = models.fit_model(name, models.transform(pre, [rows[i] for i in tr]), [y[i] for i in tr], params, cfg["seed"])
            for i, pr in zip(va, models.predict_proba(m, models.transform(pre, [rows[i] for i in va]))):
                oof[i] = pr
        e = models._entry(name, params, oof, y, learners, boot)
        out["lag_%d" % lag] = {"dev_oof_average_precision": e["ap"], "n_dev_rows": len(rows), "dev_matrix_sha256": ad.sha({"rows": rows, "y": y, "learners": learners, "folds": folds, "features": feats})}
    rep = {"label": "DEVELOPMENT_ONLY_SENSITIVITY_NOT_HOLDOUT_NOT_A_SELECTION", "candidate": res["selected"]["model"], "descriptive_feature_availability": descriptive,
           "model_performance_sensitivity": out, "holdout_read": False, "reselection_performed": False}
    _put(d / "sensitivity-result.json", rep)
    return rep


STAGES = {"status": stage_status, "prepare": stage_prepare, "partition": stage_partition, "lock": stage_lock, "develop": stage_develop, "sensitivity": stage_sensitivity, "evaluate": stage_evaluate}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("stage", choices=sorted(STAGES))
    ap.add_argument("--config", required=True)
    a = ap.parse_args(argv)
    try:
        out = STAGES[a.stage](_load(a.config))
    except (Refused, wf.Refused, models.Refused, ad.Refused, season.Refused) as err:
        print(json.dumps({"stage": a.stage, "result": "REFUSED", "code": str(err)}))
        return 2
    print(json.dumps({"stage": a.stage, "result": "OK", "output": out if a.stage == "status" else "see work_dir/research"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
