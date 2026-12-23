"""Source adapter v1.0 for Zenodo 10.5281/zenodo.17239943 (UPV StudentDropoutDataset, CC BY 4.0). Standard library only; synthetic fixtures in tests.
Grain of the source: course enrolment per student per academic year, ';' separated, decimal comma. Grain of the output: ONE record per student and academic year.
Declared (not hidden) limitations: the outcome column `abandono_hash` has only the hashed values A/B and the data descriptor gives no meaning; LMS values are MONTHLY aggregates
(no event times, so the day-28 cutoff of OULAD does not exist here); the extract was taken on 2023-06-28, so the 2022 outcome may be immature. A missing LMS month is not
proved to be zero: a course whose LMS shows (almost) no activity for anyone is UNOBSERVED, never zero activity."""
import csv
import io
from collections import Counter, defaultdict

SOURCE = {"title": "StudentDropoutDataset", "doi": "10.5281/zenodo.17239943", "license": "CC-BY-4.0", "publisher": "Zenodo (Igualde-Saez, Maheut, Garcia-Sabater)"}
POSITIVE_VALUE = "A"  # ASSUMPTION, see module docstring: minority value, much lower active-enrolment share; not stated by the publisher
FORBIDDEN = ("abandono_hash", "baja_fecha", "matricula_activa", "nota_asig_hash", "fecha_datos", "cred_sup", "rendimiento", "rend_total", "ajuste", "total1")
MIN_COURSE_COVERAGE = 0.05

LMS_FIELDS = {"events": "pft_events", "resource_events": "resource_events", "days_logged": "pft_days_logged", "assignments": "pft_assignment_submissions",
              "tests": "pft_test_submissions", "wifi_days": "n_wifi_days"}


class Refused(ValueError):
    pass


def number(text):
    if text is None:
        return None
    t = text.strip().replace(",", ".")
    if t == "" or t.lower() in ("na", "nan"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def columns(year, months):
    c = ["dni_hash", "tit_hash", "asi_hash", "anyo_ingreso", "dedicacion", "cred_mat_total", "abandono_hash"]
    for m in months:
        c += ["%s_%d_%d" % (v, year, m) for v in LMS_FIELDS.values()]
    return c


def read_rows(stream, year, months):
    """Yield dicts holding only the declared columns; unknown or absent columns become None (a source that never reports a field is UNAVAILABLE, not zero)."""
    reader = csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8", newline=""), delimiter=";")
    wanted = columns(year, months)
    for row in reader:
        yield {k: row.get(k) for k in wanted}


def course_coverage(rows, year, months):
    """Share of enrolled students with any LMS event in the window, per course. Computed from the cohort only (no outcome)."""
    seen, active = Counter(), Counter()
    for r in rows:
        seen[r["asi_hash"]] += 1
        if any((number(r.get("pft_events_%d_%d" % (year, m))) or 0) > 0 for m in months):
            active[r["asi_hash"]] += 1
    return {c: active[c] / seen[c] for c in seen}


def _sum(rows, name, year, months, ok=lambda r: True):
    vals = [number(r.get("%s_%d_%d" % (LMS_FIELDS[name], year, m))) for r in rows if ok(r) for m in months]
    got = [v for v in vals if v is not None]
    return sum(got) if got else None


def student_record(rows, year, months, coverage):
    """rows: all course enrolments of one student in one year. Returns {learner, year, group, y, state, f}. Only fields known at the end of the window are read."""
    first = rows[0]
    obs = [r for r in rows if coverage.get(r["asi_hash"], 0.0) >= MIN_COURSE_COVERAGE]
    f = {"S-PART-TIME": 1.0 if first["dedicacion"] == "TP" else 0.0,
         "S-YEARS-SINCE-ENROL": (year - number(first["anyo_ingreso"])) if number(first["anyo_ingreso"]) is not None else None,
         "S-CREDITS-ENROLLED": max((number(r["cred_mat_total"]) for r in rows if number(r["cred_mat_total"]) is not None), default=None),
         "S-N-COURSES": float(len(rows))}
    if obs:
        ev = _sum(obs, "events", year, months)
        ev = 0.0 if ev is None else ev
        f["E-EVENTS-SUM"] = ev
        f["E-EVENTS-PER-COURSE"] = ev / len(obs)
        f["E-ACTIVE-COURSE-SHARE"] = sum(1 for r in obs if any((number(r.get("pft_events_%d_%d" % (year, m))) or 0) > 0 for m in months)) / len(obs)
        rs = _sum(obs, "resource_events", year, months)
        f["E-RESOURCE-EVENTS-SUM"] = 0.0 if rs is None else rs
        state = "OBSERVED"
    else:
        for k in ("E-EVENTS-SUM", "E-EVENTS-PER-COURSE", "E-ACTIVE-COURSE-SHARE", "E-RESOURCE-EVENTS-SUM"):
            f[k] = None
        state = "NO_OBSERVABLE_COURSE"
    sub = [_sum(obs, "assignments", year, months), _sum(obs, "tests", year, months)]
    f["M-LMS-SUBMISSIONS"] = None if all(v is None for v in sub) else float(sum(v for v in sub if v is not None))
    wifi = [number(r.get("n_wifi_days_%d_%d" % (year, m))) for r in rows for m in months]
    wifi = [v for v in wifi if v is not None]
    f["W-WIFI-DAYS"] = float(max(wifi)) if wifi else None  # student level value repeated on each course row
    label = {r["abandono_hash"] for r in rows}
    if len(label) != 1:
        raise Refused("outcome_differs_between_rows_of_one_student")
    group = Counter(r["tit_hash"] for r in rows).most_common(1)[0][0]
    return {"learner": first["dni_hash"], "year": year, "group": group, "y": 1 if label.pop() == POSITIVE_VALUE else 0, "state": state, "f": f}


def student_records(rows, year, months):
    rows = list(rows)
    coverage = course_coverage(rows, year, months)
    by = defaultdict(list)
    for r in rows:
        by[r["dni_hash"]].append(r)
    return [student_record(v, year, months, coverage) for v in by.values()], coverage


def check_no_forbidden(feature_names):
    bad = [n for n in feature_names for b in FORBIDDEN if b in n.lower()]
    if bad:
        raise Refused("forbidden_feature:" + ",".join(bad))
