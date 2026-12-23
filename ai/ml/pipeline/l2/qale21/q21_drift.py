"""v1.21: local drift and performance monitoring. Standard library only.

Two different questions are answered separately:
  DISTRIBUTION CHANGE  - did the data the model sees move (feature distribution, missingness, coverage, prevalence, reporting delay, domain/semantics)?
  PERFORMANCE CHANGE   - did the model get worse on outcomes that have since matured (AP, Brier, calibration)?
A distribution change alone never says the model got worse; performance needs outcomes. No universal threshold is invented: a statistic is flagged only when it exceeds the
(1 - alpha) quantile of the same statistic under a RESAMPLING NULL built from the institution's own reference data (alpha comes from the owner policy; SYNTHETIC_CONFIG in demos).
Drift can lead to an investigation or a retraining REQUEST. It never activates, retires or retrains anything by itself."""
import math
import os
import random
import statistics
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import q21_train as tr  # noqa: E402
import canon_readiness as rd  # noqa: E402
import evaluate as ev  # noqa: E402


def _quantile_edges(ref, bins):
    s = sorted(ref)
    return sorted({s[min(len(s) - 1, int(len(s) * i / bins))] for i in range(1, bins)})


def _binned(vals, edges):
    c = [0] * (len(edges) + 1)
    for v in vals:
        k = 0
        while k < len(edges) and v > edges[k]:
            k += 1
        c[k] += 1
    return [x / len(vals) for x in c]


def js_divergence(p, q):
    """Jensen-Shannon divergence (base 2, in [0, 1]) of two discrete distributions given as lists or dicts."""
    if isinstance(p, dict):
        keys = sorted(set(p) | set(q))
        p, q = [p.get(k, 0.0) for k in keys], [q.get(k, 0.0) for k in keys]
    m = [(a + b) / 2 for a, b in zip(p, q)]
    kl = lambda a, b: sum(x * math.log2(x / y) for x, y in zip(a, b) if x > 0)  # noqa: E731
    return (kl(p, m) + kl(q, m)) / 2


def ks_statistic(a, b):
    a, b = sorted(a), sorted(b)
    i = j = 0
    d = 0.0
    while i < len(a) and j < len(b):
        x = min(a[i], b[j])
        while i < len(a) and a[i] <= x:
            i += 1
        while j < len(b) and b[j] <= x:
            j += 1
        d = max(d, abs(i / len(a) - j / len(b)))
    return d


def _num_stats(ref, cur):
    edges = _quantile_edges(ref, 10)
    return {"psi": rd.psi(ref, cur), "js": js_divergence(_binned(ref, edges), _binned(cur, edges)), "ks": ks_statistic(ref, cur)}


def _null(ref, n_cur, stat, repeats, alpha, seed):
    """(1 - alpha) quantile of `stat` between a random subsample of the reference (size n_cur, capped at half) and the rest of the reference."""
    n = max(2, min(n_cur, len(ref) // 2))
    rng, vals = random.Random(seed), []
    for _ in range(repeats):
        idx = set(rng.sample(range(len(ref)), n))
        a = [ref[i] for i in idx]
        b = [ref[i] for i in range(len(ref)) if i not in idx]
        v = stat(b, a)
        if v is not None:
            vals.append(v)
    vals.sort()
    return {"critical": vals[min(len(vals) - 1, int(math.ceil((1 - alpha) * len(vals))) - 1)] if vals else None, "null_n": n, "repeats": len(vals)}


def _flag(observed, crit):
    return None if observed is None or crit["critical"] is None else observed > crit["critical"]


def two_proportion(k1, n1, k2, n2, alpha):
    """z test for a difference of proportions; returns (difference, flagged)."""
    if n1 == 0 or n2 == 0:
        return None, None
    p1, p2, p = k1 / n1, k2 / n2, (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    z = statistics.NormalDist().inv_cdf(1 - alpha / 2)
    return p2 - p1, (abs(p2 - p1) > z * se) if se > 0 else (p1 != p2)


def distribution_report(ref_rows, cur_rows, features, policy, seed, ref_delay=None, cur_delay=None, ref_sig=None, cur_sig=None, ref_avail=None, cur_avail=None):
    alpha, reps = policy["drift_alpha"], policy["drift_null_repeats"]
    out = {"method": "resampling null on the institution's own reference data; alpha=%s" % alpha, "thresholds_origin": policy["policy_origin"], "reference_n": len(ref_rows),
           "current_n": len(cur_rows), "features": {}, "flags": []}
    if len(ref_rows) < 20 or len(cur_rows) < 20:
        return dict(out, status="INSUFFICIENT_DATA_FOR_DRIFT_STATISTICS")
    for f in features:
        rv = [r["features"][f] for r in ref_rows if r["features"].get(f) is not None]
        cv = [r["features"][f] for r in cur_rows if r["features"].get(f) is not None]
        e = {"reference_known": len(rv), "current_known": len(cv)}
        d_miss, f_miss = two_proportion(len(ref_rows) - len(rv), len(ref_rows), len(cur_rows) - len(cv), len(cur_rows), alpha)
        e["missingness"] = {"reference": 1 - len(rv) / len(ref_rows), "current": 1 - len(cv) / len(cur_rows), "difference": d_miss, "flagged": f_miss}
        if len(rv) >= 20 and len(cv) >= 20 and rv[0] is not None and len(set(rv)) > 1:
            obs = _num_stats(rv, cv)
            for name in ("psi", "js", "ks"):
                crit = _null(rv, len(cv), lambda a, b, n=name: _num_stats(a, b)[n], reps, alpha, seed)
                e[name] = {"value": obs[name], "critical": crit["critical"], "flagged": _flag(obs[name], crit)}
        else:
            e["status"] = "INSUFFICIENT_KNOWN_VALUES_OR_CONSTANT"
        sr = [r["states"].get(f, "UNAVAILABLE") for r in ref_rows]
        sc = [r["states"].get(f, "UNAVAILABLE") for r in cur_rows]

        def cat_js(a, b):
            ks_ = sorted(set(a) | set(b))
            return js_divergence([a.count(k) / len(a) for k in ks_], [b.count(k) / len(b) for k in ks_])
        e["state_distribution"] = {"js": cat_js(sr, sc), "critical": None}
        crit = _null(sr, len(sc), cat_js, reps, alpha, seed)
        e["state_distribution"].update(critical=crit["critical"], flagged=_flag(e["state_distribution"]["js"], crit))
        out["features"][f] = e
        for k in ("psi", "js", "ks"):
            if e.get(k, {}).get("flagged"):
                out["flags"].append("feature_distribution:%s:%s" % (f, k))
        if f_miss:
            out["flags"].append("missingness:" + f)
        if e["state_distribution"]["flagged"]:
            out["flags"].append("feature_state_distribution:" + f)
    cov = lambda rows: [sum(1 for f in features if r["features"].get(f) is not None) / len(features) for r in rows]  # noqa: E731
    rc, cc = cov(ref_rows), cov(cur_rows)
    o = ks_statistic(rc, cc)
    crit = _null(rc, len(cc), ks_statistic, reps, alpha, seed)
    out["coverage_share"] = {"reference_mean": sum(rc) / len(rc), "current_mean": sum(cc) / len(cc), "ks": o, "critical": crit["critical"], "flagged": _flag(o, crit)}
    if out["coverage_share"]["flagged"]:
        out["flags"].append("coverage_share")
    rl, cl = [r["label"] for r in ref_rows if r["label"] is not None], [r["label"] for r in cur_rows if r["label"] is not None]
    if rl and cl:
        d, fl = two_proportion(sum(rl), len(rl), sum(cl), len(cl), alpha)
        out["prevalence"] = {"reference": sum(rl) / len(rl), "current": sum(cl) / len(cl), "reference_n": len(rl), "current_n": len(cl), "difference": d, "flagged": fl,
                             "note": "current prevalence counts only matured outcomes; a still-open cohort biases it"}
        if fl:
            out["flags"].append("prevalence")
    else:
        out["prevalence"] = {"status": "NOT_ESTIMABLE:no_matured_outcomes_in_current_window"}
    if ref_delay and cur_delay and len(ref_delay) >= 20 and len(cur_delay) >= 20:
        o = ks_statistic(ref_delay, cur_delay)
        crit = _null(ref_delay, len(cur_delay), ks_statistic, reps, alpha, seed)
        out["reporting_delay"] = {"reference_median": statistics.median(ref_delay), "current_median": statistics.median(cur_delay), "ks": o, "critical": crit["critical"], "flagged": _flag(o, crit)}
        if out["reporting_delay"]["flagged"]:
            out["flags"].append("reporting_delay")
    else:
        out["reporting_delay"] = {"status": "INSUFFICIENT_DATA"}
    shift = {}
    if ref_sig is not None and cur_sig is not None:
        shift["semantic_signature_changes"] = sorted(f for f in ref_sig if f in features and cur_sig.get(f) != ref_sig[f])
    if ref_avail is not None and cur_avail is not None:
        shift["features_no_longer_available"] = sorted(f for f in features if ref_avail.get(f, {}).get("status") == "AVAILABLE" and cur_avail.get(f, {}).get("status") != "AVAILABLE")
    out["domain_shift"] = shift
    if shift.get("semantic_signature_changes") or shift.get("features_no_longer_available"):
        out["flags"].append("domain_shift")
    return dict(out, status="OK", flagged=bool(out["flags"]))


def performance_report(pairs, reference, policy):
    """pairs: [(score, label, learner_id)] for logged predictions whose outcome has matured (the outcome was NOT produced by the model). reference: the evaluation evidence metrics of the active model."""
    out = {"n_matured_predictions": len(pairs), "reference": {k: reference.get(k) for k in ("average_precision", "brier", "ece")}, "flags": []}
    y, s, L = [p[1] for p in pairs], [p[0] for p in pairs], [p[2] for p in pairs]
    if len(pairs) < policy["min_eval_labelled"] or sum(y) < policy["min_eval_positives"] or len(y) - sum(y) < policy["min_eval_negatives"]:
        return dict(out, status="INSUFFICIENT_MATURED_OUTCOMES", flagged=None)
    bins = policy["calibration_bins"]
    ap = ev.average_precision(y, s)
    ci_ap = ev.cluster_bootstrap(ev.average_precision, y, s, L, policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])["interval"]
    ci_br = ev.cluster_bootstrap(ev.brier, y, s, L, policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])["interval"]
    ci_ece = ev.cluster_bootstrap(lambda a, b: tr._ece(a, b, bins), y, s, L, policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])["interval"]
    cur = {"average_precision": ap, "ap_interval": ci_ap, "brier": ev.brier(y, s), "brier_interval": ci_br, "ece": tr._ece(y, s, bins), "ece_interval": ci_ece}
    out["current"] = cur
    if ci_ap != ev.NOT_ESTIMABLE and reference.get("average_precision") is not None and ci_ap[1] < reference["average_precision"]:
        out["flags"].append("performance_degradation:average_precision")
    if ci_br != ev.NOT_ESTIMABLE and reference.get("brier") is not None and ci_br[0] > reference["brier"]:
        out["flags"].append("performance_degradation:brier")
    if ci_ece != ev.NOT_ESTIMABLE and reference.get("ece") is not None and ci_ece[0] > reference["ece"]:
        out["flags"].append("calibration_degradation:ece")
    return dict(out, status="OK", flagged=bool(out["flags"]))


def recommend(distribution, performance, label_corrections=0):
    """INVESTIGATE or REQUEST_RETRAINING_REVIEW at most. Never an activation, a retirement or an automatic training."""
    d_flag = bool(distribution and distribution.get("flagged"))
    p_flag = bool(performance and performance.get("flagged"))
    if p_flag:
        action, why = "REQUEST_RETRAINING_REVIEW", "matured outcomes show degraded performance or calibration"
    elif label_corrections:
        action, why = "REQUEST_RETRAINING_REVIEW", "%d outcome corrections since the training dataset" % label_corrections
    elif d_flag:
        action, why = "INVESTIGATE", "the data distribution moved; no evidence yet that performance changed"
    else:
        action, why = "NO_ACTION", "no flag"
    return {"action": action, "reason": why, "distribution_change": d_flag, "performance_degradation": p_flag, "automatic_activation": False, "automatic_training": False}
