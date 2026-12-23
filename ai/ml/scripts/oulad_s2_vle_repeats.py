"""S2 (G-ML-02) assessment: how repeated studentVle keys affect click totals. Label-free (reads studentVle only), aggregates only, standard library.

For each presentation, compares the two possible readings of repeated rows on (module, student, site, day): SUM every row, or first DROP exact repeats
(same key and same click count). Reports all days and the day<=28 feature window.

    python -I -B scripts/oulad_s2_vle_repeats.py <studentVle.csv> <out.json>
"""
import csv
import json
import sys

PRESENTATIONS = ("2013B", "2013J", "2014B", "2014J")
CUTOFF = 28


def measure(path, presentation):
    rows_per_key, seen = {}, set()
    total = {"all": [0, 0, 0], "day_le_28": [0, 0, 0]}  # rows, clicks summing every row, clicks after dropping exact repeats
    mods = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f, strict=True)
        head = next(rd)
        m, p, s, i, d, c = (head.index(x) for x in ("code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"))
        for rec in rd:
            if rec[p] != presentation:
                continue
            day, clicks = int(rec[d]), int(rec[c])
            key = (((mods.setdefault(rec[m], len(mods)) << 24 | int(rec[s])) << 24 | int(rec[i])) << 12) | (day + 1024)
            rows_per_key[key] = rows_per_key.get(key, 0) + 1
            exact = key << 24 | clicks
            first = exact not in seen
            seen.add(exact)
            for name in ("all",) + (("day_le_28",) if day <= CUTOFF else ()):
                t = total[name]
                t[0] += 1
                t[1] += clicks
                t[2] += clicks if first else 0
    repeated = [n for n in rows_per_key.values() if n > 1]
    return {"unique_keys": len(rows_per_key), "keys_with_repeats": len(repeated), "max_rows_per_key": max(rows_per_key.values(), default=0),
            "windows": {k: {"rows": r, "clicks_sum_all_rows": a, "clicks_after_dropping_exact_repeats": b,
                            "share_of_clicks_in_exact_repeats": round((a - b) / a, 6) if a else None} for k, (r, a, b) in total.items()}}


if __name__ == "__main__":
    out = {"scope": "S2_G_ML_02_ASSESSMENT", "labels_read": False, "by_presentation": {p: measure(sys.argv[1], p) for p in PRESENTATIONS}}
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print("ok")
