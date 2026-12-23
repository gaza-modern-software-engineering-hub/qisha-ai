"""v1.20: emit the machine-readable canonical contract, the feature dictionary, the source-to-feature mapping table and the synthetic demonstration result. Standard library only.
    python -I -B scripts/v120_contract_docs.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "canonical"))
import canon_demo as demo  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_schema as cs  # noqa: E402

H = ROOT / "ML-handover-v1.20"


def main():
    c = H / "Canonical_Data_Contract"
    p = H / "Domain_Feature_Profiles"
    c.mkdir(parents=True, exist_ok=True)
    p.mkdir(parents=True, exist_ok=True)
    (c / "canonical_schema_v1.json").write_bytes((json.dumps(cs.json_schema(), indent=1, sort_keys=True) + "\n").encode("utf-8"))
    rows = ["entity\tfield\ttype_or_values\trequired\tnatural_key"]
    for e, spec in sorted(cs.json_schema()["entities"].items()):
        for f, d in sorted(spec["properties"].items()):
            rows.append("%s\t%s\t%s\t%s\t%s" % (e, f, json.dumps(d, sort_keys=True), "yes" if f in spec["required"] else "no", ",".join(spec["natural_key"])))
    (c / "Canonical_Fields.tsv").write_bytes(("\n".join(rows) + "\n").encode("utf-8"))
    frows = ["feature_id\tprofile\tunit\trequires_any\tmodality\tassessment_kind\tdelivery\tneeds_pass_flag\tneeds_max_score\tsemantics"]
    for fid, f in sorted(pf.FEATURES.items()):
        frows.append("\t".join([fid, f["profile"], f["unit"], json.dumps(f["requires_any"]), f.get("modality", ""), f.get("assessment_kind", ""), f.get("delivery", ""), str(f.get("needs_pass_flag", False)),
                                 str(f.get("needs_max_score", False)), f["semantics"]]))
    (p / "Feature_Dictionary_canonical_v1.0.tsv").write_bytes(("\n".join(frows) + "\n").encode("utf-8"))
    mrows = ["source_kind\tfeature_id\tdecision"] + ["%s\t%s\t%s" % (a, b, v) for (a, b), v in sorted(pf.MAPPING.items())]
    (p / "Source_to_Feature_Mapping.tsv").write_bytes(("\n".join(mrows) + "\n").encode("utf-8"))
    prof = {"dictionary_version": pf.DICTIONARY_VERSION, "profiles": pf.PROFILES, "domains": pf.DOMAIN_PROFILES}
    (p / "Domain_Profiles.json").write_bytes((json.dumps(prof, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    result = demo.run_demo()
    (H / "Synthetic_Multi_Domain_Demo_Result.json").write_bytes((json.dumps(result, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    print("entities", len(cs.ENTITIES), "features", len(pf.FEATURES), "mappings", len(pf.MAPPING))
    return 0


if __name__ == "__main__":
    sys.exit(main())
