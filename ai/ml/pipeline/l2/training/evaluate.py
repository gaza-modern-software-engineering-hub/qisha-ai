"""Evaluation and baseline pipeline (v1.8). Standard library only; exact definitions; reproducible; honest about non-estimable metrics.

* Metrics are computed on supplied (label, score) pairs. O(n log n) average precision and ROC-AUC (rank based, ties grouped).
* Missing predictions (None) are never imputed: `missing="refuse"` (default) or `missing="drop"` which reports coverage and the unscored count.
* Uncertainty: learner-clustered percentile bootstrap (all rows of a learner are resampled together).
* Baseline fitting is authorized at THIS boundary by gate.authorize_execution (evidence re-verified on every call); there is no caller-supplied
  'may_start'. Scope label: SYNTHETIC_TEST_EVIDENCE or RESEARCH_AUTHORIZED_STRUCTURAL. Retrospective results are never production-validated
  institutional performance."""
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate  # noqa: E402

NOT_ESTIMABLE = "NOT_ESTIMABLE"


class Refused(ValueError):
    pass


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def prepare(y, s, missing="refuse"):
    """Validate and return (y, s, info). info = {n_total, n_scored, unscored, coverage}."""
    if not isinstance(y, (list, tuple)) or not isinstance(s, (list, tuple)) or len(y) != len(s) or not y:
        raise Refused("lengths_differ_or_empty")
    if any(v not in (0, 1) or isinstance(v, bool) for v in y):
        raise Refused("labels_must_be_0_or_1")
    if missing not in ("refuse", "drop"):
        raise Refused("missing_policy_invalid")
    keep = [i for i, v in enumerate(s) if v is not None]
    if len(keep) != len(s) and missing == "refuse":
        raise Refused("missing_predictions")
    if any(not _num(s[i]) for i in keep):
        raise Refused("scores_must_be_finite_numbers")
    yy, ss = [y[i] for i in keep], [s[i] for i in keep]
    info = {"n_total": len(y), "n_scored": len(keep), "unscored": len(y) - len(keep), "coverage": len(keep) / len(y)}
    if not keep:
        info["note"] = "no_scored_rows"
    return yy, ss, info


def confusion(y, pred):
    tp = sum(1 for a, b in zip(y, pred) if a == 1 and b == 1)
    fp = sum(1 for a, b in zip(y, pred) if a == 0 and b == 1)
    fn = sum(1 for a, b in zip(y, pred) if a == 1 and b == 0)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": len(y) - tp - fp - fn}


def threshold_metrics(y, s, threshold, missing="refuse"):
    if not _num(threshold):
        raise Refused("threshold_invalid")
    y, s, info = prepare(y, s, missing)
    c = confusion(y, [1 if x >= threshold else 0 for x in s])
    prec = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else NOT_ESTIMABLE
    rec = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else NOT_ESTIMABLE
    f1 = 2 * c["tp"] / (2 * c["tp"] + c["fp"] + c["fn"]) if 2 * c["tp"] + c["fp"] + c["fn"] else NOT_ESTIMABLE
    return {"threshold": threshold, "confusion": c, "precision": prec, "recall": rec, "f1": f1, "coverage": info["coverage"], "unscored": info["unscored"]}


def average_precision(y, s, missing="refuse"):
    """AP = sum over distinct score thresholds of (R_n - R_{n-1}) * P_n (ties grouped). O(n log n). NOT_ESTIMABLE without scored positives."""
    y, s, _ = prepare(y, s, missing)
    pos = sum(y)
    if pos == 0:
        return NOT_ESTIMABLE
    order = sorted(range(len(s)), key=lambda i: -s[i])
    tp = fp = 0
    prev_recall, ap, i = 0.0, 0.0, 0
    while i < len(order):
        j = i
        while j < len(order) and s[order[j]] == s[order[i]]:
            if y[order[j]] == 1:
                tp += 1
            else:
                fp += 1
            j += 1
        recall, precision = tp / pos, tp / (tp + fp)
        ap += (recall - prev_recall) * precision
        prev_recall, i = recall, j
    return ap


def roc_auc(y, s, missing="refuse"):
    """Mann-Whitney U from midranks (ties 1/2). O(n log n). NOT_ESTIMABLE unless both classes are present among scored rows."""
    y, s, _ = prepare(y, s, missing)
    npos = sum(y)
    nneg = len(y) - npos
    if npos == 0 or nneg == 0:
        return NOT_ESTIMABLE
    order = sorted(range(len(s)), key=lambda i: s[i])
    rank_sum, i = 0.0, 0
    while i < len(order):
        j = i
        while j < len(order) and s[order[j]] == s[order[i]]:
            j += 1
        mid = (i + 1 + j) / 2.0
        rank_sum += mid * sum(1 for k in range(i, j) if y[order[k]] == 1)
        i = j
    return (rank_sum - npos * (npos + 1) / 2.0) / (npos * nneg)


def brier(y, p, missing="refuse"):
    y, p, _ = prepare(y, p, missing)
    if any(not 0 <= x <= 1 for x in p):
        raise Refused("probabilities_out_of_range")
    return sum((a - b) ** 2 for a, b in zip(y, p)) / len(y)


def calibration_curve(y, p, bins, missing="refuse"):
    """Equal-width bins on [0,1]; `bins` is REQUIRED (no default invented). Empty bins stay empty (never interpolated)."""
    if not isinstance(bins, int) or isinstance(bins, bool) or bins < 1:
        raise Refused("bins_invalid")
    y, p, _ = prepare(y, p, missing)
    if any(not 0 <= x <= 1 for x in p):
        raise Refused("probabilities_out_of_range")
    out = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        idx = [k for k, x in enumerate(p) if (lo <= x < hi) or (i == bins - 1 and x == 1)]
        out.append({"lo": lo, "hi": hi, "n": len(idx), "mean_predicted": (sum(p[k] for k in idx) / len(idx)) if idx else NOT_ESTIMABLE,
                    "observed_rate": (sum(y[k] for k in idx) / len(idx)) if idx else NOT_ESTIMABLE})
    return out


def cluster_bootstrap(metric, y, s, clusters, resamples, seed, tail):
    """Learner-clustered percentile bootstrap: whole clusters (learners) are drawn with replacement. resamples, seed and tail mass are REQUIRED
    (no operational default). Resamples where the metric is not estimable are counted and excluded. Missing predictions are refused here."""
    if not isinstance(resamples, int) or isinstance(resamples, bool) or resamples < 1:
        raise Refused("resamples_invalid")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise Refused("seed_invalid")
    if not _num(tail) or not 0 < tail < 0.5:
        raise Refused("tail_invalid")
    y, s, _ = prepare(y, s, "refuse")
    if not isinstance(clusters, (list, tuple)) or len(clusters) != len(y) or any(c is None for c in clusters):
        raise Refused("clusters_invalid")
    groups = {}
    for i, c in enumerate(clusters):
        groups.setdefault(c, []).append(i)
    keys = sorted(groups, key=str)
    rng = random.Random(seed)
    vals, bad = [], 0
    for _ in range(resamples):
        idx = [i for _k in range(len(keys)) for i in groups[keys[rng.randrange(len(keys))]]]
        v = metric([y[i] for i in idx], [s[i] for i in idx])
        if v == NOT_ESTIMABLE:
            bad += 1
        else:
            vals.append(v)
    if not vals:
        return {"interval": NOT_ESTIMABLE, "not_estimable_resamples": bad, "resamples": resamples, "clusters": len(keys)}
    vals.sort()
    return {"interval": [vals[int(tail * (len(vals) - 1))], vals[int(math.ceil((1 - tail) * (len(vals) - 1)))]], "not_estimable_resamples": bad,
            "resamples": resamples, "clusters": len(keys), "method": "learner_clustered_percentile"}


def full_report(y, s, threshold, bins, missing="refuse", scope="SYNTHETIC_OR_RETROSPECTIVE_NOT_PRODUCTION_VALIDATED"):
    _, _, info = prepare(y, s, missing)
    yy, ss, _ = prepare(y, s, missing)
    return {"average_precision": average_precision(yy, ss), "roc_auc": roc_auc(yy, ss), "brier": brier(yy, ss), "at_threshold": threshold_metrics(yy, ss, threshold),
            "calibration_curve": calibration_curve(yy, ss, bins), "n": len(yy), "positives": sum(yy), "coverage": info["coverage"], "unscored": info["unscored"],
            "scope": scope}


# ---- baselines (stdlib); authorized at this boundary --------------------------------------------------------------------------------------
STAGE = "S7_DEVELOPMENT_TRAINING"


def _authorize(run, stage=STAGE, extra=()):
    """run = {"evidence": ..., "ctx": ..., "request": ...}. Evidence is re-verified here, at use time."""
    if not isinstance(run, dict) or set(run) != {"evidence", "ctx", "request"}:
        raise Refused("training_not_authorized_by_gate")
    try:
        return gate.authorize_execution(stage, run["evidence"], run["ctx"], run["request"], extra)
    except gate.NotAuthorized as err:
        raise Refused("training_not_authorized_by_gate:" + err.code + "".join(":" + b.get("item", "?") + "=" + b.get("why", "?") for b in err.blockers[:6])) from err


def fit_prevalence(y_dev, run):
    """M0: constant probability = development prevalence. Development labels only."""
    auth = _authorize(run)
    if not y_dev or any(v not in (0, 1) or isinstance(v, bool) for v in y_dev):
        raise Refused("labels_must_be_0_or_1")
    p = sum(y_dev) / len(y_dev)
    return {"model": "M0-prevalence", "p": p, "authorization": auth, "predict": lambda xs: [p] * len(xs)}


def fit_rule(rule, run):
    """M1: transparent rule from the PROTOCOL (not tuned here): {"feature", "op": "<=" or ">=", "value": number}; unknown feature -> unknown score."""
    auth = _authorize(run)
    if not isinstance(rule, dict) or set(rule) != {"feature", "op", "value"} or rule["op"] not in ("<=", ">=") or not _num(rule["value"]):
        raise Refused("rule_malformed")

    def predict(rows):
        out = []
        for r in rows:
            v = r.get(rule["feature"])
            out.append(None if v is None else float((v <= rule["value"]) if rule["op"] == "<=" else (v >= rule["value"])))
        return out
    return {"model": "M1-rule", "rule": dict(rule), "authorization": auth, "predict": predict}
