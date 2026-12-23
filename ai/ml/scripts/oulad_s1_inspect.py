"""S1 inspection of an acquired OULAD release: per-file pin, integrity and quality counts, temporal coverage. Aggregates only, no identifiers, standard library only.

Holdout rule: no outcome information about a 2014 presentation is produced. The two outcome-bearing columns (studentInfo.final_result and
studentRegistration.date_unregistration) are summarised for 2013 presentations ONLY, and no all-years figure for them is written (it would reveal 2014 by subtraction).

    python -I -B scripts/oulad_s1_inspect.py <dir-with-the-seven-csv-files> <out.json>
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "oulad"))
import adapter as ad  # noqa: E402

OUTCOME_COLUMNS = ("studentRegistration.date_unregistration", "studentInfo.final_result")
DEV_YEAR = "2013"


def by_presentation(rows):
    return dict(sorted(Counter(r["code_presentation"] for r in rows).items()))


def span(values):
    v = [x for x in values if x is not None]
    return {"min": min(v), "max": max(v), "missing": len(values) - len(v)} if v else {"min": None, "max": None, "missing": len(values)}


def vle_dates(path):
    """Streaming min/max event day per presentation (studentVle is not held in memory)."""
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        head = next(rd)
        p, d = head.index("code_presentation"), head.index("date")
        for rec in rd:
            if len(rec) != len(head) or not ad.INT.match(rec[d]):
                continue
            day = int(rec[d])
            cur = out.setdefault(rec[p], [day, day, 0])
            cur[0], cur[1], cur[2] = min(cur[0], day), max(cur[1], day), cur[2] + 1
    return {k: {"min": a, "max": b, "rows": n} for k, (a, b, n) in sorted(out.items())}


def inspect(data_dir):
    tables, manifest, issues = ad.load_tables(data_dir, stream_vle=True)
    rep = ad.integrity(tables, issues)
    info, reg = tables["studentInfo"], tables["studentRegistration"]
    dev_info = [r for r in info if r["code_presentation"].startswith(DEV_YEAR)]
    dev_reg = [r for r in reg if r["code_presentation"].startswith(DEV_YEAR)]
    classes = {}
    for r in dev_info:
        classes.setdefault(r["code_presentation"], Counter())[r["final_result"] or "<missing>"] += 1
    unreg = {}
    for r in dev_reg:
        c = unreg.setdefault(r["code_presentation"], Counter())
        d = r["date_unregistration"]
        c["no_unregistration" if d is None else ("on_or_before_day_28" if d <= ad.CUTOFF else "after_day_28")] += 1
    dev_wd = {ad._key(r, ad.KEYS["studentInfo"]) for r in dev_info if r["final_result"] == ad.WITHDRAWN}
    dev_un = {ad._key(r, ad.KEYS["studentRegistration"]) for r in dev_reg if r["date_unregistration"] is not None}
    learners = {y: {r["id_student"] for r in info if r["code_presentation"].startswith(y)} for y in sorted({r["code_presentation"][:4] for r in info})}
    return {
        "scope": "S1_ACQUISITION_INSPECTION",
        "holdout_rule": "no outcome information about 2014 presentations is produced",
        "manifest": manifest,
        "missing_and_type_issues_excluding_outcome_columns": {k: v for k, v in rep["issues"].items() if not k.endswith(OUTCOME_COLUMNS)},
        "duplicates": rep["duplicates"],
        "orphans": rep["orphans"],
        "blocking": rep["blocking"],
        "temporal_coverage": {
            "enrollments_by_presentation": by_presentation(info),
            "course_length_days": {k: span([r["length"] for r in tables["courses"] if r["code_presentation"] == k]) for k in sorted({r["code_presentation"] for r in tables["courses"]})},
            "registration_day": {k: span([r["date_registration"] for r in reg if r["code_presentation"] == k]) for k in sorted({r["code_presentation"] for r in reg})},
            "vle_event_day": vle_dates(Path(data_dir) / "studentVle.csv"),
            "distinct_learners_by_year": {y: len(s) for y, s in learners.items()},
            "learners_in_both_2013_and_2014": len(learners.get("2013", set()) & learners.get("2014", set())),
        },
        "development_2013_only": {
            "final_result_by_presentation": {k: dict(sorted(v.items())) for k, v in sorted(classes.items())},
            "unregistration_timing_by_presentation": {k: dict(sorted(v.items())) for k, v in sorted(unreg.items())},
            "unregistered_without_withdrawn_result": len(dev_un - dev_wd),
            "withdrawn_result_without_unregistration": len(dev_wd - dev_un),
            "unregistration_before_registration": sum(1 for r in dev_reg if r["date_unregistration"] is not None and r["date_registration"] is not None
                                                      and r["date_unregistration"] < r["date_registration"]),
        },
    }


if __name__ == "__main__":
    out = inspect(sys.argv[1])
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(out["manifest"]["dataset_manifest_sha256"])
