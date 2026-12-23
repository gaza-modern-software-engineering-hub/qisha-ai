"""v1.21: writes the contract artifacts (additive OpenAPI + replayable walkthrough) and the handover tables from code and the recorded synthetic evidence.
    python -I -B scripts/v121_tables.py <handover-dir> [--no-walkthrough]
Standard library only. Nothing here reads real data."""
import collections
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("qale21", "canonical", "xai", "skill", "training"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
import canon_profiles as pf  # noqa: E402
import canon_readiness as rd  # noqa: E402
import q21_contract as qc  # noqa: E402
import q21_objectives as ob  # noqa: E402
import q21_scenarios as sc  # noqa: E402
import q21_sim as sim  # noqa: E402

EVID = ROOT / "verification" / "l2" / "v121"


def tsv(path, header, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(header) + "\n")
        for r in rows:
            f.write("\t".join(str(r.get(h, "")).replace("\t", " ").replace("\n", " ") for h in header) + "\n")


def contracts(walk=True):
    out = ROOT / "contracts" / "integration"
    with open(out / "qale21-api.openapi.json", "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(qc.openapi(), indent=1, sort_keys=True) + "\n")
    if walk:
        with tempfile.TemporaryDirectory() as d:
            w = qc.walkthrough(d)
        (out / "examples").mkdir(exist_ok=True)
        with open(out / "examples" / "qale21_walkthrough.json", "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"evidence_class": "SIMULATED", "note": "synthetic institution; every approval is SIMULATED; replayed by tests/qale21", "steps": w}, indent=1, sort_keys=True, default=str) + "\n")


def feature_compat(dest):
    views = {}
    for tenant, kind, doms, outs in (("INST-A-UNIVERSITY", "UNIVERSITY", ["UNIVERSITY", "ONLINE"], ("WITHDRAWAL", "PROGRESSION")), ("INST-B-VOCATIONAL", "VOCATIONAL", ["VOCATIONAL"], ("COMPLETION",)),
                                    ("INST-C-FACE-TO-FACE", "FACE_TO_FACE", ["FACE_TO_FACE"], ("WITHDRAWAL",)), ("INST-D-ONLINE", "ONLINE", ["ONLINE"], ("WITHDRAWAL",))):
        _, view = sim.private_rows(tenant, doms, "WITHDRAWAL_RISK", {1: 30}, 3, sim.spec(kind=kind, outcomes=outs, days=15))
        views[tenant] = (view, doms)
    rows = ob.feature_compatibility_table(views)
    tsv(dest / "Institutional_Feature_Compatibility.tsv", ["tenant", "domains", "feature", "profile", "status", "reasons", "signature"], rows)
    return rows


def target_matrix(dest):
    rows = []
    sources = list(rd.TARGETS) + ["T01_WITHDRAWAL_AFTER_DAY28"]
    for tid in sorted(set(sources)):
        for o, spec in ob.OBJECTIVES.items():
            if spec["kind"] != "PREDICTION":
                continue
            r = ob.target_route(tid, o)
            rows.append({"model_target": tid, "objective": o, "objective_target": spec["target_id"], "semantics": rd.TARGETS.get(tid, {}).get("semantics", "UNREGISTERED"), "routing": r["status"], "reasons": ",".join(r["reasons"])})
    tsv(dest / "Target_Compatibility_Matrix.tsv", ["model_target", "objective", "objective_target", "semantics", "routing", "reasons"], rows)


def strategy_table(dest):
    p = EVID / "scenario_X.json"
    if not p.exists():
        return
    d = json.loads(p.read_text(encoding="utf-8"))
    agg = collections.defaultdict(lambda: {"n": 0, "ap": [], "brier": [], "abstain": 0, "selected": 0, "claims": collections.Counter(), "dev_ap": []})
    for r in d["rows"]:
        if r["strategy"] == "RULE_SELECTION":
            agg[(r["scenario"], r["dev_n"], (r["selected"] or "NONE_SELECTED").split("[")[0])]["selected"] += 1
            continue
        base = r["strategy"].split("[")[0]
        k = (r["scenario"], r["dev_n"], base)
        a = agg[k]
        a["n"] += 1
        if r["status"] == "OK":
            a["ap"].append(r["test_ap"])
            a["brier"].append(r["test_brier"])
            a["dev_ap"].append(r["dev_ap"])
            if r.get("pooling_claim"):
                a["claims"][r["pooling_claim"]] += 1
        else:
            a["abstain"] += 1
    rows = []
    for (scen, n, strat), a in sorted(agg.items()):
        m = lambda xs: "%.3f" % (sum(xs) / len(xs)) if xs else "NA"
        rows.append({"scenario": scen, "institution_dev_rows": n, "strategy": strat, "runs": a["n"], "abstained_or_not_compatible": a["abstain"], "mean_dev_ap": m(a["dev_ap"]), "mean_test_ap": m(a["ap"]),
                     "mean_test_brier": m(a["brier"]), "times_selected_by_rule": a["selected"], "pooling_claims": ";".join("%s=%d" % kv for kv in sorted(a["claims"].items())),
                     "evidence_class": "SIMULATED", "reading": "mechanism on invented data; two seeds; not a performance claim"})
    tsv(dest / "Adaptive_Strategy_Comparison.tsv", ["scenario", "institution_dev_rows", "strategy", "runs", "abstained_or_not_compatible", "mean_dev_ap", "mean_test_ap", "mean_test_brier",
                                                    "times_selected_by_rule", "pooling_claims", "evidence_class", "reading"], rows)


def research_register(dest):
    rows = []
    notes = {"OULAD_RESEARCH_LOGISTIC": "OULAD 2013 development models; the 2014 holdout is consumed; no independent external validation",
             "UPV_RESEARCH_LOGISTIC": "target semantics unresolved (UPV dropout definition not confirmed)", "UCI697_RESEARCH_PROGRESSION": "temporal and external validity unverified; no calibration evidence"}
    for name, card in sc.RESEARCH_CARDS.items():
        el = rd.model_eligibility(card, ob.OBJECTIVES["WITHDRAWAL_RISK"]["target_id"], {f: {"status": "AVAILABLE"} for f in card["feature_ids"]})
        rows.append({"model": name, "target_id": card["target_id"], "semantics": card["semantics_status"], "evaluation": card["evaluation"], "registry_state": card["registry_state"],
                     "eligible_as_public_baseline": "NO", "v1.20_eligibility_reasons": ";".join(el["reasons"]), "note": notes[name]})
    rows.append({"model": "SYNTHETIC mechanism baselines (scenarios only)", "target_id": "qale21-target/*", "semantics": "RESOLVED", "evaluation": "NONE", "registry_state": "MECHANISM_ONLY_SYNTHETIC",
                 "eligible_as_public_baseline": "MECHANISM_TESTS_ONLY", "v1.20_eligibility_reasons": "", "note": "explicitly synthetic; never a qualified baseline; cannot become MODEL_ELIGIBLE for a real institution"})
    rows.append({"model": "Future qualified baseline", "target_id": "(its own)", "semantics": "must be RESOLVED", "evaluation": "must be EXTERNAL_VALIDATION", "registry_state": "(none yet)",
                 "eligible_as_public_baseline": "ONLY_VIA register_public_baseline origin=PUBLIC_QUALIFIED", "v1.20_eligibility_reasons": "", "note": "needs independent external validation, resolved target, rights, calibration evidence"})
    tsv(dest / "Research_Model_Eligibility_Register.tsv", ["model", "target_id", "semantics", "evaluation", "registry_state", "eligible_as_public_baseline", "v1.20_eligibility_reasons", "note"], rows)


def main():
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    contracts(walk="--no-walkthrough" not in sys.argv)
    n = len(feature_compat(dest))
    target_matrix(dest)
    strategy_table(dest)
    research_register(dest)
    print("written; feature rows", n)


if __name__ == "__main__":
    main()
