"""v1.17 diagnostics, step 1 (stdlib only): per-enrollment day-28 aggregates for the 2013 DEVELOPMENT presentations of seasons B and J.
    python scripts/oulad_v117_aggregate.py
Reads only 2013 rows of the pinned release (the 2014 holdout presentations are filtered out while streaming and never kept). Streams studentVle (10.6M rows) with
constant memory. Writes ONE restricted learner-level cache per season under research-RESTRICTED/v117/ (never packaged; no learner-level output leaves that folder).
Nothing here fits a model or reads a label for selection; the label is attached later, in the exploratory analysis, from the development matrix of v1.16."""
import csv
import json
import pickle
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data-RESTRICTED" / "oulad-uci349" / "raw"
OUT = ROOT / "research-RESTRICTED" / "v117"
CUTOFF = 28
PRES = {"B": "2013B", "J": "2013J"}


def num(v):
    return None if v in ("", "?") else int(float(v))


def rows(name):
    with open(RAW / name, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            yield row


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = set(PRES.values())
    t0 = time.time()
    reg, info, length, assess, sub, site_type = {}, {}, {}, {}, defaultdict(list), {}
    for r in rows("courses.csv"):
        length[(r["code_module"], r["code_presentation"])] = num(r["module_presentation_length"])
    for r in rows("studentRegistration.csv"):
        if r["code_presentation"] in wanted:
            reg[(r["code_module"], r["code_presentation"], r["id_student"])] = (num(r["date_registration"]), num(r["date_unregistration"]))
    for r in rows("studentInfo.csv"):
        if r["code_presentation"] in wanted:
            info[(r["code_module"], r["code_presentation"], r["id_student"])] = {"final_result": r["final_result"], "prev_attempts": num(r["num_of_prev_attempts"]), "credits": num(r["studied_credits"])}
    for r in rows("assessments.csv"):
        if r["code_presentation"] in wanted:
            assess[r["id_assessment"]] = {"module": r["code_module"], "pres": r["code_presentation"], "type": r["assessment_type"], "date": num(r["date"]), "weight": num(r["weight"])}
    for r in rows("studentAssessment.csv"):
        a = assess.get(r["id_assessment"])
        if a is not None:
            sub[(a["module"], a["pres"], r["id_student"])].append((r["id_assessment"], num(r["date_submitted"]), num(r["is_banked"]), num(r["score"])))
    for r in rows("vle.csv"):
        if r["code_presentation"] in wanted:
            site_type[(r["code_module"], r["code_presentation"], r["id_site"])] = r["activity_type"]
    print("small tables %.0fs" % (time.time() - t0), flush=True)
    clicks = defaultdict(lambda: defaultdict(int))     # enrollment -> day -> clicks (sum of all rows of the day: SUM_ALL_ROWS)
    nrows = defaultdict(lambda: defaultdict(int))      # enrollment -> day -> number of source rows
    sites = defaultdict(set)
    types = defaultdict(lambda: defaultdict(int))
    after = defaultdict(int)                           # rows after the cutoff (counted, not kept)
    seen = 0
    with open(RAW / "studentVle.csv", newline="", encoding="utf-8") as f:
        rd = csv.reader(f)
        next(rd)
        for row in rd:
            if row[1] not in wanted:
                continue
            seen += 1
            d = num(row[4])
            k = (row[0], row[1], row[2])
            if d is None:
                after[k] += 0
                continue
            if d > CUTOFF:
                after[k] += 1
                continue
            c = num(row[5])
            clicks[k][d] += 0 if c is None else c
            nrows[k][d] += 1
            sites[k].add(row[3])
            types[k][site_type.get((row[0], row[1], row[3]), "unknown")] += 1
    print("studentVle streamed %.0fs; 2013 rows seen %d" % (time.time() - t0, seen), flush=True)
    for s, p in PRES.items():
        out = {}
        for k in reg:
            if k[1] != p:
                continue
            out[k] = {"reg": reg[k][0], "unreg": reg[k][1], "info": info.get(k), "length": length.get((k[0], k[1])),
                      "days": dict(clicks.get(k, {})), "rows_per_day": dict(nrows.get(k, {})), "sites": len(sites.get(k, ())), "types": dict(types.get(k, {})),
                      "after_cutoff_rows": after.get(k, 0), "subs": sub.get(k, [])}
        a = {i: v for i, v in assess.items() if v["pres"] == p}
        with open(OUT / ("agg-%s.pkl" % s), "wb") as f:
            pickle.dump({"season": s, "presentation": p, "enrollments": out, "assessments": a, "cutoff": CUTOFF}, f)
        print(s, "enrollments", len(out), "assessments", len(a), flush=True)
    print("done %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    sys.exit(main())
