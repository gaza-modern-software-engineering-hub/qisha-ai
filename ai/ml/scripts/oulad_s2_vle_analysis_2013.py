"""S2 (G-ML-02) assessment, 2013 presentations only: why studentVle repeats keys and what the SUM / DROP-EXACT-REPEATS readings change in the day<=28 window.
Label-free (reads studentVle and vle only), aggregates only, standard library.

    python -I -B scripts/oulad_s2_vle_analysis_2013.py <dir-with-csv> <out.json>
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

CUTOFF = 28
PRESENTATIONS = ("2013B", "2013J")


def analyse(data, pres):
    with open(Path(data) / "vle.csv", encoding="utf-8-sig", newline="") as f:
        activity = {r["id_site"]: r["activity_type"] for r in csv.DictReader(f) if r["code_presentation"] == pres}
    keys, clicks_all, clicks_exact = {}, Counter(), Counter()
    by_type_rows, by_type_repeat = Counter(), Counter()
    summed, dropped = {}, {}  # (enrollment, day) -> clicks, window only
    seen, previous, adjacent, exact_rows, rows = set(), None, 0, 0, 0
    with open(Path(data) / "studentVle.csv", encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f, strict=True)
        head = next(rd)
        m, p, s, i, d, c = (head.index(x) for x in ("code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"))
        for rec in rd:
            if rec[p] != pres:
                continue
            day, n = int(rec[d]), int(rec[c])
            enr = (rec[m], rec[s])
            key = (enr, rec[i], day)
            kind = activity.get(rec[i], "<unknown>")
            rows += 1
            keys[key] = keys.get(key, 0) + 1
            by_type_rows[kind] += 1
            if keys[key] > 1:
                by_type_repeat[kind] += 1
            clicks_all[min(n, 10)] += 1
            exact = (key, n)
            first = exact not in seen
            seen.add(exact)
            if not first:
                exact_rows += 1
                clicks_exact[min(n, 10)] += 1
                adjacent += previous == exact
            previous = exact
            if day <= CUTOFF:
                summed[(enr, day)] = summed.get((enr, day), 0) + n
                dropped[(enr, day)] = dropped.get((enr, day), 0) + (n if first else 0)

    def per_enrollment(table):
        total, days = Counter(), Counter()
        for (enr, _day), v in table.items():
            total[enr] += v
            days[enr] += v > 0
        return total, days

    ta, da = per_enrollment(summed)
    tb, db = per_enrollment(dropped)
    changed = [(ta[e] - tb[e]) / ta[e] for e in ta if ta[e] != tb[e]]
    changed.sort()
    q = lambda x: round(changed[int(x * (len(changed) - 1))], 4) if changed else None
    return {
        "rows": rows,
        "rows_per_key": {str(k): v for k, v in sorted(Counter(keys.values()).items())},
        "exact_repeat_rows": exact_rows,
        "exact_repeat_rows_immediately_after_their_twin": adjacent,
        "click_value_share_all_rows": {("10+" if k == 10 else str(k)): round(v / rows, 4) for k, v in sorted(clicks_all.items())},
        "click_value_share_exact_repeats": {("10+" if k == 10 else str(k)): round(v / exact_rows, 4) for k, v in sorted(clicks_exact.items())},
        "repeat_row_share_by_activity_type": {k: round(by_type_repeat[k] / v, 4) for k, v in sorted(by_type_rows.items()) if v >= 1000},
        "feature_impact_day_le_28": {
            "enrollments_with_activity": len(ta),
            "enrollments_whose_active_days_differ": sum(1 for e in da if da[e] != db[e]),
            "enrollments_whose_click_total_differs": len(changed),
            "relative_click_reduction_among_those": {"median": q(0.5), "p90": q(0.9), "max": q(1.0)},
        },
    }


if __name__ == "__main__":
    out = {"scope": "S2_G_ML_02_ASSESSMENT", "labels_read": False, "years": ["2013"], "by_presentation": {x: analyse(sys.argv[1], x) for x in PRESENTATIONS}}
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print("ok")
