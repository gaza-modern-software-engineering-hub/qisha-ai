"""OULAD season design (v1.6, PROPOSED protocol amendment; synthetic L2 only, stdlib).
Retrospective portability study. For ONE season (B or J), analysed separately:
  development = the 2013 presentation(s) of that season, split into learner-group-isolated folds (internal development, selection,
                calibration and threshold all happen inside it);
  holdout     = the 2014 presentation(s) of that season, untouched until the final evaluation.
There are exactly TWO independent temporal presentations per season. This module never produces, accepts or reports a third.
The design is refused when support, learner isolation or calendar maturity cannot be established."""
import hashlib
import json
import re

VERSION = "oulad-season-design/1"
SEASONS = ("B", "J")
DEV_YEAR, HOLDOUT_YEAR = "2013", "2014"
PRES = re.compile(r"^(20\d\d)([BJ])$")
STATE_LABEL = {"ELIGIBLE_POSITIVE": 1, "ELIGIBLE_NEGATIVE": 0}
UNASSIGNED = ("UNKNOWN_LABEL", "UNKNOWN_ELIGIBILITY", "EXCLUDED_WITHDREW_BEFORE_CUTOFF", "ELIGIBILITY_RETRACTED_LATE_EVENT")
SUPPORT_KEYS = ("min_dev_positives", "min_dev_negatives", "min_fold_positives", "min_fold_negatives", "min_holdout_positives", "min_holdout_negatives")
USAGE = {"fit": "dev", "calibration": "validation", "selection": "validation", "threshold": "validation", "scoring": "holdout"}


class Refused(ValueError):
    pass


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def split_presentation(code):
    m = PRES.match(code) if isinstance(code, str) else None
    if not m:
        raise Refused("presentation_code_invalid")
    return m.group(1), m.group(2)


def check_calendar(cal, season):
    """The development and holdout presentations of the season must be in the calendar, ordered by a proven origin, with proven label availability."""
    dev, hold = DEV_YEAR + season, HOLDOUT_YEAR + season
    if not isinstance(cal, dict) or dev not in cal or hold not in cal:
        raise Refused("calendar_missing_season_presentations")
    for p in (dev, hold):
        v = cal[p]
        if not isinstance(v, dict) or set(v) != {"origin", "horizon_day", "label_available_day"} or not all(_isint(x) for x in v.values()):
            raise Refused("calendar_entry_invalid")
        if v["horizon_day"] <= 28 or v["label_available_day"] < v["horizon_day"]:
            raise Refused("calendar_label_availability_before_horizon")
    if not cal[dev]["origin"] < cal[hold]["origin"]:
        raise Refused("calendar_order_not_established")
    return dev, hold


def _row_ok(r, cal, dev, hold):
    if not isinstance(r, dict) or not all(isinstance(r.get(f), str) and r.get(f) for f in ("enrollment_key", "learner_key", "presentation_key")):
        raise Refused("row_malformed")
    if r["presentation_key"] not in (dev, hold):
        raise Refused("row_outside_season_design")
    st, lab = r.get("state"), r.get("label")
    if st in STATE_LABEL:
        if not _isint(lab) or lab != STATE_LABEL[st]:
            raise Refused("label_state_inconsistent")
        la = r.get("label_available_day")
        if not _isint(la) or la > cal[r["presentation_key"]]["label_available_day"]:
            raise Refused("row_label_available_after_calendar")
    elif st in UNASSIGNED:
        if lab is not None:
            raise Refused("label_state_inconsistent")
    else:
        raise Refused("unknown_state")


def fold_of(learner_key, k, seed):
    return int(hashlib.sha256(("%d|%s" % (seed, learner_key)).encode("utf-8")).hexdigest(), 16) % k


def design(rows, cal, season, k_folds, seed):
    """Build the design manifest (deterministic). Learners in the holdout presentation are purged from development (learner isolation)."""
    if season not in SEASONS:
        raise Refused("season_invalid")
    if not _isint(k_folds) or k_folds < 2 or not _isint(seed):
        raise Refused("folds_or_seed_invalid")
    dev, hold = check_calendar(cal, season)
    if not isinstance(rows, list):
        raise Refused("rows_malformed")
    seen = set()
    for r in rows:
        _row_ok(r, cal, dev, hold)
        if r["enrollment_key"] in seen:
            raise Refused("duplicate_enrollment")
        seen.add(r["enrollment_key"])
    lab = [r for r in rows if r["state"] in STATE_LABEL]
    holdout = [r for r in lab if r["presentation_key"] == hold]
    hold_learners = {r["learner_key"] for r in holdout}
    devrows, purged = [], []
    for r in lab:
        if r["presentation_key"] != dev:
            continue
        if r["learner_key"] in hold_learners:
            purged.append({"enrollment_key": r["enrollment_key"], "reason": "learner_in_holdout"})
        else:
            devrows.append(r)
    folds = {str(i): [] for i in range(k_folds)}
    for r in devrows:
        folds[str(fold_of(r["learner_key"], k_folds, seed))].append(r["enrollment_key"])
    learner_fold = {}
    for r in devrows:
        f = fold_of(r["learner_key"], k_folds, seed)
        if learner_fold.setdefault(r["learner_key"], f) != f:
            raise Refused("learner_in_two_folds")
    m = {"version": VERSION, "season": season, "dev_presentation": dev, "holdout_presentation": hold, "independent_temporal_presentations": 2,
         "k_folds": k_folds, "seed": seed, "folds": {f: sorted(v) for f, v in folds.items()},
         "dev_enrollments": sorted(r["enrollment_key"] for r in devrows), "holdout_enrollments": sorted(r["enrollment_key"] for r in holdout),
         "labels": {r["enrollment_key"]: r["label"] for r in devrows + holdout},
         "purged": sorted(purged, key=lambda x: x["enrollment_key"]),
         "unassigned": sorted(({"enrollment_key": r["enrollment_key"], "reason": r["state"]} for r in rows if r["state"] not in STATE_LABEL),
                              key=lambda x: x["enrollment_key"]),
         "calendar_sha256": sha({p: cal[p] for p in (dev, hold)}),
         "rows_sha256": sha(sorted([r["enrollment_key"], r["learner_key"], r["presentation_key"], r["state"], r["label"], r.get("label_available_day")] for r in rows)),
         "label_maturity_day": {"dev": max([cal[dev]["origin"] + r["label_available_day"] for r in devrows], default=None),
                                "holdout": max([cal[hold]["origin"] + r["label_available_day"] for r in holdout], default=None)}}
    m["design_sha256"] = design_hash(m)
    return m


def design_hash(m):
    return sha({k: v for k, v in m.items() if k != "design_sha256"})


HOLDOUT_FIELDS = ("holdout_min_positives_met", "holdout_min_negatives_met")
_PLACE = re.compile(r"(?i)^\s*$|to[_ -]?be[_ -]?set|^(tbd|todo|n/?a|none|null|placeholder)$|^<.*>$")


def make_holdout_declaration(analyst, controller, support):
    """Predeclaration of the ONLY pre-lock holdout evidence: two booleans (support limits met or not). Output carries no counts, labels or rates.
    The controller (who holds the restricted membership file and runs the check) must differ from the analyst who will see the booleans."""
    d = {"purpose": "holdout_support_feasibility", "output_fields": list(HOLDOUT_FIELDS), "analyst": analyst, "controller": controller,
         "support_limits_sha256": sha({k: support.get(k) for k in SUPPORT_KEYS}) if isinstance(support, dict) else None}
    d["declaration_sha256"] = sha(d)
    return d


def check_holdout_declaration(decl, support):
    if not isinstance(decl, dict) or set(decl) != {"purpose", "output_fields", "analyst", "controller", "support_limits_sha256", "declaration_sha256"}:
        raise Refused("holdout_support_declaration_required")
    if decl["purpose"] != "holdout_support_feasibility" or decl["output_fields"] != list(HOLDOUT_FIELDS):
        raise Refused("holdout_support_declaration_scope_invalid")
    for who in ("analyst", "controller"):
        if not isinstance(decl[who], str) or _PLACE.search(decl[who]):
            raise Refused("holdout_support_declaration_party_not_named")
    if decl["analyst"] == decl["controller"]:
        raise Refused("holdout_support_declaration_not_independently_controlled")
    if not isinstance(support, dict) or set(support) != set(SUPPORT_KEYS) or decl["support_limits_sha256"] != sha(support):
        raise Refused("holdout_support_limits_not_predeclared")
    if decl["declaration_sha256"] != sha({k: v for k, v in decl.items() if k != "declaration_sha256"}):
        raise Refused("holdout_support_declaration_hash_mismatch")


def _check_limits(support):
    if not isinstance(support, dict) or set(support) != set(SUPPORT_KEYS) or not all(_isint(v) and v >= 1 for v in support.values()):
        raise Refused("support_limits_not_set")


def check_support(m, support):
    """Development and fold support only. Support limits are set by the owner BEFORE lock (never defaulted here). The holdout is NOT read here."""
    _check_limits(support)
    lab = m["labels"]

    def counts(keys):
        pos = sum(1 for k in keys if lab[k] == 1)
        return pos, len(keys) - pos
    dp, dn = counts(m["dev_enrollments"])
    if dp < support["min_dev_positives"] or dn < support["min_dev_negatives"]:
        raise Refused("support_not_established:dev")
    for f, keys in m["folds"].items():
        p, n = counts(keys)
        if p < support["min_fold_positives"] or n < support["min_fold_negatives"]:
            raise Refused("support_not_established:fold")
    return True


def verify_holdout_support(m, support, declaration):
    """RESTRICTED pre-lock holdout feasibility: returns exactly the two predeclared booleans. Requires a valid, independently controlled predeclaration."""
    _check_limits(support)
    check_holdout_declaration(declaration, support)
    lab = m["labels"]
    keys = m["holdout_enrollments"]
    pos = sum(1 for k in keys if lab[k] == 1)
    return {"declaration_sha256": declaration["declaration_sha256"], "holdout_min_positives_met": pos >= support["min_holdout_positives"],
            "holdout_min_negatives_met": len(keys) - pos >= support["min_holdout_negatives"]}


def check_timeline(cal, m, tl):
    """tl: fit_day, lock_day, eval_day. Development labels must be available before fit and lock; lock precedes the holdout origin;
    evaluation happens only after the holdout labels are actually available."""
    if not isinstance(tl, dict) or set(tl) != {"fit_day", "lock_day", "eval_day"} or not all(_isint(v) for v in tl.values()):
        raise Refused("timeline_fields")
    dev_m, hold_m = m["label_maturity_day"]["dev"], m["label_maturity_day"]["holdout"]
    if dev_m is None or hold_m is None:
        raise Refused("calendar_maturity_not_established")
    origin_h = cal[m["holdout_presentation"]]["origin"]
    if not (dev_m <= tl["fit_day"] <= tl["lock_day"] < origin_h):
        raise Refused("development_labels_unavailable_or_lock_after_holdout_origin")
    if tl["eval_day"] < hold_m:
        raise Refused("holdout_labels_unavailable_at_evaluation")
    return True


class ValidatedSeasonDesign:
    """Only obtainable from validate_design(); nothing mutable is exposed; assert_intact() before every use."""
    __slots__ = ("_m", "_cal", "_sets", "_fp")
    _token = object()

    def __init__(self, token, m, cal):
        if token is not ValidatedSeasonDesign._token:
            raise Refused("use_validate_design")
        mm, cc = canon(m), canon(cal)
        object.__setattr__(self, "_m", mm)
        object.__setattr__(self, "_cal", cc)
        object.__setattr__(self, "_sets", {"dev": frozenset(m["dev_enrollments"]), "holdout": frozenset(m["holdout_enrollments"]),
                                           **{"fold" + f: frozenset(v) for f, v in m["folds"].items()}})
        object.__setattr__(self, "_fp", sha([mm, cc]))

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

    def assert_intact(self):
        try:
            m = json.loads(self._m)
            ok = (sha([self._m, self._cal]) == self._fp and design_hash(m) == m["design_sha256"]
                  and self._sets == {"dev": frozenset(m["dev_enrollments"]), "holdout": frozenset(m["holdout_enrollments"]),
                                     **{"fold" + f: frozenset(v) for f, v in m["folds"].items()}}
                  and not (set(m["dev_enrollments"]) & set(m["holdout_enrollments"])))
        except (KeyError, TypeError, ValueError, AttributeError):
            ok = False
        if not ok:
            raise Refused("design_tampered")
        return True

    def keys(self, name):
        self.assert_intact()
        return self._sets[name]


def validate_design(manifest, rows, cal, season, k_folds, seed):
    expected = design(rows, cal, season, k_folds, seed)
    if not isinstance(manifest, dict) or manifest != expected or design_hash(manifest) != manifest.get("design_sha256"):
        raise Refused("design_content_mismatch")
    return ValidatedSeasonDesign(ValidatedSeasonDesign._token, expected, cal)


def check_usage(vd, purpose, keys, validation_fold=None):
    """fit: development rows outside the validation fold; calibration/selection/threshold: the validation fold only; scoring: holdout only."""
    if not isinstance(vd, ValidatedSeasonDesign) or purpose not in USAGE:
        raise Refused("usage_refused")
    vd.assert_intact()
    keys = set(keys)
    if purpose == "scoring":
        allowed = vd.keys("holdout")
    else:
        if not _isint(validation_fold) or not (0 <= validation_fold < vd.manifest["k_folds"]):
            raise Refused("validation_fold_required")
        val = vd.keys("fold%d" % validation_fold)
        allowed = vd.keys("dev") - val if purpose == "fit" else val
    if not keys or not keys <= allowed:
        raise Refused("usage_outside_design:" + purpose)
    return True


OULAD_FEATURES = ("F-T01-ACT-DAYS", "F-T01-SUBMITTED")  # F-T01-ACT-EXPOSURE is excluded until opportunity coverage is established
OULAD_EXCLUDED = ("F-T01-REG-DAY", "F-T01-ACT-OPP", "F-T01-CTX", "F-T01-GRADE", "F-T01-ACT-EXPOSURE")
PROTOCOL_FIELDS = {"mode", "season", "hypothesis_id", "baseline_id", "metrics", "threshold_policy", "calibration_set", "selection_set", "feature_allowlist",
                   "excluded_features", "seed", "timeline", "design_sha256", "support", "availability_policy_sha256", "stopping_rules", "model_config"}
MODEL_NAMES = ("M2-logistic", "M3-tree", "M4-forest", "M5-boosting")
MODEL_CONFIG_KEYS = {"candidate_grid", "rule", "calibration", "threshold_rule", "bootstrap", "comparison_criteria"}
BOOTSTRAP_KEYS = {"dev_resamples", "dev_tail", "eval_resamples", "eval_tail", "eval_bins", "seed"}
COMPARISON = "highest_dev_oof_ap_with_clustered_interval_above_prevalence"
PLACEHOLDER = re.compile(r"(?i)^\s*$|to[_ -]?be[_ -]?set|^(tbd|todo|n/?a|none|null|placeholder|fixme|xxx+)$|^<.*>$")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def validate_model_config(c):
    """The part of the protocol that fixes training and evaluation: candidate grid, rule, calibration, threshold rule, bootstrap and comparison criteria.
    Nothing here has an operational default: the owner/protocol supplies every value."""
    if not isinstance(c, dict) or set(c) != MODEL_CONFIG_KEYS:
        raise Refused("model_config_fields")
    g = c["candidate_grid"]
    if not isinstance(g, dict) or not g or any(k not in MODEL_NAMES or not isinstance(v, list) or not v or any(not isinstance(q, dict) for q in v) for k, v in g.items()):
        raise Refused("model_config_grid")
    r = c["rule"]
    if r is not None and (not isinstance(r, dict) or set(r) != {"feature", "op", "value"} or r["op"] not in ("<=", ">=") or not _num(r["value"])):
        raise Refused("model_config_rule")
    if c["calibration"] not in ("none", "platt") or c["threshold_rule"] != "max_f1_on_development_oof" or c["comparison_criteria"] != COMPARISON:
        raise Refused("model_config_calibration_threshold_or_comparison")
    b = c["bootstrap"]
    if not isinstance(b, dict) or set(b) != BOOTSTRAP_KEYS:
        raise Refused("model_config_bootstrap")
    if not all(_isint(b[k]) and b[k] >= 1 for k in ("dev_resamples", "eval_resamples", "eval_bins")) or not _isint(b["seed"])             or not all(_num(b[k]) and 0 < b[k] < 0.5 for k in ("dev_tail", "eval_tail")):
        raise Refused("model_config_bootstrap_values")
    return True


def validate_protocol(p, vd, final=True, holdout_support=None):
    if not isinstance(p, dict) or set(p) != PROTOCOL_FIELDS:
        raise Refused("protocol_fields")
    if p["mode"] != "retrospective_portability":
        raise Refused("protocol_mode")  # never prospective or production-validated prediction
    m = vd.manifest
    if p["season"] != m["season"] or p["design_sha256"] != m["design_sha256"]:
        raise Refused("protocol_design_mismatch")
    if p["calibration_set"] != "validation_fold" or p["selection_set"] != "validation_fold" or p["threshold_policy"] != "fixed_on_validation_fold_before_lock":
        raise Refused("calibration_or_selection_not_on_development")
    if sorted(p["feature_allowlist"]) != sorted(OULAD_FEATURES) or sorted(p["excluded_features"]) != sorted(OULAD_EXCLUDED):
        raise Refused("feature_lists_differ_from_amendment")
    if not _isint(p["seed"]) or not isinstance(p["metrics"], list) or not p["metrics"] or p["metrics"][0] != "average_precision":
        raise Refused("metrics_or_seed")
    if not isinstance(p["stopping_rules"], list) or not p["stopping_rules"]:
        raise Refused("stopping_rules")
    if not isinstance(p["availability_policy_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", p["availability_policy_sha256"]):
        raise Refused("availability_policy_not_bound")
    check_support(m, p["support"])
    check_timeline(vd.calendar, m, p["timeline"])
    validate_model_config(p["model_config"])
    if final:
        hs = holdout_support
        if not isinstance(hs, dict) or set(hs) != {"declaration_sha256", *HOLDOUT_FIELDS} or not re.fullmatch(r"[0-9a-f]{64}", str(hs.get("declaration_sha256"))):
            raise Refused("holdout_support_verification_required")
        if hs["holdout_min_positives_met"] is not True or hs["holdout_min_negatives_met"] is not True:
            raise Refused("support_not_established:holdout")
        strings = [p["hypothesis_id"], p["baseline_id"], *p["metrics"], *p["stopping_rules"]]
        if not all(isinstance(x, str) for x in strings) or any(PLACEHOLDER.search(x) for x in strings):
            raise Refused("placeholder_in_final_protocol")
    return True


def lock(p, vd, lock_day, inputs_binding_sha256, holdout_support=None, recorded_on=None):
    vd.assert_intact()
    validate_protocol(p, vd, final=True, holdout_support=holdout_support)
    if not _isint(lock_day) or lock_day != p["timeline"]["lock_day"]:
        raise Refused("lock_day_mismatch")
    if not isinstance(inputs_binding_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", inputs_binding_sha256):
        raise Refused("inputs_binding_form")
    if not isinstance(recorded_on, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", recorded_on):
        raise Refused("research_lock_recorded_on_required")  # ACTUAL date of the lock; lock_day is only the simulated historical cutoff
    L = {"locked_at_day": lock_day, "protocol_sha256": sha(p), "design_sha256": vd.manifest["design_sha256"], "holdout_sha256": sha(vd.manifest["holdout_enrollments"]),
         "inputs_binding_sha256": inputs_binding_sha256, "calendar_sha256": sha(vd.calendar), "timeline_sha256": sha(p["timeline"]),
         "holdout_support_declaration_sha256": holdout_support["declaration_sha256"], "research_lock_recorded_on": recorded_on,
         "simulated_lock_day": lock_day, "note": "locked_at_day is a historical simulated cutoff; research_lock_recorded_on is the real recording date"}
    L["lock_sha256"] = sha(L)
    return L


def verify_lock(L, p, vd, inputs_binding_sha256, today):
    try:
        vd.assert_intact()
        if sha({k: v for k, v in L.items() if k != "lock_sha256"}) != L.get("lock_sha256"):
            return False, "lock_record_altered"
        m = vd.manifest
        for field, actual, why in (("protocol_sha256", sha(p), "protocol_changed_after_lock"), ("design_sha256", m["design_sha256"], "design_changed_after_lock"),
                                   ("holdout_sha256", sha(m["holdout_enrollments"]), "holdout_changed_after_lock"),
                                   ("inputs_binding_sha256", inputs_binding_sha256, "inputs_changed_after_lock"),
                                   ("calendar_sha256", sha(vd.calendar), "calendar_changed_after_lock"), ("timeline_sha256", sha(p["timeline"]), "timeline_changed_after_lock")):
            if L.get(field) != actual:
                return False, why
        if L["locked_at_day"] >= vd.calendar[m["holdout_presentation"]]["origin"]:
            return False, "lock_not_before_holdout_origin"
        if not _isint(today) or today < L["locked_at_day"]:
            return False, "lock_in_future"
    except Refused:
        return False, "design_tampered"
    except (KeyError, TypeError, ValueError, AttributeError):
        return False, "lock_malformed"
    return True, "ok"
