"""ML-031-B: local synthetic ingestion and validation pipeline (L2). Standard library only. No network.

Stages: release verification (digest, size, rights, no unexpected files) -> strict parse (no duplicate keys, no NaN,
no unknown fields) -> schema validation with strict types -> semantic checks (time, grain, duplicates, orphans,
domain, identity/unit, Wide/Tidy/Long) -> clean / quarantine / report written once, deterministically, idempotently.
A schema- or release-level failure aborts the whole batch before any durable write. Record-level semantic failures
are quarantined or rejected with a structured, value-free error. Synthetic data by default: a non-SYNTHETIC release (v1.8: RESEARCH_AUTHORIZED, only with a verified gate authorization for stage S4 bound to the release hash) or a
receipt other than the matching SYNTHETIC_ONLY or RESEARCH_AUTHORIZED decision is refused.
"""
import hashlib
import json
import os
import re
import secrets
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tests" / "measurement"))
import artifact_integrity as ai  # noqa: E402
import schema_validator as sv  # noqa: E402

PIPELINE_VERSION = "ml-031-b/5"
PURPOSE = "l2_pipeline_test"
ACTION = "research_use"
VALUE_EVENTS = {"vle_activity", "vle_opportunity", "assessment_submission"}
SCHEMA = json.loads((ROOT / "contracts" / "research-input.schema.json").read_text(encoding="utf-8"))

CODES = {  # structured error codes (no values ever)
    "E-RELEASE-SCHEMA", "E-RIGHTS-SCHEMA", "E-RIGHTS-MISMATCH", "E-NOT-SYNTHETIC", "E-DIGEST-MISMATCH", "E-SIZE-MISMATCH",
    "E-UNEXPECTED-FILE", "E-MISSING-FILE", "E-PATH-REFUSED", "E-JSON-INVALID", "E-DUPLICATE-KEY", "E-NONSTANDARD-NUMBER",
    "E-DATA-SCHEMA", "E-FAMILY-MISMATCH", "E-OUTPUT-CONFLICT", "E-TIME-ORDER", "E-GRAIN-CONFLICT",
    "E-GRAIN-DUP-NEW-TRANSPORT", "E-ORPHAN", "E-BEFORE-REGISTRATION", "E-OUT-OF-RANGE", "E-IDENTITY-UNIT-MISMATCH",
    "E-UNKNOWN-OUTCOME", "E-WIDE-TIDY-CONFLICT", "E-LONG-QUARANTINED", "E-DOMAIN-INVALID",
    "E-REGISTRATION-CONFLICT", "E-REGISTRATION-INVALID", "E-RIGHTS-PURPOSE", "E-RIGHTS-ACTION", "E-IO-ERROR", "E-INTERNAL",
    "E-ROOT-REFUSED", "E-OUTPUT-PATH-REFUSED"}
BATCH_ABORT = {"E-RELEASE-SCHEMA", "E-RIGHTS-SCHEMA", "E-RIGHTS-MISMATCH", "E-NOT-SYNTHETIC", "E-DIGEST-MISMATCH", "E-SIZE-MISMATCH",
               "E-UNEXPECTED-FILE", "E-MISSING-FILE", "E-PATH-REFUSED", "E-JSON-INVALID", "E-DUPLICATE-KEY",
               "E-NONSTANDARD-NUMBER", "E-DATA-SCHEMA", "E-FAMILY-MISMATCH", "E-DOMAIN-INVALID", "E-RIGHTS-PURPOSE", "E-RIGHTS-ACTION",
               "E-IO-ERROR", "E-INTERNAL", "E-ROOT-REFUSED", "E-OUTPUT-PATH-REFUSED", "E-OUTPUT-CONFLICT"}


class BatchAbort(Exception):
    def __init__(self, code, stage, file=None, index=None, field=None):
        super().__init__(code)
        self.error = {"code": code, "stage": stage, "file": file, "index": index, "field": field}


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def _no_dupes(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("E-DUPLICATE-KEY")
    return dict(pairs)


def _bad_const(_):
    raise ValueError("E-NONSTANDARD-NUMBER")


def strict_json(data, stage, file=None):
    """Parse bytes as strict JSON. Aborts with a structured, value-free error."""
    try:
        text = data.decode("utf-8")
        if text.startswith("﻿"):
            raise ValueError("E-JSON-INVALID")
        return json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_bad_const)
    except ValueError as err:
        code = str(err) if str(err) in ("E-DUPLICATE-KEY", "E-NONSTANDARD-NUMBER") else "E-JSON-INVALID"
        raise BatchAbort(code, stage, file) from None
    except RecursionError:
        raise BatchAbort("E-JSON-INVALID", stage, file) from None


def _schema_errors(doc, defn):
    return sv.validate(doc, {"$ref": "#/definitions/" + defn}, SCHEMA)


def _first_field(errs):
    path, code = errs[0]
    return path


def _research_authorized(research, rel):
    """A non-synthetic release is processed ONLY with a verified gate authorization for stage S4 whose request names this release's exact hash.
    The gate is re-run here (evidence re-verified at the boundary); nothing is trusted from the caller."""
    if not isinstance(research, dict) or set(research) != {"evidence", "ctx", "request"} or not isinstance(research["request"], dict):
        return False
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
    import gate  # noqa: PLC0415
    try:
        auth = gate.authorize_execution("S4_TARGET_FEATURE_PREPARATION", research["evidence"], research["ctx"], research["request"])
    except gate.NotAuthorized:
        return False
    # R12-04: a synthetic-test authorization is never real-data approval, even if the manifest hash happens to match
    if research["request"].get("mode") != "RESEARCH" or auth.get("research_result") is not True:
        return False
    return research["request"].get("dataset_manifest_sha256") == rel["sha256"]


def read_release(release_dir, purpose=PURPOSE, action=ACTION, research=None):
    """Verify release manifest, rights receipt, file digests and absence of unexpected files. Reads no data file content
    as data until every digest has matched."""
    root = str(release_dir)
    if not os.path.isdir(root):
        raise BatchAbort("E-MISSING-FILE", "release")
    try:
        rel = strict_json(Path(root, "release.json").read_bytes(), "release", "release.json")
        rights = strict_json(Path(root, "rights.json").read_bytes(), "rights", "rights.json")
    except FileNotFoundError:
        raise BatchAbort("E-MISSING-FILE", "release") from None
    errs = _schema_errors(rel, "SourceRelease")
    if errs:
        code = "E-NOT-SYNTHETIC" if any(p.endswith(".data_kind") for p, _ in errs) and len(errs) == 1 else "E-RELEASE-SCHEMA"
        raise BatchAbort(code, "release", "release.json", field=_first_field(errs))
    errs = _schema_errors(rights, "RightsReceipt")
    if errs:
        raise BatchAbort("E-RIGHTS-SCHEMA", "rights", "rights.json", field=_first_field(errs))
    want_decision = "SYNTHETIC_ONLY"
    if rel["data_kind"] != "RESEARCH_AUTHORIZED" and isinstance(research, dict) and isinstance(research.get("request"), dict) and research["request"].get("mode") == "RESEARCH":
        raise BatchAbort("E-RIGHTS-MISMATCH", "release", "release.json", field="$.data_kind")  # R12-04: research-mode request on a non-research release
    if rel["data_kind"] == "RESEARCH_AUTHORIZED":
        if not _research_authorized(research, rel):
            raise BatchAbort("E-NOT-SYNTHETIC", "release", "release.json", field="$.data_kind")
        want_decision = "RESEARCH_AUTHORIZED"
    if (rights["decision"] != want_decision or rights["source_id"] != rel["source_id"] or rights["version"] != rel["version"]
            or rights["rights_version"] != rel["rights_version"]):
        raise BatchAbort("E-RIGHTS-MISMATCH", "rights", "rights.json")
    if rights["purpose"] != purpose:  # purpose- and action-specific: a receipt for another purpose/action grants nothing here
        raise BatchAbort("E-RIGHTS-PURPOSE", "rights", "rights.json", field="$.purpose")
    if rights["action"] != action:
        raise BatchAbort("E-RIGHTS-ACTION", "rights", "rights.json", field="$.action")
    listed = set()
    for n, f in enumerate(rel["files"]):
        p = f["path"]
        if ai.path_problem(p) or p in ("release.json", "rights.json") or p in listed:
            raise BatchAbort("E-PATH-REFUSED", "release", "listed-%06d" % n)  # opaque reference, never the name
        if ai.containment_problem(root, p) not in (None, "missing_file"):
            raise BatchAbort("E-PATH-REFUSED", "release", "listed-%06d" % n)
        listed.add(p)
    for d, dirs, fs in os.walk(root, followlinks=False):
        for n in dirs:
            if ai.link_like(os.path.join(d, n)):
                raise BatchAbort("E-PATH-REFUSED", "release", n)
        for n in fs:
            r = os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/")
            if r not in listed and r not in ("release.json", "rights.json"):
                raise BatchAbort("E-UNEXPECTED-FILE", "release", "unlisted")
    blobs = {}
    for n, f in enumerate(sorted(rel["files"], key=lambda x: x["path"])):
        ref = "file-%06d" % n  # opaque, order-preserving reference; file names (possible identifiers) never reach outputs
        full = os.path.join(root, *f["path"].split("/"))
        if not os.path.isfile(full) or ai.link_like(full):
            raise BatchAbort("E-MISSING-FILE", "release", ref)
        data = Path(full).read_bytes()
        if len(data) != f["size"]:
            raise BatchAbort("E-SIZE-MISMATCH", "release", ref)
        if sha(data) != f["sha256"]:
            raise BatchAbort("E-DIGEST-MISMATCH", "release", ref)
        blobs[ref] = data
    return rel, rights, blobs


def _dec(s):
    return Fraction(s)


def load_records(rel, blobs):
    out = []
    for path in sorted(blobs):
        doc = strict_json(blobs[path], "parse", path)
        branch = {"enrollment": "DatasetEnrollment", "measurement": "DatasetMeasurement"}
        fam = doc.get("family") if isinstance(doc, dict) else None
        if not isinstance(fam, str) or fam not in branch:
            raise BatchAbort("E-DATA-SCHEMA", "schema", path, field="$.family" if isinstance(doc, dict) else "$")
        errs = _schema_errors(doc, branch[fam])  # nested: every record is validated by the Dataset definition itself
        if errs:
            m = re.match(r"\$\.records\[(\d+)\]", errs[0][0])
            raise BatchAbort("E-DATA-SCHEMA", "schema", path, index=int(m.group(1)) if m else None, field=_first_field(errs))
        for i, rec in enumerate(doc["records"]):
            out.append((fam, path, i, rec))
    if len({f for f, *_ in out}) > 1:
        raise BatchAbort("E-FAMILY-MISMATCH", "schema")
    for name, dom in (rel.get("instrument_domains") or {}).items():
        if _dec(dom["min"]) >= _dec(dom["max"]):
            raise BatchAbort("E-DOMAIN-INVALID", "release", field=name)
    return out


def _q(entries, code, disposition, family, path, i, field=None):
    entries.append({"code": code, "disposition": disposition, "family": family, "file": path, "index": i, "field": field})


def process_enrollment(items):
    """Returns (clean, quarantine, counts). counts["_taint"] lists [enrollment_key, event_type] pairs for which at least one record was
    quarantined: such a pair must never be read downstream as 'no event happened' (zero), only as unknown."""
    clean, quar, counts = [], [], {"identical_duplicates": 0, "missing_value": 0, "zero_value": 0, "time_unverified": 0}
    taint = set()
    groups = {}
    for fam, path, i, r in items:
        groups.setdefault((r["enrollment_key"], r["event_type"], r["source_grain_key"], r["available_time"] if r["available_time"] is not None else -10**18), []).append((path, i, r))

    def tq(code, p, i, r, field=None):
        taint.add((r["enrollment_key"], r["event_type"]))
        _q(quar, code, "QUARANTINED", "enrollment", p, i, field)
    survivors = []
    for key in sorted(groups):
        g = sorted(groups[key], key=lambda x: (x[0], x[1]))
        payloads = {canonical({k: v for k, v in r.items() if k != "transport_id"}) for _, _, r in g}
        transports = {r.get("transport_id") for _, _, r in g}
        if len(payloads) > 1:
            for p, i, r in g:
                tq("E-GRAIN-CONFLICT", p, i, r)
            continue
        if len(g) > 1 and len(transports) > 1:
            for p, i, r in g:
                tq("E-GRAIN-DUP-NEW-TRANSPORT", p, i, r, "transport_id")
            continue
        counts["identical_duplicates"] += len(g) - 1
        survivors.append(g[0])
    # 1) chronology per record; a registration that fails here is invalid and never anchors anything
    timed = []
    for p, i, r in survivors:
        et, at = r["event_time"], r["available_time"]
        if et is not None and at is not None and at < et:
            tq("E-TIME-ORDER", p, i, r, "available_time")
            continue
        timed.append((p, i, r))
    # 2) exactly one valid registration per enrollment; conflicting registrations are all quarantined
    all_reg = {r["enrollment_key"] for p, i, r in survivors if r["event_type"] == "registration"}
    regs = {}
    for p, i, r in timed:
        if r["event_type"] == "registration":
            regs.setdefault(r["enrollment_key"], []).append((p, i, r))
    reg, conflict = {}, set()
    for k in sorted(regs):
        # versions of ONE source grain (different verified available_time) are late corrections, not a conflict: all are kept so that
        # historical as-of cohorts can be reproduced downstream. More than one grain is a real conflict.
        if len({r["source_grain_key"] for _, _, r in regs[k]}) > 1:
            conflict.add(k)
            for p, i, r in regs[k]:
                tq("E-REGISTRATION-CONFLICT", p, i, r, "event_time")
        else:
            verified = [x for x in regs[k] if x[2]["available_time"] is not None]
            reg[k] = min(verified or regs[k], key=lambda x: (x[2]["available_time"] if x[2]["available_time"] is not None else 10 ** 18))[2]  # earliest-available version anchors the chronology checks
    for p, i, r in timed:
        k, et = r["enrollment_key"], r["event_time"]
        if r["event_type"] == "registration":
            if k in conflict:
                continue
        else:
            if k not in all_reg:
                tq("E-ORPHAN", p, i, r, "enrollment_key")
                continue
            if k not in reg:  # its registration was quarantined (conflict or chronology): nothing may hang off it
                tq("E-REGISTRATION-INVALID", p, i, r, "enrollment_key")
                continue
            rt = reg[k]["event_time"]
            if et is not None and rt is not None and et < rt:
                tq("E-BEFORE-REGISTRATION", p, i, r, "event_time")
                continue
        v = r.get("value")
        if r["event_type"] in VALUE_EVENTS:  # registration/withdrawal carry no value: not "missing"
            if v is None:
                counts["missing_value"] += 1
            elif v == 0:
                counts["zero_value"] += 1
        unverified = et is None or r["available_time"] is None
        counts["time_unverified"] += 1 if unverified else 0
        row = dict(r)
        row["time_verified"] = not unverified
        row.pop("transport_id", None)
        clean.append(row)
    clean.sort(key=lambda r: (r["enrollment_key"], r["event_type"], r["source_grain_key"]))
    counts["_taint"] = [list(x) for x in sorted(taint)]
    return clean, quar, counts


def process_measurement(items, domains):
    clean, quar, counts = [], [], {"identical_duplicates": 0, "missing_value": 0, "zero_value": 0, "time_unverified": 0}
    ok = []
    for fam, path, i, r in sorted(items, key=lambda x: (x[1], x[2])):
        if r["representation"] == "long":
            _q(quar, "E-LONG-QUARANTINED", "QUARANTINED", "measurement", path, i, "representation")
            continue
        dom = domains.get(r["outcome"])
        if dom is None:
            _q(quar, "E-UNKNOWN-OUTCOME", "QUARANTINED", "measurement", path, i, "outcome")
            continue
        if r["instrument"] != dom["instrument"] or r["unit"] != dom["unit"]:
            _q(quar, "E-IDENTITY-UNIT-MISMATCH", "QUARANTINED", "measurement", path, i, "unit" if r["instrument"] == dom["instrument"] else "instrument")
            continue
        if r["value"] is not None and not (_dec(dom["min"]) <= _dec(r["value"]) <= _dec(dom["max"])):
            _q(quar, "E-OUT-OF-RANGE", "REJECTED", "measurement", path, i, "value")
            continue
        ok.append((path, i, r))
    groups = {}
    for p, i, r in ok:
        groups.setdefault((r["participant_key"], r["outcome"], r["occasion"]), []).append((p, i, r))
    for key in sorted(groups):
        g = groups[key]
        by_rep = {}
        for p, i, r in g:
            by_rep.setdefault(r["representation"], []).append((p, i, r))
        bad = None
        for rep, lst in by_rep.items():
            vals = {None if r["value"] is None else _dec(r["value"]) for _, _, r in lst}
            if len(vals) > 1:
                bad = "E-GRAIN-CONFLICT"
            elif len(lst) > 1:
                if len({r.get("transport_id") for _, _, r in lst}) > 1:
                    bad = bad or "E-GRAIN-DUP-NEW-TRANSPORT"
        allvals = {None if r["value"] is None else _dec(r["value"]) for _, _, r in g}
        if bad is None and len(allvals) > 1:
            bad = "E-WIDE-TIDY-CONFLICT"
        if bad:
            for p, i, _ in g:
                _q(quar, bad, "QUARANTINED", "measurement", p, i)
            continue
        counts["identical_duplicates"] += len(g) - len(by_rep)
        p, i, r = sorted(g, key=lambda x: (x[0], x[1]))[0]
        row = {"participant_key": r["participant_key"], "outcome": r["outcome"], "occasion": r["occasion"], "value": r["value"],
               "unit": r["unit"], "instrument": r["instrument"], "representations": sorted(by_rep)}
        if r["value"] is None:
            counts["missing_value"] += 1
        elif _dec(r["value"]) == 0:
            counts["zero_value"] += 1
        clean.append(row)
    clean.sort(key=lambda r: (r["participant_key"], r["outcome"], r["occasion"]))
    return clean, quar, counts


def quality_report(read, clean, quar, counts, family):
    by_code = {}
    for q in quar:
        by_code[q["code"]] = by_code.get(q["code"], 0) + 1
    rejected = sum(1 for q in quar if q["disposition"] == "REJECTED")
    n = read
    return {"family": family, "records_read": n, "clean": len(clean), "quarantined": len(quar) - rejected, "rejected": rejected,
            "errors_by_code": dict(sorted(by_code.items())), **counts,
            "records_consolidated": n - len(quar) - len(clean),
            "usable_share_pct_exact": None if not (len(clean) + len(quar)) else _frac(100 * len(clean), len(clean) + len(quar)),
            "note": "counts and codes only; no record values, keys or identifiers"}


def _frac(a, b):
    f = Fraction(a, b)
    return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"


def _jsonl(rows):
    return "".join(canonical(r) + "\n" for r in rows).encode("utf-8")


def _abs(p):
    if isinstance(p, bytes) or not isinstance(p, (str, os.PathLike)):
        raise BatchAbort("E-ROOT-REFUSED", "paths")
    s = os.fspath(p)
    if not isinstance(s, str) or not s or "\x00" in s:
        raise BatchAbort("E-ROOT-REFUSED", "paths")
    return os.path.abspath(s)


def _inside(base, path):
    try:
        return os.path.commonpath([base, path]) == base
    except ValueError:
        return False


def _chain_ok(base, path):
    """Every existing component from `base` (inclusive) down to `path` must be a real directory/file, not a link/junction."""
    cur = base
    parts = [x for x in os.path.relpath(path, base).split(os.sep) if x not in ("", ".")]
    for part in [None] + parts:
        if part is not None:
            cur = os.path.join(cur, part)
        try:
            if ai.link_like(cur):
                return False
        except FileNotFoundError:
            return True  # the rest does not exist yet; it will be created by us
    return True


def check_paths(release_dir, out_dir, workspace=None):
    """Return absolute (release, out, workspace) or abort. Roots and every component must be link-free and inside the workspace;
    release and output trees must not contain each other."""
    rel, out = _abs(release_dir), _abs(out_dir)
    try:
        ws = _abs(workspace) if workspace is not None else os.path.commonpath([rel, out])
    except ValueError:
        raise BatchAbort("E-ROOT-REFUSED", "paths") from None
    if not (_inside(ws, rel) and _inside(ws, out)) or _inside(rel, out) or _inside(out, rel):
        raise BatchAbort("E-ROOT-REFUSED", "paths")
    if not os.path.isdir(ws) or not _chain_ok(ws, rel):
        raise BatchAbort("E-ROOT-REFUSED", "paths")
    if not _chain_ok(ws, out):
        raise BatchAbort("E-OUTPUT-PATH-REFUSED", "paths")
    return rel, out, ws


def run(release_dir, out_dir, workspace=None, purpose=PURPOSE, action=ACTION, research=None):
    """Process one release. Never raises: data, path, rights and I/O problems all return a typed, value-free ABORTED result.
    Idempotent and deterministic. Nothing outside the checked workspace is read for output or modified."""
    try:
        if not (isinstance(purpose, str) and purpose and isinstance(action, str) and action):
            raise BatchAbort("E-RIGHTS-PURPOSE", "rights")
        rel_dir, out_root, _ = check_paths(release_dir, out_dir, workspace)
        rel, rights, blobs = read_release(rel_dir, purpose, action, research)
        items = load_records(rel, blobs)
        family = items[0][0]
        if family == "enrollment":
            clean, quar, counts = process_enrollment(items)
        else:
            clean, quar, counts = process_measurement(items, rel.get("instrument_domains") or {})
        taint = counts.pop("_taint", [])
        report = quality_report(len(items), clean, quar, counts, family)
        quar_rows = [dict(q) for q in sorted(quar, key=lambda q: (q["file"], q["index"], q["code"]))]
        outs = {"clean.jsonl": _jsonl(clean), "quarantine.jsonl": _jsonl(quar_rows), "taint.jsonl": _jsonl([{"enrollment_key": k, "event_type": e} for k, e in taint]),
                "quality-report.json": (canonical(report) + "\n").encode("utf-8")}
        in_digest = sha(canonical({"release": rel, "rights": rights, "purpose": purpose, "action": action}).encode("utf-8"))
        proc = {"pipeline_version": PIPELINE_VERSION, "input_digest": in_digest, "source_version": rel["version"],
                "rights_version": rel["rights_version"], "outputs": {k: sha(v) for k, v in sorted(outs.items())}}
        outs["processing-record.json"] = (canonical(proc) + "\n").encode("utf-8")
        target = Path(out_root) / in_digest[:16]
        status = _write(target, outs)
        return {"status": status, "input_digest": in_digest, "report": report, "output_dir": target.name,
                "processing_record_sha256": sha(outs["processing-record.json"])}
    except BatchAbort as err:
        return {"status": "ABORTED", "error": err.error}
    except OSError:
        return {"status": "ABORTED", "error": {"code": "E-IO-ERROR", "stage": "io", "file": None, "index": None, "field": None}}
    except Exception:  # fail closed: any unforeseen defect aborts before a durable result, with no message or value
        return {"status": "ABORTED", "error": {"code": "E-INTERNAL", "stage": "internal", "file": None, "index": None, "field": None}}


def _write(target, outs):
    if os.path.lexists(target):
        if ai.link_like(target) or not os.path.isdir(target):
            raise BatchAbort("E-OUTPUT-PATH-REFUSED", "write")
        names = sorted(os.listdir(target))
        same = names == sorted(outs) and all(not ai.link_like(os.path.join(target, k)) and os.path.isfile(os.path.join(target, k))
                                             and Path(target, k).read_bytes() == v for k, v in outs.items())
        if same:
            return "UNCHANGED"
        raise BatchAbort("E-OUTPUT-CONFLICT", "write")
    parent = Path(target).parent
    parent.mkdir(parents=True, exist_ok=True)
    if ai.link_like(parent):
        raise BatchAbort("E-OUTPUT-PATH-REFUSED", "write")
    tmp = parent / (".tmp-" + secrets.token_hex(8))  # unique: a pre-existing path of any kind is never reused, emptied or deleted
    tmp.mkdir()
    written = []
    try:
        for k, v in outs.items():
            (tmp / k).write_bytes(v)
            written.append(k)
        os.replace(tmp, target)
    except BaseException:
        for k in written:  # remove only what this call created
            try:
                (tmp / k).unlink()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass
        raise
    return "WRITTEN"
