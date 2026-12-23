"""v1.20: skill analytics on the two open datasets (D08 workbook, SBL-AR csv). Standard library only; writes AGGREGATES only (no participant row).
    python -I -B scripts/skill_v120.py [--synthetic]
Evidence levels follow pipeline/l2/skill/paired.py: observed improvement and statistical association; never a causal training effect."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "skill"))
import adapters as ad  # noqa: E402
import paired as pr  # noqa: E402

D08 = ROOT / "data-RESTRICTED" / "d08-zenodo24447994" / "raw" / "D08_main.xlsx"
SBL = ROOT / "data-RESTRICTED" / "sblar-mendeley296zf2tgdp" / "raw" / "SBL-AR_cognitive_skills_scores.csv"
OUT = ROOT / "verification" / "l2" / "v120"
RESAMPLES, SEED = 5000, 20261213


def split(people, group_key, a, b, pre_key, post_key):
    pa = {p["id"]: p[pre_key] for p in people if p[group_key] == a}
    qa = {p["id"]: p[post_key] for p in people if p[group_key] == a}
    pb = {p["id"]: p[pre_key] for p in people if p[group_key] == b}
    qb = {p["id"]: p[post_key] for p in people if p[group_key] == b}
    return pa, qa, pb, qb


def analyse(people, group_key, group_a, group_b, pre_key, post_key, scale_min, scale_max, instrument):
    pa, qa, pb, qb = split(people, group_key, group_a, group_b, pre_key, post_key)
    allpre, allpost = {**pa, **pb}, {**qa, **qb}
    report = pr.check_pairs(allpre, allpost, instrument, instrument, scale_min, scale_max)
    out = {"comparability": report, "scale": [scale_min, scale_max]}
    if not report["comparable"]:
        out["status"] = "UNAVAILABLE"
        return out
    out["status"] = "AVAILABLE"
    out["cohort_all"] = pr.cohort_gain(allpre, allpost, RESAMPLES, SEED)
    out["cohort_%s" % group_a] = pr.cohort_gain(pa, qa, RESAMPLES, SEED)
    out["cohort_%s" % group_b] = pr.cohort_gain(pb, qb, RESAMPLES, SEED)
    out["group_difference_%s_minus_%s" % (group_a, group_b)] = pr.group_difference(pa, qa, pb, qb, RESAMPLES, SEED)
    out["pretest_adjusted"] = pr.pretest_adjusted_difference(pa, qa, pb, qb, 2000, SEED)
    out["pretest_means"] = {group_a: sum(pa.values()) / len(pa), group_b: sum(pb.values()) / len(pb)}
    try:
        ng = pr.normalized_gain(allpre, allpost, scale_max)
        vals = [v for v in ng.values() if v is not None]
        out["normalized_gain"] = {"available": bool(vals), "mean": (sum(vals) / len(vals)) if vals else None, "learners_without_room_to_improve": sum(1 for v in ng.values() if v is None)}
    except pr.Unavailable as e:
        out["normalized_gain"] = {"available": False, "reason": str(e)}
    out["skill_gap"] = {"available": False, "reason": "no_institution_reference_level"}
    return out


def d08(path):
    data = ad.read_d08(path)
    people = data["people"]
    ids = {p["id"] for p in people}
    res = {"dataset": "D08 Zenodo 24447994 (CC BY 4.0)", "participants": len(people), "groups": {g: sum(1 for p in people if p["group"] == g) for g in sorted({p["group"] for p in people})},
           "design": "quasi-experimental, two intact classes (not randomised)", "assessor_basis": "mean of two assessors; assessor-level ratings unavailable",
           "id_consistency": {"ids_in_long_sheet_not_in_main_sheet": len(data["long_ids"] - ids), "ids_in_main_sheet_not_in_long_sheet": len(ids - data["long_ids"]),
                              "note": "the source README warns that experimental participant IDs in the long sheet are inconsistent; the main sheet is used as the authority and the long sheet is not used"},
           "stored_gain_check": {"mismatches_tc": sum(1 for p in people if abs(p["tc_post"] - p["tc_pre"] - p["stored_tc_gain"]) > 1e-9),
                                 "mismatches_ts": sum(1 for p in people if abs(p["ts_post"] - p["ts_pre"] - p["stored_ts_gain"]) > 1e-9)},
           "max_possible_score": "NOT_CONFIRMED (the source README says to confirm it from the instrument); normalized gain is therefore unavailable", "skills": {}}
    for skill, pre, post in (("Technical Competence", "tc_pre", "tc_post"), ("Troubleshooting Skills", "ts_pre", "ts_post")):
        scores = [p[k] for p in people for k in (pre, post)]
        res["skills"][skill] = analyse(people, "group", "Experimental", "Control", pre, post, min(0.0, min(scores)), None, ("D08-%s" % skill.replace(" ", "-"), "1", "mean_of_two_assessors"))
        res["skills"][skill]["observed_score_range"] = [min(scores), max(scores)]
    return res


def sblar(path):
    people = ad.read_sblar(path)
    res = {"dataset": "SBL-AR Mendeley 296zf2tgdp (CC BY 4.0)", "participants": len(people), "groups": {g: sum(1 for p in people if p["group"] == g) for g in sorted({p["group"] for p in people})},
           "colleges": sorted({p["college"] for p in people}), "design": "two groups; assignment procedure not stated in the data file", "skills": {}}
    res["internal_checks"] = {"gain_equals_post_minus_pre_total": sum(1 for p in people if abs(p["post_total_30"] - p["pre_total_30"] - p["gain_total_30"]) > 1e-9),
                              "total_equals_sum_of_subscales_pre": sum(1 for p in people if abs(p["pre_conceptual_11"] + p["pre_circuit_14"] + p["pre_diagnostic_5"] - p["pre_total_30"]) > 1e-9),
                              "total_equals_sum_of_subscales_post": sum(1 for p in people if abs(p["post_conceptual_11"] + p["post_circuit_14"] + p["post_diagnostic_5"] - p["post_total_30"]) > 1e-9),
                              "percent_equals_total_over_30": sum(1 for p in people if abs(p["pre_total_30"] / 30 * 100 - p["pre_percent"]) > 0.01),
                              "note": "counts are mismatches; zero means the stored columns agree with their definitions"}
    for name, pre, post, top in (("total (30)", "pre_total_30", "post_total_30", 30.0), ("conceptual (11)", "pre_conceptual_11", "post_conceptual_11", 11.0),
                                 ("circuit (14)", "pre_circuit_14", "post_circuit_14", 14.0), ("diagnostic (5)", "pre_diagnostic_5", "post_diagnostic_5", 5.0)):
        res["skills"][name] = analyse(people, "group", "Experiment", "Control", pre, post, 0.0, top, ("SBL-AR-%s" % name.split()[0], "1", "single_score_as_published"))
    res["dataset_provided_bands"] = "the file carries Low/Moderate/High bands; their cut-offs are not documented in the file and are NOT used (no mastery threshold is introduced)"
    return res


def synthetic():
    import random
    rng = random.Random(1)
    people = [{"id": "S%03d" % i, "group": "A" if i % 2 else "B", "pre": rng.uniform(2, 6), "post": 0.0} for i in range(40)]
    for p in people:
        p["post"] = p["pre"] + (1.0 if p["group"] == "A" else 0.3) + rng.gauss(0, 0.5)
    return {"label": "SYNTHETIC_MACHINERY_CHECK", "skill": analyse(people, "group", "A", "B", "pre", "post", 0.0, 10.0, ("SYN", "1", "single"))}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ["--synthetic"]:
        (OUT / "skill_synthetic.json").write_text(json.dumps(synthetic(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print("synthetic ok")
        return 0
    result = {"label": "EXPLORATORY_DESCRIPTIVE", "causal_claims": False, "d08": d08(D08), "sblar": sblar(SBL)}
    (OUT / "skill_v1.20.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print("written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
