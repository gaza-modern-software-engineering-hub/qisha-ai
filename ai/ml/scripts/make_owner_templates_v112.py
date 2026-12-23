"""Writes UNSIGNED decision-record templates in the exact gate schema (qisha-decision-record/1) under planning/decisions/pending/.
decision is PENDING_NOT_SIGNED, so gate.verify_item refuses each of them; they authorize nothing. Then proves the refusal.
Run: python -I -B scripts/make_owner_templates_v112.py"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import gate  # noqa: E402

STAGES = {"RIGHTS_RECEIPT": ["S1_ACQUISITION_INSPECTION"],  # v1.13: NOT_PINNED records cover S1 only; a record naming the pinned release is needed for S2+
          "DATASET_ACCESS_AUTHORIZED": ["S1_ACQUISITION_INSPECTION"],
          "DEPENDENCY_AMENDMENT_APPROVED": ["S1_ACQUISITION_INSPECTION", "S2_G_ML_02_ASSESSMENT", "S3_RESEARCH_AUTHORIZATION", "S4_TARGET_FEATURE_PREPARATION", "S5_TEMPORAL_PARTITIONING",
                                            "S6_PROTOCOL_LOCK", "S7_DEVELOPMENT_TRAINING", "S8_HOLDOUT_EVALUATION"]}
AUTH = {"RIGHTS_RECEIPT": "RIGHTS_AUTHORITY_NAME_TO_BE_SET", "DATASET_ACCESS_AUTHORIZED": "Ahmed", "DEPENDENCY_AMENDMENT_APPROVED": "Ahmed"}
LOCK = ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt"


def template(item):
    desc, action, role, _p, basis = gate.ITEMS[item]
    return {"schema": gate.RECORD_SCHEMA, "item": item, "action": action, "purpose": "retrospective_portability_withdrawal_day28", "dataset_id": "OULAD",
            "dataset_version": gate.NOT_PINNED, "applies_to": STAGES[item], "authority": AUTH[item], "authority_role": role,
            "basis": "TO_BE_SET_BY_AUTHORITY(" + " | ".join(gate.BASES) + ")", "decision": "PENDING_NOT_SIGNED", "issued_on": "TO_BE_SET_BY_AUTHORITY",
            "expires_on": None,
            "artifact_sha256": hashlib.sha256(LOCK.read_bytes()).hexdigest() if item == "DEPENDENCY_AMENDMENT_APPROVED" else None}


def main():
    out = ROOT / "planning" / "decisions" / "pending"
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    for item in STAGES:
        rec = template(item)
        assert set(rec) == gate.RECORD_KEYS, item
        name = item + ".record.TEMPLATE.v1.12.json"
        text = json.dumps(rec, indent=1, sort_keys=True) + "\n"
        (out / name).write_text(text, encoding="utf-8", newline="\n")
        with tempfile.TemporaryDirectory() as d:  # prove the gate refuses the unsigned template
            Path(d, name).write_text(text, encoding="utf-8", newline="\n")
            ctx = {"evidence_root": d, "now": "2026-12-06", "purpose": rec["purpose"], "dataset_id": "OULAD", "dataset_version": rec["dataset_version"],
                   "authorities": {"Ahmed": ["PRODUCT_OWNER"]}}
            why, _r = gate.verify_item(item, {"record_path": name, "decision_record_sha256": hashlib.sha256(text.encode()).hexdigest()}, ctx, "S3_RESEARCH_AUTHORIZATION")
        assert why is not None, item
        report[item] = {"file": "planning/decisions/pending/" + name, "gate_refusal": why, "authorizes": False}
    (ROOT / "verification" / "l2" / "owner-templates-refusal-v1.12.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
