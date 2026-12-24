"""v1.21: canonical records -> point-in-time learning rows -> versioned dataset manifests. Standard library only.

Rows come ONLY from the v1.20 canonical layer: features are computed at the prediction cut-off from records whose event time AND availability time are at or before it
(canon_features.compute); the label is the latest outcome version the institution already knew at `label_known_at`, it must be MATURE, its event time must lie after the
prediction time, and a model prediction is never a label (there is no code path from a prediction to an outcome). Revoked sources/learners are filtered out of the view
before anything is computed. Historical snapshots are never modified (the canonical store refuses a changed snapshot)."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import q21_objectives as ob  # noqa: E402
import canon_features as cf  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_schema as cs  # noqa: E402
from q21_base import Refused, canon, sha  # noqa: E402

OBSERVED_STATES = ("OBSERVED", "OBSERVED_ZERO")
USED_ENTITIES = ("enrollment", "training_session", "attendance_event", "engagement_event", "assessment", "assessment_submission", "outcome_event")


LEARNER_REF, ROW_REF = "lr:", "rr:"  # ':' is not allowed in an identifier, so a reference can never be mistaken for a raw value


def learner_ref(nonce, tenant, learner_id):
    """What is kept in place of a learner identifier in documents that outlive governed deletion. Pseudonymisation, NOT anonymisation: whoever holds the platform nonce can
    test a guessed identifier against it."""
    return learner_id if learner_id.startswith((LEARNER_REF, "lr1:")) else LEARNER_REF + sha(["learner", nonce, tenant, learner_id])


def row_ref(nonce, tenant, key):
    return key if key.startswith((ROW_REF, "rr1:")) else ROW_REF + sha(["row", nonce, tenant, key])


def hide_revocations(nonce, tenant, doc):
    def refs(ids):
        return sorted(learner_ref(nonce, tenant, i) for i in ids)
    log = [dict(e, ids=refs(e["ids"])) if e.get("scope") == "learners" else e for e in doc.get("log", [])]
    return dict(doc, learners=refs(doc.get("learners", [])), log=log)


def hide_reservation(nonce, tenant, doc):
    return dict(doc, member_keys=sorted(row_ref(nonce, tenant, k) for k in doc.get("member_keys", [])))


class FilteredView:
    """A tenant view without revoked sources and revoked learners (rights withdrawal / consent withdrawal / data-quality recall). Records are indexed by learner and by course on
    first use, so a snapshot costs time proportional to ONE learner's records. The index is a snapshot of the store: build a new view after ingesting more records."""

    def __init__(self, view, revoked_sources=(), revoked_learners=(), is_revoked=None):
        """is_revoked(raw_id, held): whether the raw id is among the held references (default: plain membership)."""
        self._v, self._rs, self._rl = view, set(revoked_sources), set(revoked_learners)
        self._is_revoked, self._seen = is_revoked, {}
        self.tenant_id = view.tenant_id
        self._idx = {}
        self._vis = None

    def _revoked(self, learner_id):
        if not self._rl or learner_id is None:
            return False
        if self._is_revoked is None:
            return learner_id in self._rl
        if learner_id not in self._seen:
            self._seen[learner_id] = self._is_revoked(learner_id, self._rl)
        return self._seen[learner_id]

    def _index(self, entity):
        if entity not in self._idx:
            allr = [r for r in self._v.records(entity) if r.get("source_id") not in self._rs and not self._revoked(r.get("learner_id"))]
            by_l, by_c = {}, {}
            for r in allr:
                if "learner_id" in r:
                    by_l.setdefault(r["learner_id"], []).append(r)
                if "course_id" in r:
                    by_c.setdefault(r["course_id"], []).append(r)
            self._idx[entity] = (allr, by_l, by_c)
        return self._idx[entity]

    def records(self, entity, available_at=None, **where):
        allr, by_l, by_c = self._index(entity)
        if "learner_id" in where:
            base = by_l.get(where["learner_id"], [])
        elif "course_id" in where:
            base = by_c.get(where["course_id"], [])
        else:
            base = allr
        out = [r for r in base if (available_at is None or "availability_time" not in r or r["availability_time"] <= available_at) and all(r.get(k) == v for k, v in where.items())]
        return sorted(out, key=lambda r: [str(r.get(k)) for k in cs.NATURAL_KEY[entity]]) if len(out) > 1 else out

    def count(self, entity):
        return len(self._index(entity)[0])

    def entities_present(self):
        return sorted(e for e in cs.ENTITIES if self._index(e)[0])

    def outcome_as_of(self, learner_id, course_id, outcome_type, as_of):
        known = self.records("outcome_event", available_at=as_of, learner_id=learner_id, course_id=course_id, outcome_type=outcome_type)
        return max(known, key=lambda r: r["outcome_version"]) if known else None

    def _visibility(self):
        """Earliest time at which each kind of evidence becomes visible (event time and availability time both at or before it); OBSERVED records only."""
        if self._vis is None:
            def first(entity, key=None, cond=None):
                out = {}
                for r in self._index(entity)[0]:
                    if r.get("coverage_status", "OBSERVED") != "OBSERVED" or (cond and not cond(r)):
                        continue
                    t = max(r.get("availability_time", 0), r.get("event_time", 0))
                    k = r[key] if key else None
                    out[k] = min(out.get(k, t), t)
                return out
            self._vis = {"entity": {e: first(e).get(None) for e in cs.ENTITIES}, "modality": first("training_session", "modality"), "kind": first("assessment", "kind"),
                         "delivery": first("assessment", "delivery"), "pass": first("assessment_submission", None, lambda r: r.get("passed") is not None).get(None),
                         "max": first("assessment", None, lambda r: bool(r.get("max_score"))).get(None)}
        return self._vis

    def availability(self, profile_names, as_of=None):
        """Same answer as canon_profiles.availability, computed from the earliest-visibility index (verified equal in the tests)."""
        v = self._visibility()
        seen = lambda t: t is not None and (as_of is None or t <= as_of)  # noqa: E731
        present = {e for e in cs.ENTITIES if seen(v["entity"].get(e))}
        sessions = {k for k, t in v["modality"].items() if seen(t)}
        kinds = {k for k, t in v["kind"].items() if seen(t)}
        delivery = {k for k, t in v["delivery"].items() if seen(t)}
        has_pass, has_max = seen(v["pass"]), seen(v["max"])
        out = {}
        for p in profile_names:
            for fid in pf.PROFILES[p]:
                f = pf.FEATURES[fid]
                why = []
                if not any(all(e in present for e in g) for g in f["requires_any"]):
                    why.append("source_entity_missing")
                if "modality" in f and f["modality"] not in sessions:
                    why.append("no_%s_sessions" % f["modality"].lower())
                if "assessment_kind" in f and f["assessment_kind"] not in kinds:
                    why.append("no_%s_assessments" % f["assessment_kind"].lower())
                if "delivery" in f and f["delivery"] not in delivery:
                    why.append("no_%s_assessments" % f["delivery"].lower())
                if f.get("needs_pass_flag") and not has_pass:
                    why.append("institution_records_no_pass_flag")
                if f.get("needs_max_score") and not has_max:
                    why.append("max_score_not_recorded")
                out[fid] = {"status": "UNAVAILABLE" if why else "AVAILABLE", "reasons": why, "profile": p}
        return out


def row_key(r):
    return "%s|%s|%.9g" % (r["learner_id"], r["course_id"], r["as_of"])  # 9 significant digits: stable across the stored round trip


def build_rows(view, objective_name, domains, offset_days, label_known_at, now=None, include_unlabelled=False):
    """Returns (rows, snapshots, excluded_counts). A row: learner_id, course_id, as_of, snapshot_id, snapshot_sha, features {fid: value|None}, states {fid: state}, label (0/1|None),
    label_status, outcome_version, outcome_available_at, outcome_event_time. Only MATURE_VERIFIED rows carry a label."""
    obj = ob.prediction_objective(objective_name)
    feats_all = ob.usable_features(domains)
    rows, snaps, excl = [], [], {}

    def drop(why):
        excl[why] = excl.get(why, 0) + 1
    for e in view.records("enrollment"):
        as_of = e["enrolled_at"] + offset_days
        if now is not None and as_of > now:
            drop("prediction_time_not_reached")
            continue
        if e["availability_time"] > as_of:
            drop("enrollment_not_visible_at_cutoff")
            continue
        snap, f = cf.compute(view, e["learner_id"], e["course_id"], as_of, domains, availability=view.availability(pf.select_profiles(domains), as_of))
        out = view.outcome_as_of(e["learner_id"], e["course_id"], obj["outcome_type"], label_known_at)
        label, status = None, "ABSENT"
        if out is not None:
            if out["maturity"] != "MATURE":
                status = "PENDING"
            elif out["event_time"] <= as_of:
                drop("outcome_not_after_prediction")
                continue
            else:
                status = "MATURE_VERIFIED"
                label = 1 if out["value"] == obj["adverse_value"] else 0
        if label is None and not include_unlabelled:
            drop("outcome_" + status.lower())
            continue
        rows.append({"learner_id": e["learner_id"], "course_id": e["course_id"], "as_of": as_of, "snapshot_id": snap["snapshot_id"], "snapshot_sha": snap["content_sha256"],
                     "features": {k: (f[k]["value"] if f[k]["state"] in OBSERVED_STATES else None) for k in feats_all if k in f},
                     "states": {k: f[k]["state"] for k in feats_all if k in f}, "label": label, "label_status": status,
                     "outcome_version": out["outcome_version"] if out else None, "outcome_available_at": out["availability_time"] if out else None,
                     "outcome_event_time": out["event_time"] if out else None})
        snaps.append(snap)
    rows.sort(key=row_key)
    return rows, snaps, dict(sorted(excl.items()))


def unknown_rates(rows, features):
    n = len(rows)
    return {f: (sum(1 for r in rows if r["features"].get(f) is None) / n if n else 1.0) for f in features}


def class_counts(rows):
    pos = sum(1 for r in rows if r["label"] == 1)
    return {"labelled": len(rows), "positives": pos, "negatives": len(rows) - pos}


def fingerprint(rows):
    return sha(sorted([r["learner_id"], r["course_id"], r["as_of"], r["snapshot_sha"], r["label"], r["outcome_version"]] for r in rows))


def source_lineage(view, rows):
    """Rights contexts and source ids of the records the dataset could have read (a superset: it errs towards the stricter rights decision)."""
    rights, sources = set(), set()
    for ent in USED_ENTITIES:
        for r in view.records(ent):
            rights.add(r["rights_context"])
            sources.add(r["source_id"])
    return sorted(rights), sorted(sources)


def diff_rows(old, new):
    o = {row_key(r): r for r in old}
    n = {row_key(r): r for r in new}
    return {"added": len(set(n) - set(o)), "removed": len(set(o) - set(n)),
            "label_changed": sum(1 for k in set(o) & set(n) if o[k]["label"] != n[k]["label"]),
            "outcome_version_changed": sum(1 for k in set(o) & set(n) if o[k]["outcome_version"] != n[k]["outcome_version"])}


def partition(rows, part):
    """Temporal and learner-group separation (v1.11 rules): development = predictions made at or before dev_cutoff whose label was known by dev_cutoff;
    evaluation = predictions at/after eval_from whose label was known by eval_to; a learner who appears in development is excluded from evaluation."""
    for k in ("dev_cutoff", "eval_from", "eval_to"):
        if not isinstance(part.get(k), (int, float)) or isinstance(part.get(k), bool):
            raise Refused("partition_invalid:" + k)
    if not part["dev_cutoff"] < part["eval_from"] <= part["eval_to"]:
        raise Refused("partition_not_temporally_ordered")
    dev = [r for r in rows if r["as_of"] <= part["dev_cutoff"] and r["outcome_available_at"] <= part["dev_cutoff"]]
    dev_learners = {r["learner_id"] for r in dev}
    dev_ids = {id(r) for r in dev}
    ev, excl = [], {"learner_in_development": 0, "outside_windows": 0}
    for r in rows:
        if id(r) in dev_ids:
            continue
        if r["as_of"] >= part["eval_from"] and r["outcome_available_at"] <= part["eval_to"]:
            if r["learner_id"] in dev_learners:
                excl["learner_in_development"] += 1
            else:
                ev.append(r)
        else:
            excl["outside_windows"] += 1
    return dev, ev, excl


def manifest(tenant, objective_name, version, rows, excl, domains, offset_days, label_known_at, view, parent=None, diff=None):
    rights, sources = source_lineage(view, rows)
    feats = ob.usable_features(domains)
    return {"dataset_id": "DS-%s-v%d-%s" % (objective_name, version, fingerprint(rows)[:10]), "tenant_id": tenant, "objective": objective_name, "version": version,
            "domains": list(domains), "offset_days": offset_days, "label_known_at": label_known_at, "dictionary_version": pf.DICTIONARY_VERSION,
            "row_fingerprint": fingerprint(rows), "rows": len(rows), "classes": class_counts(rows), "excluded": excl, "unknown_rate": unknown_rates(rows, feats),
            "feature_coverage": {f: 1.0 - u for f, u in unknown_rates(rows, feats).items()},
            "as_of_range": [min((r["as_of"] for r in rows), default=None), max((r["as_of"] for r in rows), default=None)],
            "rights_contexts": rights, "source_ids": sources, "parent_dataset": parent, "diff_from_parent": diff, "learner_count": len({r["learner_id"] for r in rows}),
            "immutable": True}
