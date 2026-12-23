"""OULAD adapter (v1.6): the seven documented CSV tables -> verified tables -> integrity report -> ML-031-B-shaped events and contexts.
Built and tested on SYNTHETIC fixtures only. No real data is read unless the activation gate passes; no network; stdlib only (no pandas).
Reports carry counts and codes, never values or identifiers. Documented event dates are NOT verified availability: every availability
statement comes from an explicit AssumptionPolicy that defaults to 'nothing assumed' (features then stay unknown)."""
import csv
import hashlib
import json
import os
import re
from array import array
from collections import Counter
from pathlib import Path

VERSION = "oulad-adapter/2"
MAX_BYTES = 4 * 1024 ** 3
CUTOFF = 28

# table -> ordered columns (exact header required) and per-column type
TABLES = {
    "studentInfo": (("code_module", "code_presentation", "id_student", "gender", "region", "highest_education", "imd_band", "age_band",
                     "num_of_prev_attempts", "studied_credits", "disability", "final_result"),
                    {"id_student": "int", "num_of_prev_attempts": "int", "studied_credits": "int"}),
    "courses": (("code_module", "code_presentation", "length"), {"length": "int"}),
    "studentRegistration": (("code_module", "code_presentation", "id_student", "date_registration", "date_unregistration"),
                            {"id_student": "int", "date_registration": "int", "date_unregistration": "int"}),
    "assessments": (("code_module", "code_presentation", "id_assessment", "assessment_type", "date", "weight"),
                    {"id_assessment": "int", "date": "int", "weight": "num"}),
    "studentAssessment": (("id_assessment", "id_student", "date_submitted", "is_banked", "score"),
                          {"id_assessment": "int", "id_student": "int", "date_submitted": "int", "is_banked": "bool01", "score": "num"}),
    "studentVle": (("code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"),
                   {"id_student": "int", "id_site": "int", "date": "int", "sum_click": "nonneg"}),
    "vle": (("id_site", "code_module", "code_presentation", "activity_type", "week_from", "week_to"),
            {"id_site": "int", "week_from": "int", "week_to": "int"}),
}
KEYS = {"studentInfo": ("code_module", "code_presentation", "id_student"), "courses": ("code_module", "code_presentation"),
        "studentRegistration": ("code_module", "code_presentation", "id_student"), "assessments": ("id_assessment",),
        "studentAssessment": ("id_assessment", "id_student"), "studentVle": ("code_module", "code_presentation", "id_student", "id_site", "date"),
        "vle": ("id_site", "code_module", "code_presentation")}
MISSING = ("", "?")  # v1.14: the official UCI release writes missing values as "?"
HEADER_ALIASES = {"courses": {"module_presentation_length": "length"}}  # v1.14: the column name in the official UCI release; the raw file is never edited
NUM = re.compile(r"^-?\d+(\.\d+)?$")
INT = re.compile(r"^-?\d+$")
PRES = re.compile(r"^20\d\d[BJ]$")
WITHDRAWN = "Withdrawn"  # the documented OULAD final_result value (v1.12 R-10; v1.11 compared with the non-existent value 'Withdrawal')
MODULE = re.compile(r"^[A-Za-z0-9]{1,8}$")
POLICY_KEYS = ("availability_lag_days", "clock_assumed", "activity_coverage_assumed", "submission_coverage_assumed", "followup_coverage_assumed",
               "label_available_lag_days", "calendar_verified")


class Refused(ValueError):
    pass


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


def policy(**kw):
    """Explicit research-assumption policy. Default = nothing assumed. Documented event dates become availability ONLY through this record."""
    p = {"availability_lag_days": None, "clock_assumed": False, "activity_coverage_assumed": False, "submission_coverage_assumed": False,
         "followup_coverage_assumed": False, "label_available_lag_days": None, "calendar_verified": False}
    if set(kw) - set(p):
        raise Refused("policy_unknown_field")
    p.update(kw)
    for k in ("availability_lag_days", "label_available_lag_days"):
        if p[k] is not None and (not isinstance(p[k], int) or isinstance(p[k], bool) or p[k] < 0):
            raise Refused("policy_lag_invalid")
    if not all(isinstance(p[k], bool) for k in POLICY_KEYS if k not in ("availability_lag_days", "label_available_lag_days")):
        raise Refused("policy_flag_invalid")
    p["policy_sha256"] = sha({k: p[k] for k in POLICY_KEYS})
    return p


def _check_policy(p):
    if not isinstance(p, dict) or sha({k: p.get(k) for k in POLICY_KEYS}) != p.get("policy_sha256"):
        raise Refused("policy_altered")


def _conv(v, kind):
    if v in MISSING:
        return None, None
    try:
        if kind == "str":
            return v, None
        if kind == "int":
            return (int(v), None) if INT.match(v) else (None, "bad_type")
        if kind == "num":
            return (v, None) if NUM.match(v) else (None, "bad_type")
        if kind == "nonneg":
            return (int(v), None) if v.isdigit() else (None, "bad_type")
        if kind == "bool01":
            return (int(v), None) if v in ("0", "1") else (None, "bad_type")
    except ValueError:
        return None, "bad_type"
    return None, "bad_type"


# v1.15: repeated studentVle keys stay BLOCKING by default. Only an independent reviewer's decision artifact (bound to G_ML_02_READY) names one of these rules.
VLE_REPEAT_RULES = ("SUM_ALL_ROWS", "DROP_IDENTICAL_ROWS")
G_ML_02_DECISION_SCHEMA = "qisha-g-ml-02-decision/1"


def repeat_rule(decision, dataset_manifest_sha256):
    """The rule named by a reviewer decision artifact for exactly this release, else None."""
    if (not isinstance(decision, dict) or set(decision) != {"schema", "dataset_manifest_sha256", "studentvle_repeated_keys"}
            or decision["schema"] != G_ML_02_DECISION_SCHEMA or decision["dataset_manifest_sha256"] != dataset_manifest_sha256
            or decision["studentvle_repeated_keys"] not in VLE_REPEAT_RULES):
        return None
    return decision["studentvle_repeated_keys"]


class VleScan(dict):
    """Result of the STREAMING pass over studentVle: the file is never held in memory. Retains only the day-28 window (per enrollment-day clicks),
    counts, hashes and integrity tallies."""


def _dup_counts(parts_k, parts_r):
    """Order-independent duplicate tally from 64-bit hashes (collision probability negligible but non-zero; documented): per key group of size g with
    d distinct row hashes: identical = g - d, conflicting = d - 1."""
    ident = conf = 0
    for kp, rp in zip(parts_k, parts_r):
        pairs = sorted(zip(kp, rp))
        i = 0
        while i < len(pairs):
            j = i
            while j < len(pairs) and pairs[j][0] == pairs[i][0]:
                j += 1
            g = j - i
            d = len({pairs[x][1] for x in range(i, j)})
            ident, conf = ident + (g - d), conf + (d - 1)
            i = j
    return ident, conf


def scan_vle(path, info_keys, site_keys, cutoff):
    cols, types = TABLES["studentVle"]
    h, size = hashlib.sha256(), 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            size += len(chunk)
    issues, perday = Counter(), {}
    seen_rows, excess = set(), {}  # v1.15: clicks carried by repeats of an identical row inside the window (used only under DROP_IDENTICAL_ROWS)
    rows = after = orph_enr = orph_site = 0
    P = 64  # v1.16: more partitions = a smaller sort at a time (peak memory); the tallies do not depend on P (a key group is never split)
    parts_k, parts_r = [array("Q") for _ in range(P)], [array("Q") for _ in range(P)]
    miss = Counter()
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rd = csv.reader(f, strict=True)
            try:
                head = next(rd)
            except StopIteration as err:
                raise Refused("table_header_missing") from err
            if tuple(head) != cols:
                raise Refused("table_header_mismatch")
            for rec in rd:
                if len(rec) != len(cols):
                    issues["row_width:studentVle"] += 1
                    continue
                rows += 1
                vals = []
                for c, v in zip(cols, rec):
                    val, bad = _conv(v, types.get(c, "str"))
                    if bad:
                        issues["bad_type:studentVle.%s" % c] += 1
                    if val is None:
                        miss[c] += 1
                    vals.append(val)
                mod, pres, stu, site, date, clicks = vals
                if mod is not None and not MODULE.match(mod):
                    issues["bad_value:studentVle.code_module"] = 1
                if pres is not None and not PRES.match(pres):
                    issues["bad_value:studentVle.code_presentation"] = 1
                if (mod, pres, stu) not in info_keys:
                    orph_enr += 1
                if (site, mod, pres) not in site_keys:
                    orph_site += 1
                kh = int.from_bytes(hashlib.blake2b(("%s|%s|%s|%s|%s" % (mod, pres, stu, site, date)).encode(), digest_size=8).digest(), "big")
                rh = int.from_bytes(hashlib.blake2b(("|".join(str(x) for x in vals)).encode(), digest_size=8).digest(), "big")
                parts_k[kh % P].append(kh)
                parts_r[kh % P].append(rh)
                if date is not None and date > cutoff:
                    after += 1
                    continue
                key = (enrollment_key(mod, pres, stu) if None not in (mod, pres, stu) else None, date)
                if key[0] is None:
                    continue
                if date is None or clicks is None:
                    perday[key] = None
                elif key in perday and perday[key] is None:
                    pass
                else:
                    perday[key] = perday.get(key, 0) + clicks
                    if rh in seen_rows:
                        excess[key] = excess.get(key, 0) + clicks
                    else:
                        seen_rows.add(rh)
    except UnicodeDecodeError as err:
        raise Refused("table_encoding_invalid") from err
    except csv.Error as err:
        raise Refused("table_csv_malformed") from err
    seen_rows = None  # v1.16: not needed after the pass; release it before the duplicate tally
    for c, n in miss.items():
        issues["missing:studentVle.%s" % c] += n
    ident, conf = _dup_counts(parts_k, parts_r)
    return VleScan(rows=rows, identical_excess=excess, perday=perday, after_cutoff=after, issues=dict(issues), orphan_enrollment=orph_enr, orphan_site=orph_site,
                   dup={"identical": ident, "conflicting": conf}, sha256=h.hexdigest(), bytes=size)


def load_tables(directory, stream_vle=False):
    """Load exactly the seven documented CSV files. Returns (tables, manifest, issues). Missing/extra files, wrong headers, links and
    oversized files are refused; unparsable cells are counted (never echoed)."""
    d = Path(directory)
    if d.is_symlink() or not d.is_dir():
        raise Refused("data_dir_invalid")
    names = {p.name for p in d.iterdir()}
    want = {t + ".csv" for t in TABLES}
    extra = {n for n in names - want if n != "dataset-kind.json"}
    if want - names or extra:
        raise Refused("table_files_missing_or_unexpected")
    tables, files, issues = {}, [], Counter()
    for t, (cols, types) in TABLES.items():
        p = d / (t + ".csv")
        if stream_vle and t == "studentVle":
            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_BYTES:
                raise Refused("table_file_invalid")
            continue
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_BYTES:
            raise Refused("table_file_invalid")
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8-sig") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("utf-8")
        except UnicodeDecodeError as err:
            raise Refused("table_encoding_invalid") from err
        rd = csv.reader(text.splitlines(), strict=True)
        try:
            head = next(rd)
        except (StopIteration, csv.Error) as err:
            raise Refused("table_header_missing") from err
        if tuple(HEADER_ALIASES.get(t, {}).get(h, h) for h in head) != cols:
            raise Refused("table_header_mismatch")
        rows = []
        try:
            for n, rec in enumerate(rd, 2):
                if len(rec) != len(cols):
                    issues["row_width:" + t] += 1
                    continue
                row = {}
                for c, v in zip(cols, rec):
                    val, bad = _conv(v, types.get(c, "str"))
                    if bad:
                        issues["bad_type:%s.%s" % (t, c)] += 1
                    row[c] = val
                rows.append(row)
        except csv.Error as err:
            raise Refused("table_csv_malformed") from err
        for c in cols:
            miss = sum(1 for r in rows if r[c] is None)
            if miss:
                issues["missing:%s.%s" % (t, c)] += miss
        for c in ("code_module",):
            if c in cols and any(r[c] is not None and not MODULE.match(r[c]) for r in rows):
                issues["bad_value:%s.%s" % (t, c)] += 1
        if "code_presentation" in cols and any(r["code_presentation"] is not None and not PRES.match(r["code_presentation"]) for r in rows):
            issues["bad_value:%s.code_presentation" % t] += 1
        tables[t] = rows
        files.append({"table": t, "file": t + ".csv", "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "rows": len(rows)})
    if stream_vle:
        info_keys = {(r["code_module"], r["code_presentation"], r["id_student"]) for r in tables["studentInfo"]}
        site_keys = {(r["id_site"], r["code_module"], r["code_presentation"]) for r in tables["vle"]}
        scan = scan_vle(d / "studentVle.csv", info_keys, site_keys, CUTOFF)
        tables["studentVle"] = scan
        for k, v in scan["issues"].items():
            issues[k] += v
        files.append({"table": "studentVle", "file": "studentVle.csv", "bytes": scan["bytes"], "sha256": scan["sha256"], "rows": scan["rows"]})
    order = {t: i for i, t in enumerate(TABLES)}
    files.sort(key=lambda f: order[f["table"]])
    manifest = {"adapter": VERSION, "files": files, "tables": len(files)}
    manifest["dataset_manifest_sha256"] = sha(manifest["files"])
    return tables, manifest, dict(sorted(issues.items()))


def _key(r, cols):
    return tuple(r[c] for c in cols)


def integrity(tables, issues):
    """Counts only. Duplicate keys (identical vs conflicting), orphans, withdrawal-field consistency. `blocking` lists failing codes."""
    rep = {"issues": dict(issues), "duplicates": {}, "orphans": {}, "consistency": {}}
    for t, cols in KEYS.items():
        if isinstance(tables[t], VleScan):
            rep["duplicates"][t] = dict(tables[t]["dup"])
            continue
        groups = {}
        for r in tables[t]:
            groups.setdefault(_key(r, cols), []).append(canon(r))
        ident = sum(len(g) - len(set(g)) for g in groups.values())
        conf = sum(len(set(g)) - 1 for g in groups.values())
        rep["duplicates"][t] = {"identical": ident, "conflicting": conf}
    courses = {_key(r, KEYS["courses"]) for r in tables["courses"]}
    info = {_key(r, KEYS["studentInfo"]) for r in tables["studentInfo"]}
    reg = {_key(r, KEYS["studentRegistration"]) for r in tables["studentRegistration"]}
    assess = {r["id_assessment"]: (r["code_module"], r["code_presentation"]) for r in tables["assessments"]}
    sites = {(r["id_site"], r["code_module"], r["code_presentation"]) for r in tables["vle"]}
    o = rep["orphans"]
    o["studentInfo_course"] = sum(1 for r in tables["studentInfo"] if (r["code_module"], r["code_presentation"]) not in courses)
    o["registration_info"] = sum(1 for k in reg if k not in info)
    o["info_registration"] = sum(1 for k in info if k not in reg)
    o["registration_course"] = sum(1 for r in tables["studentRegistration"] if (r["code_module"], r["code_presentation"]) not in courses)
    o["vle_course"] = sum(1 for r in tables["vle"] if (r["code_module"], r["code_presentation"]) not in courses)
    o["assessment_course"] = sum(1 for r in tables["assessments"] if (r["code_module"], r["code_presentation"]) not in courses)
    o["studentAssessment_assessment"] = sum(1 for r in tables["studentAssessment"] if r["id_assessment"] not in assess)
    o["studentAssessment_enrollment"] = sum(1 for r in tables["studentAssessment"] if r["id_assessment"] in assess and assess[r["id_assessment"]] + (r["id_student"],) not in info)
    if isinstance(tables["studentVle"], VleScan):
        o["studentVle_enrollment"], o["studentVle_site"] = tables["studentVle"]["orphan_enrollment"], tables["studentVle"]["orphan_site"]
    else:
        o["studentVle_enrollment"] = sum(1 for r in tables["studentVle"] if _key(r, KEYS["studentInfo"]) not in info)
        o["studentVle_site"] = sum(1 for r in tables["studentVle"] if (r["id_site"], r["code_module"], r["code_presentation"]) not in sites)
    unreg = {_key(r, KEYS["studentRegistration"]) for r in tables["studentRegistration"] if r["date_unregistration"] is not None}
    wd = {_key(r, KEYS["studentInfo"]) for r in tables["studentInfo"] if r["final_result"] == WITHDRAWN}
    rep["consistency"] = {"unregistered_without_withdrawal_result": len(unreg - wd), "withdrawal_result_without_unregistration": len(wd - unreg),
                          "unregistration_before_registration": sum(1 for r in tables["studentRegistration"] if r["date_unregistration"] is not None
                                                                    and r["date_registration"] is not None and r["date_unregistration"] < r["date_registration"])}
    rep["blocking"] = sorted([k for k in issues if k.startswith(("bad_type", "row_width", "bad_value"))] +
                             ["duplicate_conflict:" + t for t, v in rep["duplicates"].items() if v["conflicting"]] +
                             ["orphan:" + k for k, v in o.items() if v])
    rep["advisory"] = sorted("consistency:" + k for k, v in rep["consistency"].items() if v)
    rep["integrity_report_sha256"] = sha({k: v for k, v in rep.items()})
    return rep


def enrollment_key(module, pres, student):
    return "%s.%s.%d" % (module, pres, student)


def build_events(tables, pol, vle_rule="SUM_ALL_ROWS"):
    """Events (ML-031-B input shape) and contexts. The day-28 window only: VLE/submission events after the cutoff are not extracted
    (counted). VLE rows are aggregated per enrollment-day. final_result and scores are never read. vle_opportunity events are NOT created
    because the documentation records no opportunity days (planned week_from/week_to only)."""
    _check_policy(pol)
    if vle_rule not in VLE_REPEAT_RULES:
        raise Refused("vle_repeat_rule_unknown")
    lag = pol["availability_lag_days"]
    events, stats = [], Counter()

    def at(t):
        return None if (t is None or lag is None) else t + lag
    length = {(r["code_module"], r["code_presentation"]): r["length"] for r in tables["courses"]}
    assess = {r["id_assessment"]: (r["code_module"], r["code_presentation"]) for r in tables["assessments"]}
    contexts = {}
    unreg_keys = {_key(r, KEYS["studentRegistration"]) for r in tables["studentRegistration"] if r["date_unregistration"] is not None}
    wd_keys = {_key(r, KEYS["studentInfo"]) for r in tables["studentInfo"] if r["final_result"] == WITHDRAWN}
    contradictory = unreg_keys ^ wd_keys  # R-10: withdrawn without a date / dated without 'Withdrawn'. final_result is NEVER a target or feature; here it can only DEGRADE a label to unknown
    stats["withdrawal_status_contradiction_marked_unknown"] = 0
    for r in tables["studentRegistration"]:
        k = enrollment_key(r["code_module"], r["code_presentation"], r["id_student"])
        L = length.get((r["code_module"], r["code_presentation"]))
        bad = _key(r, KEYS["studentRegistration"]) in contradictory
        stats["withdrawal_status_contradiction_marked_unknown"] += 1 if bad else 0
        contexts[k] = {"clock_verified": pol["clock_assumed"], "horizon_day": L, "followup_coverage_verified": pol["followup_coverage_assumed"] and not bad,
                       "activity_coverage_verified": pol["activity_coverage_assumed"], "submission_coverage_verified": pol["submission_coverage_assumed"],
                       "label_available_day": (L + pol["label_available_lag_days"]) if (L is not None and pol["label_available_lag_days"] is not None) else None,
                       "presentation_key": r["code_presentation"], "learner_key": str(r["id_student"])}
        events.append({"enrollment_key": k, "event_type": "registration", "event_time": r["date_registration"], "available_time": at(r["date_registration"]),
                       "source_grain_key": "reg", "value": None})
        if r["date_unregistration"] is not None:
            events.append({"enrollment_key": k, "event_type": "withdrawal", "event_time": r["date_unregistration"],
                           "available_time": at(r["date_unregistration"]), "source_grain_key": "wd", "value": None})
    perday = {}
    if isinstance(tables["studentVle"], VleScan):
        perday = dict(tables["studentVle"]["perday"])
        if vle_rule == "DROP_IDENTICAL_ROWS":
            for key, extra in tables["studentVle"]["identical_excess"].items():
                if perday.get(key) is not None:
                    perday[key] -= extra
        if tables["studentVle"]["after_cutoff"]:
            stats["vle_rows_after_cutoff_not_extracted"] += tables["studentVle"]["after_cutoff"]
    seen_rows = set()
    for r in ([] if isinstance(tables["studentVle"], VleScan) else tables["studentVle"]):
        if vle_rule == "DROP_IDENTICAL_ROWS":
            sig = canon(r)
            if sig in seen_rows:
                continue
            seen_rows.add(sig)
        k = enrollment_key(r["code_module"], r["code_presentation"], r["id_student"])
        if r["date"] is not None and r["date"] > CUTOFF:
            stats["vle_rows_after_cutoff_not_extracted"] += 1
            continue
        key = (k, r["date"])
        if r["date"] is None or r["sum_click"] is None:
            perday[key] = None  # unknown stays unknown
        elif key in perday and perday[key] is None:
            pass
        else:
            perday[key] = perday.get(key, 0) + r["sum_click"]
    for (k, day), v in sorted(perday.items(), key=lambda x: (x[0][0], -10 ** 9 if x[0][1] is None else x[0][1])):
        events.append({"enrollment_key": k, "event_type": "vle_activity", "event_time": day, "available_time": at(day),
                       "source_grain_key": "vle-day-%s" % ("unknown" if day is None else day), "value": v})
    unknown_banked = set()
    for r in tables["studentAssessment"]:
        mp = assess.get(r["id_assessment"])
        if mp is None:
            continue
        k = enrollment_key(mp[0], mp[1], r["id_student"])
        d = r["date_submitted"]
        if d is not None and d > CUTOFF:  # R12-07: a FUTURE record never influences day-28 features, including their coverage flags (its banked status is irrelevant)
            stats["submission_rows_after_cutoff_not_extracted"] += 1
            continue
        if r["is_banked"] is None:  # R-10: unknown banked status is neither a submission nor a non-submission; coverage becomes unverified
            stats["submissions_unknown_banked_status_not_counted"] += 1
            unknown_banked.add(k)
            continue
        if r["is_banked"] == 1:
            stats["banked_submissions_not_counted"] += 1
            continue
        events.append({"enrollment_key": k, "event_type": "assessment_submission", "event_time": d, "available_time": at(d),
                       "source_grain_key": "sub-%d" % r["id_assessment"], "value": 1})
    for k in unknown_banked:
        if k in contexts:
            contexts[k]["submission_coverage_verified"] = False
    events = [e for e in events if e["enrollment_key"] in contexts]
    return events, contexts, dict(stats)


APPROVED_LAGS = (0, 7, 14)  # A0 availability-lag sensitivity set (days): approved set only; no other lag is explored (no fishing)
DEV_YEAR = "2013"


def availability_sensitivity(tables, base_policy, lags=APPROVED_LAGS, dev_year=DEV_YEAR, season_code=None):
    """v1.12 R-09: DESCRIPTIVE sensitivity of day-28 visibility to the A0 availability lag, computed on the DEVELOPMENT season only (the holdout
    presentation rows are removed BEFORE anything is built). Reports counts only; model-level sensitivity runs only through the gated development stage.
    `base_policy` = keyword dict for policy(); its own lag is replaced by each approved lag."""
    if dev_year != DEV_YEAR or tuple(lags) != APPROVED_LAGS:
        raise Refused("sensitivity_set_not_the_approved_one")
    if season_code not in (None, "B", "J"):
        raise Refused("season_code_invalid")
    prefix = dev_year + (season_code or "")  # v1.17: with a season the statistics describe THAT development presentation only (v1.16 pooled 2013B and 2013J)
    dev = {k: v for k, v in tables.items()}
    for t, rows in tables.items():
        if isinstance(rows, VleScan):  # v1.15: the streamed form (needed for the real 10.6M-row table) keeps only the day-28 window; drop other years the same way
            dev[t] = VleScan(rows, perday={k: v for k, v in rows["perday"].items() if k[0].split(".")[1].startswith(prefix)})
        elif t in ("studentInfo", "courses", "studentRegistration", "assessments", "studentVle", "vle"):
            dev[t] = [r for r in rows if str(r["code_presentation"]).startswith(prefix)]
    ok = {r["id_assessment"] for r in dev["assessments"]}
    dev["studentAssessment"] = [r for r in tables["studentAssessment"] if r["id_assessment"] in ok]
    out = {}
    for lag in lags:
        evs, _ctx, _st = build_events(dev, policy(**dict(base_policy, availability_lag_days=lag)))
        act = [e for e in evs if e["event_type"] not in ("registration", "withdrawal")]
        vis = [e for e in act if e["event_time"] is not None and e["event_time"] <= CUTOFF and e["available_time"] is not None and e["available_time"] <= CUTOFF]
        regs = sum(1 for e in evs if e["event_type"] == "registration" and e["available_time"] is not None and e["available_time"] <= CUTOFF)
        out["lag_%d" % lag] = {"activity_events": len(act), "visible_by_cutoff": len(vis), "visible_share": (len(vis) / len(act)) if act else None,
                               "enrollments_with_registration_visible": regs}  # v1.17: eligibility under the delay is reported separately from visibility
    return {"scope": "development_season_only", "presentations": prefix, "holdout_rows_read": 0, "lags": out, "policy_basis_sha256": sha(sorted(base_policy.items()))}

