"""ML-032-B / ML-050-B (v2): temporal + learner-isolated partitioning, label-availability timeline, train-only transforms bound to a
re-validated partition, and a protocol lock bound to the actual content. Synthetic L2 only; abstract integer calendar days.
No data, no training, no model. Digests are always recomputed from content; stored digest strings are never trusted."""
import hashlib
import json
import re
from fractions import Fraction

VERSION = "ml-032-b-partition/3"
STATE_LABEL = {"ELIGIBLE_POSITIVE": 1, "ELIGIBLE_NEGATIVE": 0}
UNASSIGNED_STATES = ("UNKNOWN_LABEL", "UNKNOWN_ELIGIBILITY", "EXCLUDED_WITHDREW_BEFORE_CUTOFF", "ELIGIBILITY_RETRACTED_LATE_EVENT")
PLACEHOLDER = re.compile(r"(?i)^\s*$|to[_ -]?be[_ -]?set|^(tbd|todo|n/?a|none|null|placeholder|fixme|xxx+)$|^<.*>$")
PROTOCOL_FIELDS = {"mode", "hypothesis_id", "baseline_id", "metrics", "threshold_policy", "calibration_set", "selection_set", "feature_allowlist",
                   "excluded_features", "seed", "timeline", "partition_sha256", "stopping_rules"}
USAGE = {"fit": "train", "calibration": "dev", "selection": "dev", "threshold": "dev", "scoring": "test"}


class Refused(ValueError):
    pass


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _ident(x):
    return isinstance(x, str) and x != "" and x == x.strip()


def check_calendar(cal):
    """cal: {presentation_key: {"origin","horizon_day","label_available_day"}} in abstract days. Label maturity (absolute) =
    origin + label_available_day, the proven day the follow-up outcome became available, never the horizon alone."""
    if not isinstance(cal, dict) or not cal or not all(_ident(p) for p in cal):
        raise Refused("calendar_empty")
    for v in cal.values():
        if not isinstance(v, dict) or set(v) != {"origin", "horizon_day", "label_available_day"} or not all(_isint(x) for x in v.values()):
            raise Refused("calendar_entry_invalid")
        if v["horizon_day"] <= 28 or v["label_available_day"] < v["horizon_day"]:
            raise Refused("calendar_label_availability_before_horizon")
    origins = [v["origin"] for v in cal.values()]
    if len(set(origins)) != len(origins):
        raise Refused("calendar_origin_tie")  # ordering must be proven, never inferred from key strings


def maturity(cal, p):
    return cal[p]["origin"] + cal[p]["label_available_day"]


def _check_row(r, cal):
    if not isinstance(r, dict):
        raise Refused("row_malformed")
    for f in ("enrollment_key", "learner_key", "presentation_key"):
        if not _ident(r.get(f)):
            raise Refused("missing_identity")
    if r["presentation_key"] not in cal:
        raise Refused("presentation_not_in_calendar")
    st, lab = r.get("state"), r.get("label")
    if st in STATE_LABEL:
        if not _isint(lab) or lab != STATE_LABEL[st]:
            raise Refused("label_state_inconsistent")  # also rejects 1.0, True, "1", None
    elif st in UNASSIGNED_STATES:
        if lab is not None:
            raise Refused("label_state_inconsistent")
    else:
        raise Refused("unknown_state")
    la = r.get("label_available_day")
    if st in STATE_LABEL and (not _isint(la) or la > cal[r["presentation_key"]]["label_available_day"]):
        raise Refused("row_label_available_after_calendar")


def partition(rows, cal):
    """Latest presentation = test, the one before = dev, earlier = train. Only labelled rows are assigned. Learners found in a later
    partition are purged from earlier ones (logged). Raises Refused on any inconsistent input."""
    check_calendar(cal)
    if not isinstance(rows, list):
        raise Refused("rows_malformed")
    seen = set()
    for r in rows:
        _check_row(r, cal)
        if r["enrollment_key"] in seen:
            raise Refused("duplicate_enrollment")
        seen.add(r["enrollment_key"])
    order = sorted(cal, key=lambda p: cal[p]["origin"])
    if len(order) < 3:
        raise Refused("need_train_dev_test_presentations")
    roles = {p: "train" for p in order}
    roles[order[-1]], roles[order[-2]] = "test", "dev"
    assigned, unassigned, purge = {"train": [], "dev": [], "test": []}, [], []
    for r in rows:
        if r["state"] not in STATE_LABEL:
            unassigned.append({"enrollment_key": r["enrollment_key"], "reason": r["state"]})
        else:
            assigned[roles[r["presentation_key"]]].append(r)
    rank = {"train": 0, "dev": 1, "test": 2}
    first_seen = {}
    for part in ("test", "dev", "train"):  # later partitions claim learners first
        keep = []
        for r in assigned[part]:
            lk = r["learner_key"]
            if lk in first_seen and rank[first_seen[lk]] > rank[part]:
                purge.append({"enrollment_key": r["enrollment_key"], "from": part, "reason": "learner_in_later_partition"})
            else:
                first_seen.setdefault(lk, part)
                keep.append(r)
        assigned[part] = keep
    m = {"version": VERSION, "roles": {p: roles[p] for p in order},
         "enrollments": {part: sorted(r["enrollment_key"] for r in assigned[part]) for part in assigned},
         "learners": {part: sorted({r["learner_key"] for r in assigned[part]}) for part in assigned},
         "purged": sorted(purge, key=lambda x: x["enrollment_key"]), "unassigned": sorted(unassigned, key=lambda x: x["enrollment_key"]),
         "calendar_sha256": sha(cal),
         "rows_sha256": sha(sorted([r["enrollment_key"], r["learner_key"], r["presentation_key"], r["state"], r["label"],
                                    r.get("label_available_day")] for r in rows))}
    # actual label availability (proven per row) is part of the partition: absolute day = presentation origin + row label_available_day
    m["label_availability"] = {part: sorted([r["enrollment_key"], cal[r["presentation_key"]]["origin"] + r["label_available_day"]]
                                            for r in assigned[part]) for part in assigned}
    m["label_maturity_day"] = {part: (max(d for _, d in m["label_availability"][part]) if m["label_availability"][part] else None)
                               for part in assigned}
    assert_no_overlap(m)
    m["partition_sha256"] = partition_hash(m)
    return m


def partition_hash(m):
    return sha({k: m[k] for k in ("roles", "enrollments", "learners", "purged", "unassigned", "calendar_sha256", "rows_sha256",
                                  "label_availability", "label_maturity_day")})


def assert_no_overlap(m):
    seen_l, seen_e = {}, {}
    for part in ("train", "dev", "test"):
        for k in m["enrollments"][part]:
            if k in seen_e:
                raise Refused("enrollment_overlap")
            seen_e[k] = part
        for lk in m["learners"][part]:
            if lk in seen_l:
                raise Refused("learner_overlap")
            seen_l[lk] = part


class ValidatedPartition:
    """Obtainable only through validate_partition(): the manifest was re-derived from the rows and calendar and matched exactly.
    Nothing mutable is exposed: `manifest` and `calendar` are fresh copies on every access, membership is frozensets, and
    assert_intact() recomputes every protected value from the private canonical form before any fit, calibration, selection or lock."""
    __slots__ = ("_m", "_cal", "_keys", "_fp")
    _token = object()

    def __init__(self, token, manifest, cal):
        if token is not ValidatedPartition._token:
            raise Refused("use_validate_partition")
        m, c = canon(manifest), canon(cal)
        object.__setattr__(self, "_m", m)
        object.__setattr__(self, "_cal", c)
        object.__setattr__(self, "_keys", {p: frozenset(manifest["enrollments"][p]) for p in ("train", "dev", "test")})
        object.__setattr__(self, "_fp", sha([m, c]))

    def __setattr__(self, k, v):
        raise Refused("immutable")

    def __delattr__(self, k):
        raise Refused("immutable")

    @property
    def manifest(self):
        return json.loads(self._m)

    @property
    def calendar(self):
        return json.loads(self._cal)

    def keys(self, part):
        return self._keys[part]

    def assert_intact(self):
        """Recompute the fingerprint, the partition hash and the membership sets from the private canonical form; raise if anything differs."""
        try:
            m = json.loads(self._m)
            ok = (sha([self._m, self._cal]) == self._fp and partition_hash(m) == m["partition_sha256"]
                  and self._keys == {p: frozenset(m["enrollments"][p]) for p in ("train", "dev", "test")})
            if ok:
                assert_no_overlap(m)
                check_calendar(json.loads(self._cal))
        except (KeyError, TypeError, ValueError, AttributeError, Refused):
            ok = False
        if not ok:
            raise Refused("partition_tampered")
        return True

    def revalidate(self, rows):
        """Full re-derivation of the partition from the rows and calendar; the result must equal the validated manifest."""
        self.assert_intact()
        if partition(rows, self.calendar) != self.manifest:
            raise Refused("partition_content_mismatch")
        return True


def validate_partition(manifest, rows, cal):
    """Recompute the partition from content and require an exact match: editing membership, roles or the stored hash without
    regenerating from the rows is detected, and so is a regenerated hash over edited membership."""
    try:
        expected = partition(rows, cal)
        if not isinstance(manifest, dict) or partition_hash(manifest) != manifest.get("partition_sha256"):
            raise Refused("partition_hash_mismatch")
        assert_no_overlap(manifest)
    except (KeyError, TypeError) as err:
        raise Refused("partition_malformed") from err
    if manifest != expected:
        raise Refused("partition_content_mismatch")
    return ValidatedPartition(ValidatedPartition._token, expected, cal)


def check_timeline(cal, m, tl):
    """tl: {"fit_day","lock_day","eval_day"}. train labels available <= fit < dev origin; dev available <= lock < test origin;
    evaluation >= test label availability."""
    if not isinstance(tl, dict) or set(tl) != {"fit_day", "lock_day", "eval_day"} or not all(_isint(v) for v in tl.values()):
        raise Refused("timeline_fields")
    by = {role: [p for p, r in m["roles"].items() if r == role] for role in ("train", "dev", "test")}
    mat = dict(m["label_maturity_day"])  # actual proven label availability of the assigned rows, not the calendar bound
    if any(v is None for v in mat.values()):
        raise Refused("partition_has_no_labelled_rows")
    org = {role: min(cal[p]["origin"] for p in by[role]) for role in by}
    if not (mat["train"] <= tl["fit_day"] < org["dev"]):
        raise Refused("train_labels_unavailable_or_fit_after_dev_origin")
    if not (mat["dev"] <= tl["lock_day"] < org["test"]):
        raise Refused("dev_labels_unavailable_or_lock_after_test_origin")
    if tl["eval_day"] < mat["test"]:
        raise Refused("test_labels_unavailable_at_evaluation")
    return True


def check_usage(vp, purpose, keys):
    """Every fit / calibration / selection / threshold / scoring use must come from the one partition it belongs to."""
    if not isinstance(vp, ValidatedPartition) or purpose not in USAGE:
        raise Refused("usage_refused")
    vp.assert_intact()
    allowed = vp.keys(USAGE[purpose])
    keys = set(keys)
    if not keys or not keys <= allowed:
        raise Refused("usage_outside_partition:" + purpose)
    return True


class TrainOnlyScaler:
    """Exact-rational min/max scaler bound to a validated partition: only train-partition enrollments contribute; any key unknown to
    the partition fails closed; dev/test values present in the table are ignored and cannot influence the fit."""
    def __init__(self):
        self.lo = self.hi = None

    def fit(self, vp, values_by_key):
        if not isinstance(vp, ValidatedPartition) or not isinstance(values_by_key, dict):
            raise Refused("fit_requires_validated_partition")
        vp.assert_intact()
        known = set().union(*(vp.keys(p) for p in ("train", "dev", "test")))
        if not set(values_by_key) <= known:
            raise Refused("values_for_unknown_enrollment")
        vals = []
        for k in sorted(vp.keys("train")):
            v = values_by_key.get(k)
            if v is not None:
                if isinstance(v, bool) or not isinstance(v, (int, str)):
                    raise Refused("value_type")
                vals.append(Fraction(v))
        if not vals:
            raise Refused("no_train_values")
        self.lo, self.hi = min(vals), max(vals)
        return self

    def transform(self, v):
        if self.lo is None:
            raise Refused("not_fitted")
        if v is None:
            return None  # unknown stays unknown
        if self.hi == self.lo:
            return Fraction(0)
        return (Fraction(v) - self.lo) / (self.hi - self.lo)


# ---- ML-050-B: protocol validation and lock
def _is_placeholder(x):
    return isinstance(x, str) and bool(PLACEHOLDER.search(x))


def validate_protocol(p, features, never, final=True):
    if not isinstance(p, dict) or set(p) != PROTOCOL_FIELDS:
        raise Refused("protocol_fields")
    if p["mode"] not in ("prospective", "retrospective_portability"):
        raise Refused("protocol_mode")  # exactly one; never both
    if not isinstance(p["metrics"], list) or not p["metrics"] or not all(isinstance(x, str) and x for x in p["metrics"]) \
            or len(set(p["metrics"])) != len(p["metrics"]):
        raise Refused("metrics")
    if p["calibration_set"] != "dev" or p["selection_set"] != "dev":
        raise Refused("calibration_or_selection_not_on_dev")
    if p["threshold_policy"] != "fixed_on_dev_before_lock":
        raise Refused("threshold_policy")
    if sorted(p["feature_allowlist"]) != sorted(features) or sorted(p["excluded_features"]) != sorted(never):
        raise Refused("feature_lists_differ_from_dictionary")
    if not _isint(p["seed"]) or not isinstance(p["stopping_rules"], list) or not p["stopping_rules"] \
            or not all(isinstance(x, str) and x for x in p["stopping_rules"]):
        raise Refused("seed_or_stopping_rules")
    if not isinstance(p["partition_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", p["partition_sha256"]):
        raise Refused("partition_digest_form")
    if final:
        strings = [p["hypothesis_id"], p["baseline_id"], *p["metrics"], *p["stopping_rules"], p["mode"]]
        if not all(isinstance(x, str) for x in strings[:2]) or any(_is_placeholder(x) for x in strings):
            raise Refused("placeholder_in_final_protocol")
    return True


def lock_protocol(p, vp, lock_day, inputs_binding_sha256, features, never):
    """Validate the complete protocol and bind the lock to the protocol, calendar, partition content, inputs and timeline."""
    if not isinstance(vp, ValidatedPartition):
        raise Refused("lock_requires_validated_partition")
    vp.assert_intact()
    validate_protocol(p, features, never, final=True)
    if p["partition_sha256"] != vp.manifest["partition_sha256"]:
        raise Refused("protocol_partition_mismatch")
    cal = vp.calendar
    check_timeline(cal, vp.manifest, p["timeline"])
    if not _isint(lock_day) or lock_day != p["timeline"]["lock_day"]:
        raise Refused("lock_day_mismatch")
    if not isinstance(inputs_binding_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", inputs_binding_sha256):
        raise Refused("inputs_binding_form")
    lock = {"locked_at_day": lock_day, "protocol_sha256": sha(p), "calendar_sha256": sha(cal), "partition_sha256": vp.manifest["partition_sha256"],
            "membership_sha256": sha(vp.manifest["enrollments"]), "inputs_binding_sha256": inputs_binding_sha256, "timeline_sha256": sha(p["timeline"])}
    lock["lock_sha256"] = sha(lock)
    return lock


def verify_lock(lock, p, vp, inputs_binding_sha256, today):
    """Recompute every protected value; any change to protocol, calendar, partition, membership, inputs or timeline invalidates."""
    try:
        if not isinstance(vp, ValidatedPartition):
            return False, "partition_not_validated"
        vp.assert_intact()
        if sha({k: v for k, v in lock.items() if k != "lock_sha256"}) != lock.get("lock_sha256"):
            return False, "lock_record_altered"
        cal = vp.calendar
        checks = (("protocol_sha256", sha(p), "protocol_changed_after_lock"), ("calendar_sha256", sha(cal), "calendar_changed_after_lock"),
                  ("partition_sha256", vp.manifest["partition_sha256"], "partition_changed_after_lock"),
                  ("membership_sha256", sha(vp.manifest["enrollments"]), "membership_changed_after_lock"),
                  ("inputs_binding_sha256", inputs_binding_sha256, "inputs_changed_after_lock"),
                  ("timeline_sha256", sha(p["timeline"]), "timeline_changed_after_lock"))
        for field, actual, reason in checks:
            if lock.get(field) != actual:
                return False, reason
        test_origin = min(cal[q]["origin"] for q, r in vp.manifest["roles"].items() if r == "test")
        if lock["locked_at_day"] >= test_origin:
            return False, "lock_not_before_test_origin"
        if not _isint(today) or today < lock["locked_at_day"]:
            return False, "lock_in_future"
    except Refused:
        return False, "partition_tampered"
    except (KeyError, TypeError, ValueError, AttributeError):
        return False, "lock_malformed"
    return True, "ok"
