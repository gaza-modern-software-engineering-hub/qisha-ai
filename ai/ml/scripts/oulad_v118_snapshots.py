"""v1.18: day-28 feature snapshots and DESCRIPTIVE analysis on the 2013 development presentations (stdlib only; no model is fitted, nothing is selected).
    python -I -B scripts/oulad_v118_snapshots.py
2014 rows are dropped while streaming. Learner-level snapshots go to research-RESTRICTED/v118/ (never packaged); aggregates (small cells suppressed) and
content-addressed manifests go to verification/l2/v118/. A snapshot is immutable: a different content under an existing name is refused."""
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "oulad"))
import features_v12 as fx  # noqa: E402
import research_v118 as rv  # noqa: E402

RAW = ROOT / "data-RESTRICTED" / "oulad-uci349" / "raw"
RES = ROOT / "research-RESTRICTED" / "v118"
OUT = ROOT / "verification" / "l2" / "v118"
PRES = {"B": "2013B", "J": "2013J"}
VARIANTS = [(0, "SUM_ALL_ROWS"), (7, "SUM_ALL_ROWS"), (14, "SUM_ALL_ROWS"), (0, "DROP_EXACT_DUPLICATES"), (0, "MAX_PER_SITE_DAY")]
MINCELL = 10


def num(v):
    return None if v in ("", "?") else int(float(v))


def table(name):
    with open(RAW / name, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def load():
    wanted = set(PRES.values())
    reg, final, assess, subs, act = {}, {}, defaultdict(list), defaultdict(list), defaultdict(list)
    for r in table("studentRegistration.csv"):
        if r["code_presentation"] in wanted:
            reg[(r["code_module"], r["code_presentation"], r["id_student"])] = (num(r["date_registration"]), num(r["date_unregistration"]))
    for r in table("studentInfo.csv"):
        if r["code_presentation"] in wanted:
            final[(r["code_module"], r["code_presentation"], r["id_student"])] = r["final_result"] == "Withdrawn"
    where = {}
    for r in table("assessments.csv"):
        if r["code_presentation"] in wanted:
            where[r["id_assessment"]] = (r["code_module"], r["code_presentation"])
            assess[where[r["id_assessment"]]].append({"id": r["id_assessment"], "deadline": num(r["date"])})
    for r in table("studentAssessment.csv"):
        w = where.get(r["id_assessment"])
        if w:
            subs[w + (r["id_student"],)].append({"assessment": r["id_assessment"], "day": num(r["date_submitted"]), "banked": num(r["is_banked"])})
    with open(RAW / "studentVle.csv", newline="", encoding="utf-8") as f:
        rd = csv.reader(f)
        if next(rd)[:6] != ["code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"]:
            raise SystemExit("unexpected studentVle columns")
        intern = {}
        for row in rd:
            if row[1] in wanted and row[4] not in ("", "?") and int(row[4]) <= fx.CUTOFF:
                t = (int(row[4]), intern.setdefault(row[3], row[3]), 0 if row[5] in ("", "?") else int(row[5]))
                act[(row[0], row[1], row[2])].append(intern.setdefault(t, t))
    return reg, final, assess, subs, act


def quantile(v, q):
    s = sorted(v)
    return s[min(len(s) - 1, int(q * len(s)))]


def ranks(v):
    order = sorted(range(len(v)), key=v.__getitem__)
    r, i = [0.0] * len(v), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < MINCELL:
        return None
    x, y = ranks([p[0] for p in pairs]), ranks([p[1] for p in pairs])
    mx, my = sum(x) / len(x), sum(y) / len(y)
    den = math.sqrt(sum((i - mx) ** 2 for i in x) * sum((i - my) ** 2 for i in y))
    return None if den == 0 else sum((i - mx) * (j - my) for i, j in zip(x, y)) / den


def supp(n):
    return n if n >= MINCELL or n == 0 else "<%d" % MINCELL


def describe(rows):
    out = {}
    for fid in fx.IDS:
        v = [r["f"][fid] for r in rows if r["f"][fid] is not None]
        d = {"missing_share": 1 - len(v) / len(rows)}
        if len(v) >= MINCELL:
            d.update(mean=sum(v) / len(v), sd=math.sqrt(sum((x - sum(v) / len(v)) ** 2 for x in v) / len(v)), p10=quantile(v, 0.1), p50=quantile(v, 0.5), p90=quantile(v, 0.9))
        out[fid] = d
    return out


def write_once(path, text):
    if path.exists() and path.read_text(encoding="utf-8") != text:
        raise SystemExit("immutable snapshot differs: " + path.name)
    path.write_text(text, encoding="utf-8", newline="\n")


def main():
    RES.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    source = hashlib.sha256(b"".join((n + ":" + hashlib.sha256((RAW / n).read_bytes()).hexdigest()).encode() for n in
                                     ("assessments.csv", "studentAssessment.csv", "studentInfo.csv", "studentRegistration.csv", "studentVle.csv"))).hexdigest()
    reg, final, assess, subs, act = load()
    length = {(r["code_module"], r["code_presentation"]): num(r["module_presentation_length"]) for r in table("courses.csv")}
    report = {"label": "DESCRIPTIVE_DEVELOPMENT_ONLY_NO_MODEL", "holdout_rows_used": 0, "source_sha256": source, "seasons": {}}
    manifests = {}
    for season, pres in PRES.items():
        S = report["seasons"][season] = {"variants": {}}
        base = None
        # v1.18: the PRIMARY cohort is every eligible 2013 enrollment. v1.16 removed learners who enrol again in 2014, which conditions on the future; that
        # cohort is kept only as a flag for the historical comparison. Taken from the v1.16 development matrix, so no 2014 row is read here.
        dev = json.loads((ROOT / "research-RESTRICTED" / ("season-" + season) / "dev" / "research" / "dev-matrix.json").read_text(encoding="utf-8"))
        allowed = {str(x) for x in dev["learners"]}
        for lag, policy in VARIANTS:
            keys, why = [], Counter()
            for k in sorted(k for k in reg if k[1] == pres):
                r, u = reg[k]
                e = fx.eligible(r, u, lag=lag)
                if e is None:
                    why["registration_unknown"] += 1
                elif not e:
                    why["registered_too_late" if r + lag > fx.CUTOFF else "withdrawn_by_day_28"] += 1
                elif rv.label(u, length[k[:2]], final[k]) is None:
                    why["label_unknown_contradiction"] += 1
                else:
                    keys.append(k)
            total, with_rows = Counter(), Counter()
            for k in keys:
                total[k[0]] += 1
                with_rows[k[0]] += any(d + lag <= fx.CUTOFF for d, _s, _c in act.get(k, ()))
            coverage = {m: with_rows[m] / total[m] for m in total}
            cfg = fx.config(lag=lag, policy=policy)
            rows = []
            for k in keys:
                state, f = fx.extract({"registration_day": reg[k][0], "activity": act.get(k, []), "submissions": subs.get(k, []), "submission_coverage": True},
                                      assess[(k[0], k[1])], module_coverage=coverage[k[0]], min_coverage=cfg["min_coverage"], lag=lag, policy=policy)
                rows.append({"key": "%s.%s.%s" % k, "module": k[0], "learner": k[2], "in_v116_dev": k[2] in allowed, "y": rv.label(reg[k][1], length[k[:2]], final[k]), "state": state, "f": f})
            name = "%s-lag%d-%s" % (season, lag, policy)
            m = fx.manifest(cfg, [(r["key"], r["state"], r["f"]) for r in rows], source)
            m["labels_sha256"] = hashlib.sha256("".join("%s:%d;" % (r["key"], r["y"]) for r in rows).encode()).hexdigest()
            manifests[name] = dict(m, config={k: v for k, v in cfg.items() if k != "features"})
            write_once(RES / ("snapshot-%s.json" % name), json.dumps(rows, sort_keys=True))
            V = {"n": len(rows), "positives": sum(r["y"] for r in rows), "excluded": {k: supp(v) for k, v in why.items()},
                 "states": {k: supp(v) for k, v in Counter(r["state"] for r in rows).items()}, "module_activity_coverage": coverage,
                 "missing_share": {fid: sum(r["f"][fid] is None for r in rows) / len(rows) for fid in fx.IDS}}
            V["prevalence"] = V["positives"] / V["n"]
            if base is None:
                base = {r["key"]: r["f"] for r in rows}
                V["distributions"] = describe(rows)
                V["by_module"] = {m: {"n": total[m], "prevalence": (sum(r["y"] for r in rows if r["module"] == m) / total[m]) if sum(r["y"] for r in rows if r["module"] == m) >= MINCELL else None} for m in sorted(total)}
                cols = {fid: [r["f"][fid] for r in rows] for fid in fx.IDS}
                V["redundant_pairs_abs_spearman_ge_0_8"] = [[a, b, round(s, 3)] for i, a in enumerate(fx.IDS) for b in fx.IDS[i + 1:]
                                                           for s in [spearman(cols[a], cols[b])] if s is not None and abs(s) >= 0.8]
            else:
                common = [r for r in rows if r["key"] in base]
                diff = {}
                for fid in fx.IDS:
                    changed = sum(r["f"][fid] != base[r["key"]][fid] for r in common) / len(common)
                    if changed:
                        diff[fid] = {"share_changed": changed, "rank_correlation_with_reference": spearman([r["f"][fid] for r in common], [base[r["key"]][fid] for r in common])}
                V["against_lag0_sum_all_rows"] = {"common_enrollments": len(common), "features_changed": diff}
            S["variants"][name] = V
            print(name, V["n"], V["positives"], V["states"], flush=True)
            if lag == 0 and policy == "SUM_ALL_ROWS":
                # REV-17-04: exact reconciliation with the v1.16 development matrix as multisets (no greedy matching)
                a = Counter((str(l), x["F-T01-ACT-DAYS"], x["F-T01-SUBMITTED"], y) for l, x, y in zip(dev["learners"], dev["rows"], dev["y"]))
                b = Counter((r["learner"], r["f"]["F-T01-ACT-DAYS"], r["f"]["F-T01-SUBMITTED"], r["y"]) for r in rows if r["in_v116_dev"])
                S["reconciliation_with_v116"] = {"v116_rows": sum(a.values()), "v118_rows": sum(b.values()), "only_in_v116": sum((a - b).values()), "only_in_v118": sum((b - a).values()), "identical": a == b}
                print(season, "reconciliation", S["reconciliation_with_v116"], flush=True)
                if a != b:
                    raise SystemExit("v116_cohort_not_reconciled")
                out_rows = [r for r in rows if not r["in_v116_dev"]]
                S["excluded_by_v116_isolation"] = {"n": len(out_rows), "positives": sum(r["y"] for r in out_rows), "prevalence": sum(r["y"] for r in out_rows) / len(out_rows)}
    a, b = (report["seasons"][s]["variants"]["%s-lag0-SUM_ALL_ROWS" % s]["distributions"] for s in "BJ")
    shift = {}
    for fid in fx.IDS:
        if "mean" in a[fid] and "mean" in b[fid]:
            pooled = math.sqrt((a[fid]["sd"] ** 2 + b[fid]["sd"] ** 2) / 2)
            shift[fid] = None if pooled == 0 else (b[fid]["mean"] - a[fid]["mean"]) / pooled
    report["standardised_mean_difference_2013J_minus_2013B"] = shift
    for name, obj in (("data_analysis_v1.18.json", report), ("snapshot_manifests_v1.18.json", manifests)):
        (OUT / name).write_bytes((json.dumps(obj, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    (OUT / "feature_dictionary_v1.2.sha256").write_text(fx.config()["dictionary_sha256"] + "\n", encoding="utf-8", newline="\n")
    print("done")


if __name__ == "__main__":
    sys.exit(main())
