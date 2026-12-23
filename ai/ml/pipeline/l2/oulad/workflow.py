"""OULAD research execution workflow (v1.6). Runs end to end on synthetic fixtures; refuses real data until the activation gate passes.
tables -> integrity -> events -> ML-031-B ingestion (verified) -> snapshot -> labels -> season design -> manifests + EDA.
No model is trained here. Outputs are deterministic and contain no identifiers or timestamps."""
import hashlib
import json
import os
import sys
from pathlib import Path

_L2 = Path(__file__).resolve().parents[1]
for _s in ("normalize", "integration", "snapshot", "t01", "oulad"):
    sys.path.insert(0, str(_L2 / _s))
import adapter as ad  # noqa: E402
import chain  # noqa: E402
import eda  # noqa: E402
import ingest  # noqa: E402
import season  # noqa: E402
import snapshot as sn  # noqa: E402
import t01_target as t  # noqa: E402
sys.path.insert(0, str(_L2 / "training"))
import gate  # noqa: E402
import models  # noqa: E402

VERSION = "oulad-workflow/1"
ROOT = _L2.parents[1]
RIGHTS = {"source_id": "OULAD-SYN", "version": "v1", "purpose": "l2_pipeline_test", "action": "research_use", "rights_version": "RV-SYN",
          "authorizing_party": "SYNTHETIC-ONLY", "decision": "SYNTHETIC_ONLY"}


class Refused(ValueError):
    pass


def _write_json(path, obj):
    path.write_bytes((ad.canon(obj) + "\n").encode("utf-8"))


RIGHTS_RESEARCH = {"source_id": "OULAD", "version": "v1", "purpose": "l2_pipeline_test", "action": "research_use", "rights_version": "RV-RESEARCH",
                   "authorizing_party": "SEE_GATE_EVIDENCE", "decision": "RESEARCH_AUTHORIZED"}


def write_release(events, directory, data_kind, dataset_manifest_sha256=None):
    """Write the ML-031-B release directory. SYNTHETIC releases need nothing; RESEARCH_AUTHORIZED releases carry the pinned dataset manifest hash
    and are accepted by the ingestion only together with a verified gate authorization."""
    if data_kind not in ("SYNTHETIC", "RESEARCH_AUTHORIZED"):
        raise Refused("real_data_not_authorized")
    rights = RIGHTS if data_kind == "SYNTHETIC" else RIGHTS_RESEARCH
    d = Path(directory)
    (d / "data").mkdir(parents=True, exist_ok=True)
    body = (json.dumps({"family": "enrollment", "records": events}, sort_keys=True, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    (d / "data" / "records.json").write_bytes(body)
    top = hashlib.sha256(b"oulad-synthetic").hexdigest() if data_kind == "SYNTHETIC" else dataset_manifest_sha256
    rel = {"source_id": rights["source_id"], "namespace": "OULAD-SYN" if data_kind == "SYNTHETIC" else "OULAD", "version": rights["version"], "sha256": top,
           "files": [{"path": "data/records.json", "sha256": hashlib.sha256(body).hexdigest(), "size": len(body)}], "data_kind": data_kind,
           "rights_version": rights["rights_version"]}
    (d / "release.json").write_bytes((json.dumps(rel, sort_keys=True, indent=1) + "\n").encode("utf-8"))
    (d / "rights.json").write_bytes((json.dumps(rights, sort_keys=True, indent=1) + "\n").encode("utf-8"))


def design_summary(m, min_cell):
    """Shareable view of the design: development counts and digests only, with small-cell and complementary suppression. NO holdout label counts,
    no overlap or purge counts, no per-learner membership (those stay in the RESTRICTED file inside the work directory)."""
    lab = m["labels"]
    cells, rel = {}, []

    def add(prefix, keys):
        pos = sum(1 for k in keys if lab[k] == 1)
        cells.update({prefix + ":n": len(keys), prefix + ":positives": pos, prefix + ":negatives": len(keys) - pos})
        rel.append((prefix + ":n", [prefix + ":positives", prefix + ":negatives"]))
    add("dev", m["dev_enrollments"])
    for f, v in sorted(m["folds"].items()):
        add("fold" + f, v)
    if sum(cells["fold%s:n" % f] for f in m["folds"]) == cells["dev:n"]:
        rel.append(("dev:n", ["fold%s:n" % f for f in sorted(m["folds"])]))
    pub = eda.publish(cells, rel, min_cell)
    grp = lambda pre: {"n": pub[pre + ":n"], "positives": pub[pre + ":positives"], "negatives": pub[pre + ":negatives"]}  # noqa: E731
    return {"version": m["version"], "season": m["season"], "dev_presentation": m["dev_presentation"], "holdout_presentation": m["holdout_presentation"],
            "independent_temporal_presentations": m["independent_temporal_presentations"], "k_folds": m["k_folds"], "seed": m["seed"], "min_cell": min_cell,
            "dev": dict(grp("dev"), membership_sha256=ad.sha(m["dev_enrollments"])), "folds": {f: grp("fold" + f) for f in sorted(m["folds"])},
            "holdout": {"membership_sha256": ad.sha(m["holdout_enrollments"]), "labels_distributions_performance": "WITHHELD_UNTIL_PROTOCOL_PERMITS"},
            "label_maturity_day": m["label_maturity_day"], "calendar_sha256": m["calendar_sha256"], "rows_sha256": m["rows_sha256"], "design_sha256": m["design_sha256"]}


def integrity_summary(rep, min_cell):
    """Shareable integrity view: codes and small-cell-suppressed anomaly counts. The full counts stay in the RESTRICTED report."""
    cells, rel = {}, []
    for grp in ("orphans", "consistency"):
        for k, v in rep[grp].items():
            cells[grp + ":" + k] = v
    for t, v in rep["duplicates"].items():
        cells["dup:%s:identical" % t], cells["dup:%s:conflicting" % t] = v["identical"], v["conflicting"]
    pub = eda.publish(cells, rel, min_cell)
    return {"min_cell": min_cell, "blocking": rep["blocking"], "advisory": rep["advisory"], "counts": pub, "integrity_report_sha256": rep["integrity_report_sha256"]}


def _run_full(data_dir, work_dir, pol, calendar, season_code, k_folds, seed, min_cell, data_kind="SYNTHETIC", research=None, support=None,
              holdout_declaration=None, stream_vle=True, custody_root=None, phase="full", bind_features=True):
    """INTERNAL (custodian side): builds everything including the holdout. Public callers use run(), which returns development data only.
    Raises Refused with a fixed code (no values) on any unmet condition."""
    if data_kind not in ("SYNTHETIC", "RESEARCH_AUTHORIZED"):
        raise Refused("real_data_not_authorized")
    if data_kind == "RESEARCH_AUTHORIZED":
        if not isinstance(research, dict) or set(research) != {"evidence", "ctx", "request"}:
            raise Refused("real_data_not_authorized")
        if research["request"].get("mode") != "RESEARCH":
            raise Refused("research_mode_conflict:data_kind_research_authorized_needs_mode_research")
        try:  # authorized BEFORE any data file is read; re-run again inside the ingestion
            gate.authorize_execution("S4_TARGET_FEATURE_PREPARATION", research["evidence"], research["ctx"], research["request"])
        except gate.NotAuthorized as err:
            raise Refused("real_data_not_authorized:" + err.code) from err
    if not pol.get("calendar_verified"):
        raise Refused("calendar_not_verified")
    try:
        tables, dmanifest, issues = ad.load_tables(data_dir, stream_vle=stream_vle)
        if data_kind == "RESEARCH_AUTHORIZED" and dmanifest["dataset_manifest_sha256"] != research["request"].get("dataset_manifest_sha256"):
            raise Refused("dataset_does_not_match_pinned_release")
        rep = ad.integrity(tables, issues)
        rule = None
        if data_kind == "RESEARCH_AUTHORIZED":  # v1.15: the S4 authorization above already verified the signed, artifact-bound G_ML_02_READY record
            rule = ad.repeat_rule(gate.artifact_json(research["ctx"], "G_ML_02_READY"), dmanifest["dataset_manifest_sha256"])
        if [b for b in rep["blocking"] if not (rule and b == "duplicate_conflict:studentVle")]:
            raise Refused("integrity_blocking")
        events, contexts, stats = ad.build_events(tables, pol, vle_rule=rule or "SUM_ALL_ROWS")
    except ad.Refused as err:
        raise Refused(str(err)) from err
    work = Path(work_dir)
    # raw ingestion artifacts cover the WHOLE dataset (including the holdout presentation): with a custody root they live ONLY there
    stage = Path(custody_root) / "staging" if custody_root is not None else work
    restricted = Path(custody_root) / "restricted" if custody_root is not None else None
    rel_dir, out_dir = stage / "release", stage / "ingested"
    write_release(events, rel_dir, data_kind, dmanifest["dataset_manifest_sha256"])
    res = ingest.run(rel_dir, out_dir, workspace=stage, research=research if data_kind == "RESEARCH_AUTHORIZED" else None)
    if res["status"] not in ("WRITTEN", "UNCHANGED"):
        raise Refused("ingestion_aborted:%s" % (res.get("error") or {}).get("code", "unknown"))  # v1.16: value-free typed code
    try:
        ver = chain.load_ingest_output(out_dir / res["output_dir"], res["input_digest"], res["processing_record_sha256"])
    except chain.Refused as err:
        raise Refused(str(err)) from err
    ev, taint = ver
    ctx_ok = {k: v for k, v in contexts.items()}
    rights_b, env_label = RIGHTS, "SYNTHETIC-ENV"
    if data_kind == "RESEARCH_AUTHORIZED":  # R-08: provenance from the verified evidence records, not from constants
        ev_ = research["evidence"]
        rights_b = dict(RIGHTS_RESEARCH, provenance={"rights_receipt_record_sha256": ev_["RIGHTS_RECEIPT"]["decision_record_sha256"],
                                                      "dataset_manifest_sha256": dmanifest["dataset_manifest_sha256"],
                                                      "research_env_record_sha256": ev_["RESEARCH_ENV_AUTHORIZED"]["decision_record_sha256"]})
        env_label = "RESEARCH-ENV-" + ev_["RESEARCH_ENV_AUTHORIZED"]["decision_record_sha256"][:16]
    inputs = sn.bind_inputs(schema=(ROOT / "contracts" / "research-input.schema.json").read_bytes(),
                            outcomespec=(ROOT / "contracts" / "t01" / "OutcomeSpec.md").read_bytes(),
                            dictionary=(ROOT / "contracts" / "feature-dictionary.tsv").read_bytes(), events=ev, contexts=ctx_ok, calendar=calendar,
                            rights=rights_b, dataset_version=dmanifest["dataset_manifest_sha256"][:16], environment_label=env_label, seed=seed, taint=taint)
    snap = sn.build_snapshot(ev, ctx_ok, inputs, taint)
    evid = sn.label_evidence(snap, ev, ctx_ok, taint, ingest_record_sha256=res["processing_record_sha256"])
    labels = sn.build_labels(ev, ctx_ok, snap, taint=taint, evidence=evid)
    if phase == "features":  # R12-05: S4 ends HERE. No partition, design, dev/holdout split or custody record is produced by the S4 stage.
        return {"features_prepared": {"dataset_manifest_sha256": dmanifest["dataset_manifest_sha256"], "policy_sha256": pol["policy_sha256"], "snapshot_sha256": snap["snapshot_sha256"],
                                      "x_sha256": snap["x_sha256"], "labels_sha256": labels["labels_sha256"], "inputs_binding_sha256": inputs["binding_sha256"],
                                      "dictionary_version": inputs["dictionary_version"], "integrity_report_sha256": rep["integrity_report_sha256"],
                                      "feature_list": list(season.OULAD_FEATURES), "partition_built": False,
                                      **({"studentvle_repeated_keys": rule} if rule else {})}}
    if data_kind == "RESEARCH_AUTHORIZED":  # R12-05: partitioning is a separate stage with its own authorization and its own evidence
        try:
            gate.authorize_execution("S5_TEMPORAL_PARTITIONING", research["evidence"], research["ctx"], research["request"])
        except gate.NotAuthorized as err:
            raise Refused("partition_not_authorized:" + err.code) from err
        fp = gate.artifact_json(research["ctx"], "FEATURES_PREPARED")
        got = {"snapshot_sha256": snap["snapshot_sha256"], "x_sha256": snap["x_sha256"], "labels_sha256": labels["labels_sha256"], "inputs_binding_sha256": inputs["binding_sha256"],
               "dataset_manifest_sha256": dmanifest["dataset_manifest_sha256"], "policy_sha256": pol["policy_sha256"]}
        if bind_features and (fp is None or any(fp.get(k) != v for k, v in got.items())):  # bind_features=False ONLY for the labelled availability-sensitivity re-runs
            raise Refused("features_prepared_evidence_mismatch")
    rows = chain.partition_rows(snap, labels, ctx_ok)
    srows = [r for r in rows if r["presentation_key"] in (season.DEV_YEAR + season_code, season.HOLDOUT_YEAR + season_code)]
    try:
        manifest = season.design(srows, calendar, season_code, k_folds, seed)
    except season.Refused as err:
        raise Refused(str(err)) from err
    idx = {k: i for i, k in enumerate(snap["identifiers"])}
    fman = {"feature_dictionary_version": inputs["dictionary_version"], "admitted_for_oulad": list(season.OULAD_FEATURES), "excluded": list(season.OULAD_EXCLUDED),
            "exposure_ratio": "EXCLUDED_PENDING_DICTIONARY_REVISION", "snapshot_sha256": snap["snapshot_sha256"], "x_sha256": snap["x_sha256"],
            "unknown_counts": {f: sum(1 for k in manifest["dev_enrollments"] if snap["features"][idx[k]][f] is None) for f in season.OULAD_FEATURES},
            "rows": len(manifest["dev_enrollments"]), "scope": "development_rows_only"}
    devset = set(manifest["dev_enrollments"])
    drows = [r for r in srows if r["enrollment_key"] in devset]
    qual = eda.quality_inspection(snap, drows, season.OULAD_FEATURES, min_cell, manifest["dev_presentation"])
    devrep = eda.development_eda(snap, drows, season.OULAD_FEATURES, min_cell, manifest["dev_presentation"], manifest["folds"], tuple(season.STATE_LABEL))
    hold_support = None
    if holdout_declaration is not None:  # the ONLY pre-lock holdout evidence: predeclared, independently controlled, two booleans, RESTRICTED
        try:
            hold_support = season.verify_holdout_support(manifest, support, holdout_declaration)
        except season.Refused as err:
            raise Refused(str(err)) from err
    rec = {"version": VERSION, "dataset_manifest": dmanifest, "integrity_report_sha256": rep["integrity_report_sha256"], "extraction_stats": stats,
           "policy_sha256": pol["policy_sha256"], "ingest_input_digest": res["input_digest"], "processing_record_sha256": res["processing_record_sha256"],
           "inputs_binding_sha256": inputs["binding_sha256"], "snapshot_sha256": snap["snapshot_sha256"], "labels_sha256": labels["labels_sha256"],
           "design_sha256": manifest["design_sha256"], "feature_manifest_sha256": ad.sha(fman), "quality_inspection_sha256": ad.sha(qual),
           "development_eda_sha256": ad.sha(devrep), "holdout_support_verification": "NOT_RUN" if hold_support is None else "RESTRICTED_RECORDED",
           "holdout_distributions_labels_performance": "WITHHELD", "data_kind": data_kind,
           "no_model_trained": True}
    rec["workflow_record_sha256"] = ad.sha(rec)
    outd = work / "workflow" / rec["workflow_record_sha256"][:16]
    outd.mkdir(parents=True, exist_ok=True)
    files = [("dataset-manifest.json", dmanifest), ("integrity-summary.json", integrity_summary(rep, min_cell)),
             ("feature-manifest.json", fman), ("design-manifest.json", design_summary(manifest, min_cell)),
             ("eda-quality.json", qual), ("eda-development.json", devrep), ("workflow-record.json", rec)]
    rfiles = [("integrity-report.RESTRICTED.json", rep), ("design-membership.RESTRICTED.json", manifest)]
    if hold_support is not None:
        rfiles.append(("holdout-support.RESTRICTED.json", hold_support))
    if restricted is None:
        files += rfiles
    else:
        restricted.mkdir(parents=True, exist_ok=True)
        for name, obj in rfiles:
            _write_json(restricted / name, obj)
    for name, obj in files:
        _write_json(outd / name, obj)
    return {"record": rec, "dir": outd, "snapshot": snap, "labels": labels, "rows": srows, "design": manifest, "inputs": inputs, "contexts": ctx_ok,
            "events": ev, "taint": taint, "integrity": rep, "eda": {"quality": qual, "development": devrep}, "holdout_support": hold_support, "work": work,
            "custody_root": None if custody_root is None else Path(custody_root)}


# ---- development interface and the restricted custodian workflow (v1.8) -----------------------------------------------------------------------
def _dev_view(full):
    """Everything a development caller may hold: 2013 development rows only; no holdout rows, labels, features, membership, purge or overlap data."""
    m, snap = full["design"], full["snapshot"]
    dev = set(m["dev_enrollments"])
    idx = {k: i for i, k in enumerate(snap["identifiers"])}
    drows = [r for r in full["rows"] if r["enrollment_key"] in dev]
    keys = [r["enrollment_key"] for r in drows]
    dsnap = {"identifiers": keys, "features": [snap["features"][idx[k]] for k in keys], "unknown_reasons": [snap["unknown_reasons"][idx[k]] for k in keys],
             "snapshot_sha256": snap["snapshot_sha256"], "x_sha256": snap["x_sha256"]}
    dm = {"version": m["version"], "season": m["season"], "dev_presentation": m["dev_presentation"], "holdout_presentation": m["holdout_presentation"], "k_folds": m["k_folds"],
          "seed": m["seed"], "independent_temporal_presentations": m["independent_temporal_presentations"], "folds": m["folds"], "dev_enrollments": m["dev_enrollments"], "labels": {k: m["labels"][k] for k in m["dev_enrollments"]},
          "holdout_membership_sha256": ad.sha(m["holdout_enrollments"]), "dev_membership_sha256": ad.sha(m["dev_enrollments"]), "design_sha256": m["design_sha256"], "calendar_sha256": m["calendar_sha256"],
          "rows_sha256": m["rows_sha256"], "label_maturity_day": {"dev": m["label_maturity_day"]["dev"]}}
    dev_labels = {"rows": [x for x in full["labels"]["rows"] if x["enrollment_key"] in dev], "labels_sha256": full["labels"]["labels_sha256"]}
    return {"record": full["record"], "dir": full["dir"], "snapshot": dsnap, "labels": dev_labels, "rows": drows, "design": dm,
            "inputs": {"binding_sha256": full["inputs"]["binding_sha256"], "dictionary_version": full["inputs"]["dictionary_version"]},
            "contexts": {k: full["contexts"][k] for k in keys}, "events": [e for e in full["events"] if e["enrollment_key"] in dev], "integrity": {k: v for k, v in full["integrity"].items() if k in ("blocking", "advisory", "integrity_report_sha256")},
            "eda": full["eda"], "holdout_support": full["holdout_support"]}


def _write_custody(full, ledger_root=None):
    root = full["custody_root"]
    vault = root / "vault"
    vault.mkdir(parents=True, exist_ok=False)
    m, snap = full["design"], full["snapshot"]
    idx = {k: i for i, k in enumerate(snap["identifiers"])}
    payload = {"srows": full["rows"], "design": m, "features": {k: snap["features"][idx[k]] for k in m["holdout_enrollments"]}}
    raw = (ad.canon(payload) + "\n").encode("utf-8")
    (vault / "custody.RESTRICTED.json").write_bytes(raw)
    rec = {"data_kind": full["record"]["data_kind"], "custody_sha256": hashlib.sha256(raw).hexdigest(), "holdout_membership_sha256": ad.sha(m["holdout_enrollments"]), "design_sha256": m["design_sha256"],
           "dataset_manifest_sha256": full["record"]["dataset_manifest"]["dataset_manifest_sha256"], "inputs_binding_sha256": full["inputs"]["binding_sha256"],
           "holdout_labels_distributions_performance": "RESTRICTED_TO_CUSTODIAN",
           "access_control": "PATH_SEPARATION_ENFORCED_IN_PROCESS; OS_PRINCIPAL_SEPARATION_REQUIRED_AT_DEPLOYMENT (a file name is not access control)"}
    if rec["data_kind"] == "RESEARCH_AUTHORIZED":
        if ledger_root is None:
            raise Refused("holdout_ledger_required_at_custody_creation")
        if _overlaps(ledger_root, root) or _overlaps(ledger_root, full["work"]):
            raise Refused("holdout_ledger_must_be_independent_of_custody")
        rec["ledger_binding"] = ledger_bind(ledger_root, rec)
    _write_json(vault / "custody-record.json", rec)
    try:  # best effort; on POSIX this removes access for other accounts. A separate OS account/volume is still required for real isolation.
        for d in (root, vault, root / "staging", root / "restricted"):
            if d.exists():
                os.chmod(d, 0o700)
    except OSError:
        pass
    return {"custody_record": rec}


def default_custody_root(work_dir):
    w = Path(work_dir)
    return w.parent / (w.name + ".custody")


def _real(p):
    return Path(os.path.realpath(str(p)))


def _overlaps(a, b):
    """R12-01: path containment on Path objects (v1.12 called str.startswith on a Path, which raised AttributeError on every real holdout run)."""
    a, b = _real(a), _real(b)
    return a == b or a in b.parents or b in a.parents


def _ledger_sha(ledger_root):
    return ad.sha({"ledger_root_realpath": str(_real(ledger_root)).replace(os.sep, "/")})


def ledger_bind(ledger_root, crec_fields):
    """R12-03: at custody creation the trusted configuration fixes WHICH ledger root and ledger identity guard this holdout; both are inside the hashed custody
    record. The ledger root is initialised once (identity file, O_EXCL). A different directory, or a copy that lacks the identity file, no longer matches.
    This is a local-path control, not production isolation: a service outside the research operator's control is still required."""
    root = Path(ledger_root)
    root.mkdir(parents=True, exist_ok=True)
    lid = ad.sha({"holdout_ledger_for": crec_fields["dataset_manifest_sha256"], "holdout_membership_sha256": crec_fields["holdout_membership_sha256"]})
    try:
        fd = os.open(str(root / "ledger-identity.json"), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(ad.canon({"ledger_id": lid, "schema": "qisha-holdout-ledger/1"}) + "\n")
    except FileExistsError:
        pass  # an existing ledger root may be re-bound only if its identity file is the same one
    if _ledger_identity_problem(root, lid):
        raise Refused("holdout_ledger_identity_mismatch")
    return {"ledger_id": lid, "ledger_root_sha256": _ledger_sha(root)}


def _ledger_identity_problem(root, lid):
    try:
        doc = json.loads((Path(root) / "ledger-identity.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "ledger_identity_missing"
    return None if isinstance(doc, dict) and doc.get("ledger_id") == lid and doc.get("schema") == "qisha-holdout-ledger/1" else "ledger_identity_mismatch"


def _check_separate(work, custody):
    """Development and custody workspaces must be disjoint trees, and the custody root must be fresh (a reused root would reset single-use state)."""
    w, c = _real(work), _real(custody)
    if w == c or w in c.parents or c in w.parents:
        raise Refused("workspaces_not_separate")
    if c.exists() and any(c.iterdir()):
        raise Refused("custody_root_not_empty")


def _tokens(text):
    import re
    return set(re.findall(r"[A-Za-z0-9_.\-]{6,}", text))


def assert_dev_clean(work_dir, holdout_keys):
    """Defence in depth after every run: nothing under the development workspace may be raw ingestion output, a custody/restricted file or contain a
    holdout identifier."""
    keys = set(holdout_keys)
    for r, ds, fs in os.walk(work_dir):
        for n in list(ds) + list(fs):
            if n in ("release", "ingested", "staging", "vault", "restricted", "custody") or "RESTRICTED" in n:
                raise Refused("dev_workspace_contains_custody_material")
        for n in fs:
            try:
                t = Path(r, n).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                raise Refused("dev_workspace_unreadable_file") from None
            if keys & _tokens(t):
                raise Refused("dev_workspace_contains_holdout_identifiers")


def run(data_dir, work_dir, pol, calendar, season_code, k_folds, seed, min_cell, data_kind="SYNTHETIC", research=None, support=None, holdout_declaration=None,
        stream_vle=True, gate_ready=None, custody_root=None, ledger_root=None, phase="full", bind_features=True):
    """Development workflow: returns ONLY development (2013) data. Holdout rows, labels, features, membership, purge data AND the raw ingestion artifacts
    (whole dataset) are written under `custody_root`, a tree disjoint from `work_dir`; no path or handle to it is returned."""
    if gate_ready is not None:
        raise Refused("gate_ready_flag_removed_use_research_authorization")
    custody_root = default_custody_root(work_dir) if custody_root is None else Path(custody_root)
    if phase == "features":  # S4 staging lives in its own restricted sibling directory so that the real custody root stays fresh for S5
        s4 = Path(str(custody_root) + ".s4")
        _check_separate(work_dir, s4)
        return _run_full(data_dir, work_dir, pol, calendar, season_code, k_folds, seed, min_cell, data_kind, research, support, holdout_declaration, stream_vle,
                         custody_root=s4, phase="features")["features_prepared"]
    if phase != "full":
        raise Refused("phase_invalid")
    _check_separate(work_dir, custody_root)
    full = _run_full(data_dir, work_dir, pol, calendar, season_code, k_folds, seed, min_cell, data_kind, research, support, holdout_declaration, stream_vle,
                     custody_root=custody_root, bind_features=bind_features)
    cust = _write_custody(full, ledger_root)
    res = _dev_view(full)
    res["custody"] = cust
    _write_json(res["dir"] / "design-membership.dev.json", {"dev_enrollments_sha256": ad.sha(full["design"]["dev_enrollments"]), "folds_sha256": ad.sha(full["design"]["folds"])})
    assert_dev_clean(work_dir, full["design"]["holdout_enrollments"])
    return res


def dev_matrix(res, features=None):
    """(rows, y, learners, fold_ids, features) for the development pipeline, from development rows only."""
    feats = list(features or season.OULAD_FEATURES)
    m, snap = res["design"], res["snapshot"]
    idx = {k: i for i, k in enumerate(snap["identifiers"])}
    fold_of = {k: int(f) for f, ks in m["folds"].items() for k in ks}
    keys = [r["enrollment_key"] for r in res["rows"] if r["enrollment_key"] in fold_of]
    rows = [{f: snap["features"][idx[k]][f] for f in feats} for k in keys]
    lab = {r["enrollment_key"]: r["label"] for r in res["rows"]}
    learn = {r["enrollment_key"]: r["learner_key"] for r in res["rows"]}
    return rows, [lab[k] for k in keys], [learn[k] for k in keys], [fold_of[k] for k in keys], feats


def _load_custody(custody_root):
    vault = Path(custody_root) / "vault"
    try:
        rec = json.loads((vault / "custody-record.json").read_text(encoding="utf-8"))
        raw = (vault / "custody.RESTRICTED.json").read_bytes()
    except (OSError, ValueError):
        raise Refused("custody_missing") from None
    if hashlib.sha256(raw).hexdigest() != rec["custody_sha256"]:
        raise Refused("custody_altered")
    return json.loads(raw.decode("utf-8")), rec


def _mode_conflict(data_kind, run):
    """R12-04: the custody record's data kind and the request mode must agree at every custodian boundary."""
    mode = run["request"].get("mode") if isinstance(run, dict) and isinstance(run.get("request"), dict) else None
    want = "RESEARCH" if data_kind == "RESEARCH_AUTHORIZED" else "SYNTHETIC_TEST"
    if data_kind not in ("RESEARCH_AUTHORIZED", "SYNTHETIC") or mode != want:
        raise Refused("research_mode_conflict:custody_%s_vs_request_%s" % (str(data_kind).lower(), str(mode).lower()))


def custodian_lock(custody_root, calendar, protocol, lock_day, inputs_binding_sha256, holdout_support, recorded_on, run=None):
    """R-06: when `run` (authorization) is supplied the S6 stage is authorized at this boundary (needs PARTITION_BUILT etc.); research locking without
    `run` is impossible because the custody record says whether the data are real.
    Restricted: validates the design against the custody rows and locks the protocol. Returns the lock record only (hashes and dates).
    `lock_day` is the SIMULATED calendar day of the historical timeline; `recorded_on` is the ACTUAL date on which the research lock was recorded."""
    payload, _rec = _load_custody(custody_root)
    m = payload["design"]
    if _rec.get("data_kind") == "RESEARCH_AUTHORIZED" or run is not None:
        if not isinstance(run, dict) or set(run) != {"evidence", "ctx", "request"}:
            raise Refused("lock_not_authorized:run_required")
        _mode_conflict(_rec.get("data_kind"), run)
        try:
            gate.authorize_execution("S6_PROTOCOL_LOCK", run["evidence"], run["ctx"], run["request"])
        except gate.NotAuthorized as err:
            raise Refused("lock_not_authorized:" + err.code) from err
    try:
        vd = season.validate_design(m, payload["srows"], calendar, m["season"], m["k_folds"], m["seed"])
        return season.lock(protocol, vd, lock_day, inputs_binding_sha256, holdout_support=holdout_support, recorded_on=recorded_on)
    except season.Refused as err:
        raise Refused(str(err)) from err


def custodian_support_check(custody_root, support, declaration):
    """Restricted pre-lock feasibility: the two predeclared booleans only (see season.verify_holdout_support)."""
    payload, _ = _load_custody(custody_root)
    try:
        return season.verify_holdout_support(payload["design"], support, declaration)
    except season.Refused as err:
        raise Refused(str(err)) from err


def _day(s):
    from datetime import date
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        raise Refused("date_invalid") from None


def _log(vault, entry):
    log = vault / "access-log.jsonl"
    prev = "0" * 64
    if log.exists() and log.read_text(encoding="utf-8").strip():
        prev = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])["entry_sha256"]
    entry = dict(entry, prev=prev)
    entry["entry_sha256"] = ad.sha(entry)
    with open(log, "a", encoding="utf-8", newline="\n") as f:
        f.write(ad.canon(entry) + "\n")


def ledger_identity(crec, payload):
    """R-04: the single-use identity of a holdout evaluation = dataset manifest + season + holdout membership. It does NOT include the protocol, the
    selection or the custody directory, so re-locking a different protocol, copying the custody tree or choosing another directory cannot reset it."""
    m = payload["design"]
    return ad.sha({"dataset_manifest_sha256": crec.get("dataset_manifest_sha256"), "season": m["season"], "holdout_sha256": ad.sha(sorted(m["holdout_enrollments"]))})


def _ledger_path(ledger_root, ident):
    return Path(ledger_root) / ("holdout-" + ident + ".claim.json")


def _ledger_used(ledger_root, ident):
    return ledger_root is not None and _ledger_path(ledger_root, ident).exists()


def _ledger_claim(ledger_root, ident, entry):
    """Atomic, persistent claim in an independently controlled directory (never inside custody). Never released: interruption or failure keeps it."""
    Path(ledger_root).mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(_ledger_path(ledger_root, ident)), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise Refused("holdout_already_used") from None
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(ad.canon(dict(entry, identity=ident)) + "\n")


def _already_used(vault):
    log = vault / "access-log.jsonl"
    if (vault / "holdout-used.marker").exists():
        return True
    return log.exists() and any(json.loads(x).get("event") == "holdout_evaluation_started" for x in log.read_text(encoding="utf-8").splitlines() if x.strip())


def _verify_before_opening(payload, crec, calendar, protocol, lock_record, freeze_record, run, evaluated_on):
    """QA-18-04/05: everything that must hold BEFORE the holdout is touched. Returns the protocol's bootstrap block."""
    if not isinstance(run, dict) or set(run) != {"evidence", "ctx", "request"}:
        raise Refused("holdout_not_authorized:run_malformed")
    if not isinstance(freeze_record, dict) or models.sha({"protocol_sha256": freeze_record.get("protocol_sha256"), "body": freeze_record.get("body")}) != freeze_record.get("selection_sha256"):
        raise Refused("freeze_record_altered")
    if not isinstance(lock_record, dict) or not isinstance(protocol, dict):
        raise Refused("lock_or_protocol_malformed")
    m = payload["design"]
    try:  # complete protocol lock: record intact, protocol/design/holdout/inputs/calendar/timeline unchanged since the lock
        vd = season.validate_design(m, payload["srows"], calendar, m["season"], m["k_folds"], m["seed"])
        season.validate_protocol(protocol, vd, final=False)
        ok, why = season.verify_lock(lock_record, protocol, vd, crec["inputs_binding_sha256"], protocol["timeline"]["eval_day"])
    except season.Refused as err:
        raise Refused(str(err)) from err
    if not ok:
        raise Refused(why)
    if freeze_record["protocol_sha256"] != lock_record["protocol_sha256"]:
        raise Refused("freeze_not_bound_to_the_locked_protocol")
    if not (_day(lock_record.get("research_lock_recorded_on")) <= _day(freeze_record["frozen_on"]) <= _day(evaluated_on)):
        raise Refused("freeze_must_follow_the_lock_and_precede_the_opening")
    mc, b = protocol["model_config"], freeze_record["body"]
    if sorted(b["features"]) != sorted(protocol["feature_allowlist"]):
        raise Refused("frozen_features_not_protocol_allowlist")
    if b["model_name"] not in mc["candidate_grid"] or b["params"] not in mc["candidate_grid"][b["model_name"]]:
        raise Refused("frozen_model_not_in_protocol_grid")
    if b["calibration"].get("method") != mc["calibration"]:
        raise Refused("frozen_calibration_not_protocol")
    if b["threshold"].get("policy") != mc["threshold_rule"] or b["seed"] != protocol["seed"]:
        raise Refused("frozen_threshold_or_seed_not_protocol")
    if b.get("dev_membership_sha256") != ad.sha(m["dev_enrollments"]):
        raise Refused("freeze_dev_membership_mismatch")
    sup = protocol.get("support") or {}  # R-11: holdout eligibility is re-derived from the locked protocol thresholds BEFORE the holdout is consumed
    hold = set(m["holdout_enrollments"])
    hy = [r["label"] for r in payload["srows"] if r["enrollment_key"] in hold]
    if sum(hy) < sup.get("min_holdout_positives", 1) or len(hy) - sum(hy) < sup.get("min_holdout_negatives", 1):
        raise Refused("holdout_support_below_protocol_thresholds")
    _mode_conflict(crec.get("data_kind"), run)
    req = run["request"]
    if req.get("mode") == "RESEARCH" and req.get("dataset_manifest_sha256") is None:
        raise Refused("dataset_binding_missing")
    if req.get("dataset_manifest_sha256") is not None and req["dataset_manifest_sha256"] != crec["dataset_manifest_sha256"]:
        raise Refused("dataset_binding_mismatch")
    try:  # authorization bound to this exact frozen selection and protocol (re-verified now, at use time)
        gate.authorize_execution("S8_HOLDOUT_EVALUATION", run["evidence"], run["ctx"], dict(req, selection_sha256=freeze_record["selection_sha256"],
                                                                                           protocol_sha256=freeze_record["protocol_sha256"]))
    except gate.NotAuthorized as err:
        raise Refused("holdout_not_authorized:" + err.code) from err
    return mc["bootstrap"]


def custodian_evaluate(custody_root, calendar, protocol, lock_record, freeze_record, run, evaluated_on, ledger_root=None):
    """The ONLY route to the holdout, executed on the custody side: verifies the whole chain, consumes the single-use evaluation, applies the frozen
    pipeline and returns the aggregate report. The holdout rows never leave custody. Any later attempt (repeated, concurrent or with another
    selection) is refused: one custody = one final evaluation."""
    payload, crec = _load_custody(custody_root)
    vault = Path(custody_root) / "vault"
    ident = ledger_identity(crec, payload)
    if crec.get("data_kind") == "RESEARCH_AUTHORIZED":
        if ledger_root is None:
            raise Refused("holdout_ledger_required")
        if _overlaps(ledger_root, custody_root):
            raise Refused("holdout_ledger_must_be_independent_of_custody")
        bind = crec.get("ledger_binding")
        if not isinstance(bind, dict) or bind.get("ledger_root_sha256") != _ledger_sha(ledger_root) or _ledger_identity_problem(ledger_root, bind.get("ledger_id")):
            raise Refused("holdout_ledger_not_the_configured_one")  # R12-03: another directory or another ledger root cannot be substituted
    if _already_used(vault) or _ledger_used(ledger_root, ident):
        raise Refused("holdout_already_used")
    boot = _verify_before_opening(payload, crec, calendar, protocol, lock_record, freeze_record, run, evaluated_on)
    if ledger_root is not None:  # claim BEFORE the local marker: a crash after this point still leaves the holdout consumed
        _ledger_claim(ledger_root, ident, {"selection_sha256": freeze_record["selection_sha256"], "protocol_sha256": protocol_sha(protocol), "evaluated_on": evaluated_on})
    try:  # atomic claim: exactly one caller can create the marker
        fd = os.open(str(vault / "holdout-used.marker"), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise Refused("holdout_already_used") from None
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(ad.canon({"selection_sha256": freeze_record["selection_sha256"], "evaluated_on": evaluated_on}) + "\n")
    _log(vault, {"event": "holdout_evaluation_started", "evaluated_on": evaluated_on, "selection_sha256": freeze_record["selection_sha256"],
                 "protocol_sha256": protocol_sha(protocol), "custody_sha256": crec["custody_sha256"]})
    try:
        m = payload["design"]
        hold = set(m["holdout_enrollments"])
        rows = [r for r in payload["srows"] if r["enrollment_key"] in hold]
        feats = [payload["features"][r["enrollment_key"]] for r in rows]
        X = [{f: ft[f] for f in freeze_record["body"]["features"]} for ft in feats]
        rep = models.evaluate_frozen(freeze_record, X, [r["label"] for r in rows], [r["learner_key"] for r in rows], run, boot["eval_bins"],
                                     boot["eval_resamples"], boot["seed"], boot["eval_tail"])
    except Exception as err:  # the holdout stays consumed: a failed run is not a licence to look again
        _log(vault, {"event": "holdout_evaluation_failed", "error": type(err).__name__})
        raise
    rep["evaluation"] = {"single_use": True, "evaluated_on": evaluated_on, "protocol_sha256": protocol_sha(protocol), "n_holdout_rows": len(rows)}
    _log(vault, {"event": "holdout_evaluation_finished", "report_sha256": ad.sha(rep)})
    _write_json(vault / "evaluation-result.json", rep)
    return rep


def protocol_sha(p):
    return season.sha(p)
