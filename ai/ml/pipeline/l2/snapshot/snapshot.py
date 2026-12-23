"""ML-032-B (v2): as-of FeatureSnapshot bound to the verified content of its sources (synthetic L2 only, stdlib).

Separate artifacts: identifiers | model features | feature-unknown reasons | diagnostics (split keys) | label table (with label reasons).
The model matrix contains feature values and nothing else. The cohort/X is frozen at cutoff knowledge (as_of = day 28). Digests are
always recomputed from content; a stored digest string is never trusted. Stored snapshots are immutable."""
import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path

_T01 = Path(__file__).resolve().parents[1] / "t01"
sys.path.insert(0, str(_T01))
import t01_target as t  # noqa: E402

VERSION = "ml-032-b/4"
HEX64 = re.compile(r"[0-9a-f]{64}")
SHA_KEYS = ("schema_sha256", "outcomespec_sha256", "feature_dictionary_sha256", "input_sha256", "context_sha256", "calendar_sha256", "rights_sha256", "taint_sha256")
TEXT_KEYS = ("rights_version", "dictionary_version", "dataset_version", "environment_label")
INPUT_KEYS = SHA_KEYS + TEXT_KEYS + ("seed", "binding_sha256")
PINNED_DICTIONARY_VERSION = "1.1"
X_STATES = ("ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE", "UNKNOWN_LABEL")  # eligible at cutoff knowledge; label state decided elsewhere


class Refused(ValueError):
    pass


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def _events_sha(events):
    return sha(sorted(canon(e) for e in events))


def dictionary_version(data):
    """Parse the actual dictionary bytes; exactly one version value is allowed and it must be the pinned one."""
    lines = data.decode("utf-8").splitlines()
    head = lines[0].split("\t")
    col = head.index("dictionary_version")
    versions = {ln.split("\t")[col] for ln in lines[1:] if ln.strip()}
    if versions != {PINNED_DICTIONARY_VERSION}:
        raise Refused("dictionary_version_not_pinned")
    return PINNED_DICTIONARY_VERSION


def _taint_norm(taint):
    """Normalise ML-031-B taint ({enrollment_key: event types}) to a canonical list; anything malformed fails closed."""
    if taint is None:
        return []
    if not isinstance(taint, dict):
        raise Refused("taint_malformed")
    out = []
    for k in sorted(taint, key=str):
        v = taint[k]
        if not t._ident(k) or not isinstance(v, (set, frozenset, tuple, list)) or not v or any(x not in t.EVENT_TYPES for x in v):
            raise Refused("taint_malformed")
        out.append([k, sorted(set(v))])
    return out


def _taint_sha(taint):
    return sha(_taint_norm(taint))


def bind_inputs(*, schema, outcomespec, dictionary, events, contexts, calendar, rights, dataset_version, environment_label, seed, taint=None):
    """Bind a snapshot to the actual content of every source. schema/outcomespec/dictionary are the file bytes; events/contexts/calendar/
    rights are the parsed objects. Returns the inputs dict (all digests computed here)."""
    if not (isinstance(rights, dict) and rights.get("decision") in ("SYNTHETIC_ONLY", "RESEARCH_AUTHORIZED") and isinstance(rights.get("rights_version"), str)):
        raise Refused("rights_not_verified")
    if rights["decision"] == "RESEARCH_AUTHORIZED":  # v1.12 R-08: genuine research provenance, verified evidence hashes; never a synthetic label
        pv = rights.get("provenance")
        if not (isinstance(pv, dict) and set(pv) == {"rights_receipt_record_sha256", "dataset_manifest_sha256", "research_env_record_sha256"}
                and all(isinstance(v, str) and HEX64.fullmatch(v) for v in pv.values())):
            raise Refused("research_provenance_missing_or_malformed")
        if str(environment_label).upper().startswith("SYNTHETIC"):
            raise Refused("research_environment_label_synthetic")
    elif "provenance" in rights:
        raise Refused("synthetic_binding_inconsistent")
    b = {"schema_sha256": sha_bytes(schema), "outcomespec_sha256": sha_bytes(outcomespec), "feature_dictionary_sha256": sha_bytes(dictionary),
         "input_sha256": _events_sha(events), "context_sha256": sha(contexts), "calendar_sha256": sha(calendar), "rights_sha256": sha(rights), "taint_sha256": _taint_sha(taint),
         "rights_version": rights["rights_version"], "dictionary_version": dictionary_version(dictionary), "dataset_version": dataset_version,
         "environment_label": environment_label, "seed": seed}
    b["binding_sha256"] = sha(b)
    check_inputs(b)
    return b


def check_inputs(inputs):
    if not isinstance(inputs, dict) or set(inputs) != set(INPUT_KEYS):
        raise Refused("inputs_manifest_fields")
    if not all(isinstance(inputs[k], str) and HEX64.fullmatch(inputs[k]) for k in SHA_KEYS + ("binding_sha256",)):
        raise Refused("inputs_manifest_digest_form")
    if not all(isinstance(inputs[k], str) and inputs[k] and inputs[k] == inputs[k].strip() for k in TEXT_KEYS):
        raise Refused("inputs_manifest_values")
    if not isinstance(inputs["seed"], int) or isinstance(inputs["seed"], bool):
        raise Refused("seed_type")
    if inputs["dictionary_version"] != PINNED_DICTIONARY_VERSION:
        raise Refused("dictionary_version_not_pinned")
    if sha({k: v for k, v in inputs.items() if k != "binding_sha256"}) != inputs["binding_sha256"]:
        raise Refused("inputs_binding_mismatch")


def _exclusions(events, reg_day):
    out = {"pre_registration_event": 0, "after_cutoff_event": 0, "first_visible_after_cutoff": 0, "unverified_time_event": 0}
    for e in events:
        if e["event_type"] in ("registration", "withdrawal"):
            continue
        et, at = e.get("event_time"), e.get("available_time")
        if et is None or at is None:
            out["unverified_time_event"] += 1
        elif et > t.CUTOFF:
            out["after_cutoff_event"] += 1
        elif at > t.CUTOFF:
            out["first_visible_after_cutoff"] += 1
        elif et < reg_day:
            out["pre_registration_event"] += 1  # activity without provenance: recorded and excluded, never counted
    return out


def _by_key(events):
    by = {}
    for e in events:
        by.setdefault(e.get("enrollment_key") if isinstance(e, dict) else None, []).append(e)
    return by


def _tmap(taint, inputs):
    """The taint actually used must be the taint bound into the inputs (quarantined events never silently become zero)."""
    if inputs["taint_sha256"] != _taint_sha(taint):
        raise Refused("inputs_not_bound_to_taint")
    return {k: frozenset(v) for k, v in (taint or {}).items()}


def build_snapshot(events, contexts, inputs, taint=None):
    check_inputs(inputs)
    if inputs["input_sha256"] != _events_sha(events) or inputs["context_sha256"] != sha(contexts):
        raise Refused("inputs_not_bound_to_content")
    tm = _tmap(taint, inputs)
    by = _by_key(events)
    ids, feats, reasons, diags, skipped, excl = [], [], [], [], {}, {}
    for k in sorted(contexts):
        r = t.classify(k, by.get(k, []), contexts[k], as_of=t.CUTOFF, tainted=tm.get(k, frozenset()))
        if r["state"] not in X_STATES:
            skipped[k] = r["state"]
            continue
        ids.append(k)
        feats.append({f: r["features"][f] for f in t.FEATURES})
        reasons.append({f: v for f, v in sorted(r["reasons"].items()) if f in t.FEATURES})  # label-state reasons never enter the snapshot
        diags.append({"presentation_key": r["diagnostics"].get("presentation_key"), "learner_key": r["diagnostics"].get("learner_key")})
        regs = [e["event_time"] for e in by[k] if e["event_type"] == "registration" and isinstance(e["event_time"], int)]
        excl[k] = _exclusions(by[k], min(regs))
    body = {"ids": ids, "features": feats}
    snap = {"version": VERSION, "as_of_day": t.CUTOFF, "inputs": dict(inputs), "identifiers": ids, "features": feats, "unknown_reasons": reasons,
            "diagnostics": diags, "x_sha256": sha(body), "reasons_sha256": sha(reasons), "diagnostics_sha256": sha(diags),
            "not_in_cohort": dict(sorted(skipped.items())), "exclusion_log": excl}
    snap["snapshot_sha256"] = _snapshot_hash(snap)
    return snap


def _snapshot_hash(s):
    return sha({"inputs": s["inputs"], "x": s["x_sha256"], "reasons": s["reasons_sha256"], "diagnostics": s["diagnostics_sha256"], "as_of": s["as_of_day"],
                "version": s["version"], "not_in_cohort": s["not_in_cohort"], "exclusion_log": s["exclusion_log"]})


def model_matrix(snapshot):
    """The only thing a model may see: allow-listed feature values, in dictionary order. No identifiers, diagnostics or reasons."""
    return [[row[f] for f in t.FEATURES] for row in snapshot["features"]]


def _label_day(ctx):
    h, a = ctx.get("horizon_day"), ctx.get("label_available_day")
    return max(h, a) if isinstance(h, int) and isinstance(a, int) else None


EVIDENCE_KEYS = ("snapshot_sha256", "snapshot_binding_sha256", "input_sha256", "context_sha256", "taint_sha256", "source_version", "sequence",
                 "parent_evidence_sha256", "ingest_record_sha256", "evidence_sha256")
AUTH_KEYS = ("snapshot_sha256", "base_labels_sha256", "new_evidence_sha256", "authorized_by", "decision")


def label_evidence(snapshot, events, contexts, taint=None, source_version="", parent=None, ingest_record_sha256=None):
    """Bind label construction to explicit, versioned source evidence linked to ONE snapshot. Sequence 0 is the evidence the snapshot
    was built from (its hashes must equal the snapshot's bound inputs). A later release is sequence n+1 and must name its parent."""
    if self_check(snapshot):
        raise Refused("snapshot_hash_mismatch")
    inp = snapshot["inputs"]
    ev = {"snapshot_sha256": snapshot["snapshot_sha256"], "snapshot_binding_sha256": inp["binding_sha256"], "input_sha256": _events_sha(events),
          "context_sha256": sha(contexts), "taint_sha256": _taint_sha(taint), "source_version": source_version if parent else inp["dataset_version"],
          "sequence": 0 if parent is None else parent["sequence"] + 1, "parent_evidence_sha256": None if parent is None else parent["evidence_sha256"],
          "ingest_record_sha256": ingest_record_sha256}
    if parent is None:
        if (ev["input_sha256"], ev["context_sha256"], ev["taint_sha256"]) != (inp["input_sha256"], inp["context_sha256"], inp["taint_sha256"]):
            raise Refused("unbound_source_change")  # sequence 0 can only be the sources the snapshot was built from
    else:
        check_evidence_form(parent, snapshot)
        if not isinstance(source_version, str) or not source_version or source_version == parent["source_version"]:
            raise Refused("source_version_not_new")
    ev["evidence_sha256"] = sha(ev)
    return ev


def check_evidence_form(ev, snapshot):
    if not isinstance(ev, dict) or set(ev) != set(EVIDENCE_KEYS):
        raise Refused("evidence_malformed")
    if sha({k: v for k, v in ev.items() if k != "evidence_sha256"}) != ev["evidence_sha256"]:
        raise Refused("evidence_altered")
    if ev["snapshot_sha256"] != snapshot["snapshot_sha256"] or ev["snapshot_binding_sha256"] != snapshot["inputs"]["binding_sha256"]:
        raise Refused("evidence_not_linked_to_snapshot")
    if not isinstance(ev["sequence"], int) or isinstance(ev["sequence"], bool) or ev["sequence"] < 0 or (ev["sequence"] == 0) != (ev["parent_evidence_sha256"] is None):
        raise Refused("evidence_sequence")


def check_evidence_content(ev, snapshot, events, contexts, taint):
    """Recompute every bound hash from the supplied content: a changed event, context or taint is an unbound source change."""
    check_evidence_form(ev, snapshot)
    if (_events_sha(events), sha(contexts), _taint_sha(taint)) != (ev["input_sha256"], ev["context_sha256"], ev["taint_sha256"]):
        raise Refused("unbound_source_change")


def _label_day(ctx):
    h, a = ctx.get("horizon_day"), ctx.get("label_available_day")
    return max(h, a) if isinstance(h, int) and isinstance(a, int) else None


def _check_labels(labels, snapshot):
    if not isinstance(labels, dict) or labels.get("snapshot_sha256") != snapshot["snapshot_sha256"] or sha(labels.get("rows")) != labels.get("labels_sha256"):
        raise Refused("base_labels_not_bound_to_snapshot")


def _check_authorization(auth, snapshot, base, ev):
    if not isinstance(auth, dict) or set(auth) != set(AUTH_KEYS):
        raise Refused("unauthorized_relabel")
    ok = (auth["snapshot_sha256"] == snapshot["snapshot_sha256"] and auth["base_labels_sha256"] == base["labels_sha256"]
          and auth["new_evidence_sha256"] == ev["evidence_sha256"] and auth["decision"] == "RELABEL_APPROVED"
          and isinstance(auth["authorized_by"], str) and auth["authorized_by"].strip() not in ("", "TBD", "TO_BE_SET_BY_OWNER"))
    if not ok:
        raise Refused("unauthorized_relabel")


def _compute_rows(snapshot, events, contexts, tm, label_as_of, fixed_as_of=None):
    by = _by_key(events)
    out = []
    for k in snapshot["identifiers"]:
        asof = fixed_as_of if fixed_as_of is not None else (label_as_of if label_as_of is not None else _label_day(contexts[k]))
        r = t.classify(k, by.get(k, []), contexts[k], as_of=asof, tainted=tm.get(k, frozenset()))
        status = r["state"]
        reason = r["reasons"].get("label")
        if status not in ("ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE", "UNKNOWN_LABEL"):
            status, reason = "ELIGIBILITY_RETRACTED_LATE_EVENT", None  # a later version disagrees; the frozen snapshot above is unchanged
        out.append({"enrollment_key": k, "label": r["label"], "status": status, "label_reason": reason,
                    "label_available_day": contexts[k].get("label_available_day")})
    return out


def build_labels(events, contexts, snapshot, label_as_of=None, taint=None, later_as_of=None, evidence=None, base_labels=None,
                 relabel_authorization=None, apply_relabel=False):
    """Separate label table for cohort members, built only from source evidence explicitly linked to this snapshot.
    - Without `evidence` the supplied sources must be exactly the ones the snapshot was built from (sequence 0), else Refused.
    - With later evidence (sequence > 0) the frozen `base_labels` are kept; differences are reported in `late_corrections` and are applied
      only with `apply_relabel=True` AND a valid `relabel_authorization` bound to the snapshot, the base labels and the new evidence.
    Each label is decided at its own proven availability day (max(horizon, label_available_day)); maturity applies to positives too."""
    if self_check(snapshot):
        raise Refused("snapshot_hash_mismatch")
    ev = evidence if evidence is not None else label_evidence(snapshot, events, contexts, taint)
    check_evidence_content(ev, snapshot, events, contexts, taint)
    tm = {k: frozenset(v) for k, v in (taint or {}).items()}
    base_rows = _compute_rows(snapshot, events, contexts, tm, label_as_of)
    late = []
    if ev["sequence"] == 0:
        rows = base_rows
        if later_as_of is not None:
            if not isinstance(later_as_of, int) or isinstance(later_as_of, bool) or any(
                    _label_day(contexts[k]) is not None and later_as_of < _label_day(contexts[k]) for k in snapshot["identifiers"]):
                raise Refused("later_as_of_invalid")
            later = _compute_rows(snapshot, events, contexts, tm, None, fixed_as_of=later_as_of)
            late = _diff(rows, later)
        if apply_relabel or relabel_authorization is not None:
            raise Refused("unauthorized_relabel")
        out = {"snapshot_sha256": snapshot["snapshot_sha256"], "rows": rows, "labels_sha256": sha(rows), "late_corrections": late,
               "late_corrections_sha256": sha(late), "evidence_sha256": ev["evidence_sha256"], "evidence_sequence": 0, "relabeled": []}
        return out
    _check_labels(base_labels, snapshot)
    if not isinstance(later_as_of, int) or isinstance(later_as_of, bool):
        raise Refused("later_as_of_required_for_new_evidence")
    new = _compute_rows(snapshot, events, contexts, tm, None, fixed_as_of=later_as_of)
    late = _diff(base_labels["rows"], new)
    relabeled = []
    rows = [dict(r) for r in base_labels["rows"]]
    if apply_relabel:
        _check_authorization(relabel_authorization, snapshot, base_labels, ev)
        changed = {c["enrollment_key"] for c in late}
        rows = [r2 if r2["enrollment_key"] in changed else r1 for r1, r2 in zip(rows, new)]
        relabeled = sorted(changed)
    elif relabel_authorization is not None:
        raise Refused("unauthorized_relabel")  # an authorization without an explicit request is not silently applied
    return {"snapshot_sha256": snapshot["snapshot_sha256"], "rows": rows, "labels_sha256": sha(rows), "late_corrections": late if not relabeled else [],
            "late_corrections_sha256": sha(late if not relabeled else []), "evidence_sha256": ev["evidence_sha256"], "evidence_sequence": ev["sequence"],
            "relabeled": relabeled, "base_labels_sha256": base_labels["labels_sha256"]}


def _diff(frozen_rows, later_rows):
    return [{"enrollment_key": a["enrollment_key"], "frozen_state": a["status"], "frozen_label": a["label"], "later_state": b["status"],
             "later_label": b["label"], "applied": False} for a, b in zip(frozen_rows, later_rows) if (a["status"], a["label"]) != (b["status"], b["label"])]


def verify_snapshot(snapshot, current_inputs, events, contexts, taint=None):
    """Recompute everything from content. Return (ok, reason). Nothing stored in the snapshot is trusted: not the digests, not the rows."""
    try:
        check_inputs(current_inputs)
        check_inputs(snapshot["inputs"])
        if current_inputs["input_sha256"] != _events_sha(events) or current_inputs["context_sha256"] != sha(contexts):
            return False, "current_inputs_not_bound_to_supplied_content"
        for k in sorted(INPUT_KEYS):
            if snapshot["inputs"].get(k) != current_inputs[k]:
                return False, "input_changed:" + k
        bad = self_check(snapshot)
        if bad:
            return False, bad
        if build_snapshot(events, contexts, current_inputs, taint) != snapshot:
            return False, "content_rebuild_mismatch"  # rows edited together with regenerated digests
    except (Refused, KeyError, TypeError, ValueError):
        return False, "snapshot_malformed"
    return True, "ok"


def self_check(s):
    """Reason the stored snapshot is not internally consistent (every digest recomputed from the tables), else None."""
    try:
        if sha({"ids": s["identifiers"], "features": s["features"]}) != s["x_sha256"]:
            return "x_hash_mismatch"
        if sha(s["unknown_reasons"]) != s["reasons_sha256"] or sha(s["diagnostics"]) != s["diagnostics_sha256"]:
            return "side_table_hash_mismatch"
        if _snapshot_hash(s) != s["snapshot_sha256"]:
            return "snapshot_hash_mismatch"
    except (KeyError, TypeError):
        return "snapshot_malformed"
    return None


def compare_reports(a, b):
    """Blocked/withheld numbers are never compared across versions. Each report: {"inputs":..., "blocked": bool, "value": ...}."""
    if a.get("inputs") != b.get("inputs"):
        return {"result": "WITHHELD", "reason": "version_or_digest_mismatch"}
    if a.get("blocked") or b.get("blocked"):
        return {"result": "WITHHELD", "reason": "blocked_value"}
    return {"result": "COMPARED", "equal": a.get("value") == b.get("value")}


class SnapshotStore:
    """Write-once store: a snapshot is saved under its own recomputed hash and can never be replaced or edited in place."""
    def __init__(self, directory):
        self.dir = Path(directory)

    def put(self, snapshot):
        if self_check(snapshot):
            raise Refused("snapshot_hash_mismatch")
        name = snapshot["snapshot_sha256"]
        data = (canon(snapshot) + "\n").encode("utf-8")
        target = self.dir / (name + ".json")
        if os.path.lexists(target):
            if target.read_bytes() == data:
                return "UNCHANGED"
            raise Refused("immutable_snapshot_conflict")
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / (".tmp-" + secrets.token_hex(8))
        tmp.write_bytes(data)
        try:
            os.link(tmp, target)  # fails if the name appeared meanwhile: never overwrites
        except FileExistsError:
            raise Refused("immutable_snapshot_conflict") from None
        finally:
            tmp.unlink()
        return "WRITTEN"

    def get(self, name):
        if not isinstance(name, str) or not HEX64.fullmatch(name):
            raise Refused("snapshot_name")
        raw = (self.dir / (name + ".json")).read_bytes()
        snap = json.loads(raw.decode("utf-8"))
        if self_check(snap) or snap.get("snapshot_sha256") != name or raw != (canon(snap) + "\n").encode("utf-8"):
            raise Refused("stored_snapshot_altered")
        return snap
