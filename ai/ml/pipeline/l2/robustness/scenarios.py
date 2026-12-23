"""ML-061-B: deterministic synthetic robustness perturbations and descriptive summaries (no model, no refit, no real data).
Each helper returns new objects; inputs are never mutated. Support limits and assumptions are always caller inputs, never defaults."""
import copy
import sys
from fractions import Fraction
from pathlib import Path

_L2 = Path(__file__).resolve().parents[1]
for sub in ("t01", "snapshot", "partition"):
    sys.path.insert(0, str(_L2 / sub))
import t01_target as t  # noqa: E402
import snapshot as sn  # noqa: E402

VERSION = "ml-061-b/1"
NOT_ESTIMABLE = "NOT_ESTIMABLE"


class Refused(ValueError):
    pass


def lose_activity_coverage(contexts, keys):
    out = copy.deepcopy(contexts)
    for k in keys:
        out[k]["activity_coverage_verified"] = False
    return out


def lose_availability(events, keys, types=("vle_activity", "vle_opportunity", "assessment_submission")):
    """Set available_time to unknown for in-window events of the given enrollments (the data kept, the proof removed)."""
    out = copy.deepcopy(events)
    for e in out:
        if e["enrollment_key"] in keys and e["event_type"] in types and isinstance(e["event_time"], int) and e["event_time"] <= t.CUTOFF:
            e["available_time"] = None
    return out


def drop_features(snapshot, columns):
    """Missing feature values: a column becomes unknown (None) for all rows. Models must abstain or use pre-registered handling; zero is forbidden."""
    s = copy.deepcopy(snapshot)
    if any(c not in t.FEATURES for c in columns):
        raise Refused("unknown_feature")
    for row in s["features"]:
        for c in columns:
            row[c] = None
    return s


def _frac(v):
    if v is None:
        return None
    return Fraction(v)


def feature_summary(snapshot, min_support):
    """Descriptive per-feature support, unknown share and exact mean over known values. Below `min_support` known values: NOT_ESTIMABLE."""
    if isinstance(min_support, bool) or not isinstance(min_support, int) or min_support < 1:
        raise Refused("min_support_required")
    out = {}
    n = len(snapshot["features"])
    for f in t.FEATURES:
        known = [_frac(r[f]) for r in snapshot["features"] if r[f] is not None]
        out[f] = {"rows": n, "known": len(known), "unknown": n - len(known),
                  "mean": (str(sum(known) / len(known)) if len(known) >= min_support else NOT_ESTIMABLE)}
    return out


def shift_report(summary_a, summary_b):
    """Descriptive shift between two presentations' summaries. Never a model decision; NOT_ESTIMABLE propagates."""
    out = {}
    for f in t.FEATURES:
        a, b = summary_a[f]["mean"], summary_b[f]["mean"]
        out[f] = NOT_ESTIMABLE if NOT_ESTIMABLE in (a, b) else str(Fraction(b) - Fraction(a))
    return out


def support_report(labels, min_positive, min_negative):
    """Class-imbalance support: counts and an honest status; no resampling, no invented threshold."""
    for v in (min_positive, min_negative):
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise Refused("support_limits_required")
    if any(isinstance(v, bool) or v not in (0, 1) or not isinstance(v, int) for v in labels):
        raise Refused("labels_must_be_integer_0_or_1")
    pos = sum(labels)
    neg = len(labels) - pos
    status = "SUFFICIENT" if pos >= min_positive and neg >= min_negative else "INSUFFICIENT_SUPPORT"
    return {"positives": pos, "negatives": neg, "status": status, "prevalence": str(Fraction(pos, len(labels))) if labels else NOT_ESTIMABLE}


def late_withdrawal_sensitivity(events, contexts, assumptions):
    """Count labels under each previously approved assumption about late/unverified withdrawal reports. `assumptions` maps a name to one of
    'as_known' (unverified withdrawals leave the label unknown), 'unknown_positive' or 'unknown_negative'
    (every enrollment whose label is unknown only because of an unverified withdrawal is counted positive / negative). Reports whether the
    positive count changes across assumptions."""
    allowed = {"as_known", "unknown_positive", "unknown_negative"}
    if not isinstance(assumptions, dict) or not assumptions or any(v not in allowed for v in assumptions.values()):
        raise Refused("assumptions_required")
    by = {}
    for e in events:
        by.setdefault(e["enrollment_key"], []).append(e)
    table = {}
    for name, mode in sorted(assumptions.items()):
        pos = neg = unk = 0
        for k in sorted(contexts):
            r = t.classify(k, by.get(k, []), contexts[k])
            if r["state"] == "ELIGIBLE_POSITIVE":
                pos += 1
            elif r["state"] == "ELIGIBLE_NEGATIVE":
                neg += 1
            elif r["state"] == "UNKNOWN_LABEL":
                maybe = r["reasons"].get("label") == "withdrawal_availability_unverified"
                if mode == "unknown_positive" and maybe:
                    pos += 1
                elif mode == "unknown_negative" and maybe:
                    neg += 1
                else:
                    unk += 1
        table[name] = {"positive": pos, "negative": neg, "unknown": unk}
    ps = [v["positive"] for v in table.values()]
    return {"assumptions": table, "conclusion_flips": len(set(ps)) > 1}


REVOKABLE = ("dataset_version", "rights_version", "binding_sha256")


def require_not_revoked(snapshot, revoked):
    """revoked: {'dataset_version': set, 'rights_version': set, 'binding_sha256': set}. An invalid/revoked source blocks any further use."""
    if not isinstance(revoked, dict) or set(revoked) - set(REVOKABLE):
        raise Refused("revocation_list_malformed")
    for k in REVOKABLE:
        if snapshot["inputs"].get(k) in revoked.get(k, set()):
            raise Refused("revoked:" + k)
    return True


def leakage_battery(events, contexts, inputs):
    """Run named leakage probes on a world; returns {probe: passed}. A probe passes when the perturbation does NOT change the frozen X."""
    base = sn.build_snapshot(events, contexts, inputs)
    probes = {}
    first = sorted(contexts)[0]

    shifted = events + [{"enrollment_key": first, "event_type": "vle_activity", "event_time": t.CUTOFF + 1, "available_time": t.CUTOFF + 1,
                         "source_grain_key": "leak-post", "value": 99}]
    probes["post_cutoff_event"] = _x(shifted, contexts, base, inputs)
    late_visible = events + [{"enrollment_key": first, "event_type": "vle_activity", "event_time": 5, "available_time": t.CUTOFF + 5,
                              "source_grain_key": "leak-late", "value": 99}]
    probes["first_visible_after_cutoff"] = _x(late_visible, contexts, base, inputs)
    future_withdrawal = events + [{"enrollment_key": first, "event_type": "withdrawal", "event_time": t.CUTOFF + 10, "available_time": t.CUTOFF + 10,
                                   "source_grain_key": "leak-wd", "value": None}]
    probes["future_withdrawal"] = _x(future_withdrawal, contexts, base, inputs)
    return probes


def _x(events, contexts, base, inputs):
    new_inputs = dict(inputs)
    new_inputs["input_sha256"] = sn._events_sha(events)
    new_inputs["binding_sha256"] = sn.sha({k: v for k, v in new_inputs.items() if k != "binding_sha256"})
    return sn.build_snapshot(events, contexts, new_inputs)["x_sha256"] == base["x_sha256"]
