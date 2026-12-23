"""Deterministic SYNTHETIC OULAD-shaped fixtures (fictional; not derived from any real data). Writes the seven documented CSV tables."""
import csv
import json
from pathlib import Path

MODULES = ("AAA", "BBB")
PRESENTATIONS = ("2013B", "2013J", "2014B", "2014J")
LENGTH = {"2013B": 240, "2013J": 260, "2014B": 240, "2014J": 260}


class Lcg:
    def __init__(self, seed):
        self.s = seed % (2 ** 31)

    def next(self, n):
        self.s = (1103515245 * self.s + 12345) % (2 ** 31)
        return (self.s >> 8) % n


def build(seed=7, per=60, pool=150):
    r = Lcg(seed)
    T = {k: [] for k in ("studentInfo", "courses", "studentRegistration", "assessments", "studentAssessment", "studentVle", "vle")}
    aid = 5000
    for m in MODULES:
        for p in PRESENTATIONS:
            T["courses"].append([m, p, str(LENGTH[p])])
            sites = []
            for j in range(10):
                sid = 900000 + (len(T["vle"]) + 1)
                sites.append(sid)
                T["vle"].append([str(sid), m, p, "resource" if j % 2 else "forumng", "" if j % 4 == 0 else str(j), "" if j % 4 == 0 else str(j + 3)])
            ass = []
            for d in (20, 60, 120):
                aid += 1
                ass.append((aid, d))
                T["assessments"].append([m, p, str(aid), "TMA", str(d), "30"])
            ids = []
            for i in range(per):
                ids.append(1000 + (r.next(pool)))
            ids = sorted(set(ids))
            for sid in ids:
                wd_roll = r.next(100)
                wd_kind = "late" if wd_roll < 20 else ("early" if wd_roll < 26 else None)
                reg = -(r.next(30)) + (r.next(8) if r.next(10) == 0 else 0)
                unreg = ""
                if wd_kind == "late":
                    unreg = str(40 + r.next(150))
                elif wd_kind == "early":
                    unreg = str(max(reg + 1, 5 + r.next(22)))
                result = "Withdrawn" if unreg else ("Pass", "Fail", "Distinction")[r.next(3)]
                T["studentInfo"].append([m, p, str(sid), ("M", "F")[r.next(2)], "Region%d" % r.next(5), "A Level", "%d0-%d0%%" % (r.next(9), r.next(9) + 1),
                                         "0-35", "0", "60", "N", result])
                T["studentRegistration"].append([m, p, str(sid), str(reg), unreg])
                act_p = 35 if wd_kind == "late" else 70
                for day in range(max(reg, 0), 29):
                    if r.next(100) < act_p:
                        first = r.next(len(sites))
                        for site in {sites[first], sites[(first + 1 + r.next(4)) % len(sites)]} if r.next(2) else {sites[first]}:
                            click = "" if r.next(100) == 0 else str(1 + r.next(20))
                            T["studentVle"].append([m, p, str(sid), str(site), str(day), click])
                for k, (a, d) in enumerate(ass):
                    if r.next(100) < (40 if wd_kind == "late" else 80):
                        date = (15 + r.next(14)) if k == 0 else d + r.next(10)
                        T["studentAssessment"].append([str(a), str(sid), str(date), "1" if r.next(50) == 0 else "0", str(40 + r.next(60))])
    # exact duplicate row (replay) in the click table: identical duplicates are advisory, not blocking
    return T


HEADERS = {"studentInfo": ("code_module", "code_presentation", "id_student", "gender", "region", "highest_education", "imd_band", "age_band",
                           "num_of_prev_attempts", "studied_credits", "disability", "final_result"),
           "courses": ("code_module", "code_presentation", "length"),
           "studentRegistration": ("code_module", "code_presentation", "id_student", "date_registration", "date_unregistration"),
           "assessments": ("code_module", "code_presentation", "id_assessment", "assessment_type", "date", "weight"),
           "studentAssessment": ("id_assessment", "id_student", "date_submitted", "is_banked", "score"),
           "studentVle": ("code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"),
           "vle": ("id_site", "code_module", "code_presentation", "activity_type", "week_from", "week_to")}


def write(directory, tables=None, **kw):
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    T = tables if tables is not None else build(**kw)
    for name, head in HEADERS.items():
        with open(d / (name + ".csv"), "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\n")
            w.writerow(head)
            w.writerows(T[name])
    (d / "dataset-kind.json").write_text(json.dumps({"data_kind": "SYNTHETIC"}) + "\n", encoding="utf-8")
    return d


CALENDAR = {p: {"origin": o, "horizon_day": LENGTH[p], "label_available_day": LENGTH[p]} for p, o in
            (("2013B", 0), ("2013J", 243), ("2014B", 365), ("2014J", 608))}

if __name__ == "__main__":
    import sys
    write(sys.argv[1])
