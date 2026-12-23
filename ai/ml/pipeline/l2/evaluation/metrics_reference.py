"""ML-060-A: exact-rational reference definitions of the T01-R evaluation metrics (paper design made executable on synthetic inputs).
Definitions only: no model is trained and no data is read. Floats are refused (exactness); every undefined or unsupported quantity is
reported as NOT_ESTIMABLE with a fixed reason instead of a number. No operational threshold or achieved value is invented here."""
from fractions import Fraction

VERSION = "ml-060-a/1"
NOT_ESTIMABLE = "NOT_ESTIMABLE"


class Refused(ValueError):
    pass


def _q(x):
    if isinstance(x, bool) or isinstance(x, float) or not isinstance(x, (int, str, Fraction)):
        raise Refused("exact_numbers_only")
    try:
        return Fraction(x)
    except (ValueError, ZeroDivisionError):
        raise Refused("exact_numbers_only") from None


def _labels(y):
    if not isinstance(y, (list, tuple)) or not y:
        raise Refused("labels_empty")
    if any(isinstance(v, bool) or not isinstance(v, int) or v not in (0, 1) for v in y):
        raise Refused("labels_must_be_integer_0_or_1")
    return list(y)


def _pairs(y, s):
    y = _labels(y)
    if not isinstance(s, (list, tuple)) or len(s) != len(y):
        raise Refused("length_mismatch")
    return y, [_q(v) for v in s]


def fmt(f):
    return None if f is None else (str(f.numerator) if f.denominator == 1 else "%d/%d" % (f.numerator, f.denominator))


def confusion(y, pred):
    y = _labels(y)
    pred = _labels(pred)
    if len(pred) != len(y):
        raise Refused("length_mismatch")
    tp = sum(1 for a, b in zip(y, pred) if a == 1 and b == 1)
    fp = sum(1 for a, b in zip(y, pred) if a == 0 and b == 1)
    fn = sum(1 for a, b in zip(y, pred) if a == 1 and b == 0)
    tn = sum(1 for a, b in zip(y, pred) if a == 0 and b == 0)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn}


def prevalence(y):
    y = _labels(y)
    return Fraction(sum(y), len(y))


def precision_recall_f1(y, pred):
    c = confusion(y, pred)
    out = {}
    out["precision"] = Fraction(c["tp"], c["tp"] + c["fp"]) if c["tp"] + c["fp"] else NOT_ESTIMABLE  # nothing predicted positive
    out["recall"] = Fraction(c["tp"], c["tp"] + c["fn"]) if c["tp"] + c["fn"] else NOT_ESTIMABLE  # no positive in the evaluation set
    if NOT_ESTIMABLE in (out["precision"], out["recall"]):
        out["f1"] = NOT_ESTIMABLE
    else:
        p, r = out["precision"], out["recall"]
        out["f1"] = Fraction(0) if p + r == 0 else 2 * p * r / (p + r)
    return out


def average_precision(y, score):
    """Step-wise AP = sum_n (R_n - R_{n-1}) * P_n over distinct score thresholds (tied scores form one threshold), the definition used by
    common libraries. Not estimable without positives."""
    y, s = _pairs(y, score)
    pos = sum(y)
    if pos == 0:
        return NOT_ESTIMABLE
    ap, tp, fp, prev_r = Fraction(0), 0, 0, Fraction(0)
    for thr in sorted(set(s), reverse=True):
        for yi, si in zip(y, s):
            if si == thr:
                tp += yi
                fp += 1 - yi
        r = Fraction(tp, pos)
        ap += (r - prev_r) * Fraction(tp, tp + fp)
        prev_r = r
    return ap


def roc_auc(y, score):
    """Mann-Whitney form with ties counted 1/2. Not estimable unless both classes are present."""
    y, s = _pairs(y, score)
    pos = [si for yi, si in zip(y, s) if yi == 1]
    neg = [si for yi, si in zip(y, s) if yi == 0]
    if not pos or not neg:
        return NOT_ESTIMABLE
    wins = sum(Fraction(1) if p > n else Fraction(1, 2) if p == n else Fraction(0) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def brier(y, prob):
    y, p = _pairs(y, prob)
    if any(v < 0 or v > 1 for v in p):
        raise Refused("probability_out_of_range")
    return sum((pi - yi) ** 2 for pi, yi in zip(p, y)) / len(y)


def calibration_table(y, prob, edges, min_support):
    """Reliability table on caller-supplied bin edges (no default binning, no default support): per bin count, mean predicted, observed
    rate, and a SUPPORTED/INSUFFICIENT flag. Bins are [e_i, e_{i+1}) except the last, which is closed."""
    y, p = _pairs(y, prob)
    e = [_q(v) for v in edges]
    if len(e) < 2 or e != sorted(set(e)) or e[0] != 0 or e[-1] != 1 or any(v < 0 or v > 1 for v in p):
        raise Refused("bad_bins")
    if isinstance(min_support, bool) or not isinstance(min_support, int) or min_support < 1:
        raise Refused("min_support_required")
    rows = []
    for i in range(len(e) - 1):
        idx = [k for k, pi in enumerate(p) if (e[i] <= pi < e[i + 1]) or (i == len(e) - 2 and pi == e[-1])]
        n = len(idx)
        row = {"bin": [fmt(e[i]), fmt(e[i + 1])], "n": n, "support": "SUPPORTED" if n >= min_support else "INSUFFICIENT"}
        if n:
            row["mean_pred"] = fmt(sum(p[k] for k in idx) / n)
            row["observed_rate"] = fmt(Fraction(sum(y[k] for k in idx), n))
        rows.append(row)
    return rows


def same_cohort(results):
    """results: {model_id: [enrollment_key, ...]}. Every model must be evaluated on exactly the same cohort (same keys, same order-free set)."""
    if not isinstance(results, dict) or len(results) < 2:
        raise Refused("need_two_models")
    sets = {m: (len(keys), frozenset(keys)) for m, keys in results.items()}
    if any(n != len(s) for n, s in sets.values()):
        raise Refused("duplicate_keys_in_cohort")
    if len({s for _, s in sets.values()}) != 1:
        raise Refused("cohorts_differ")
    return True


def summarize(y, score, pred, prob, edges, min_support, min_positive, min_negative):
    """One evaluation summary. Support limits are caller inputs (never defaults): below them a metric is reported NOT_ESTIMABLE."""
    y = _labels(y)
    pos, neg = sum(y), len(y) - sum(y)
    for v in (min_positive, min_negative):
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise Refused("support_limits_required")
    enough = pos >= min_positive and neg >= min_negative
    pr = precision_recall_f1(y, pred)
    out = {"n": len(y), "positives": pos, "negatives": neg, "prevalence": fmt(prevalence(y)), "confusion": confusion(y, pred),
           "support_sufficient": enough}
    for name in ("precision", "recall", "f1"):
        out[name] = pr[name] if (enough and pr[name] == NOT_ESTIMABLE) else (NOT_ESTIMABLE if not enough else fmt(pr[name]))
    ap = average_precision(y, score)
    auc = roc_auc(y, score)
    out["average_precision"] = NOT_ESTIMABLE if not enough or ap == NOT_ESTIMABLE else fmt(ap)
    out["roc_auc"] = NOT_ESTIMABLE if not enough or auc == NOT_ESTIMABLE else fmt(auc)
    out["brier"] = fmt(brier(y, prob))
    out["calibration"] = calibration_table(y, prob, edges, min_support)
    return out


def cluster_ids_valid(rows, key):
    """Uncertainty must account for clustering by learner (and presentation): reject a cluster key that is missing or inconsistent."""
    seen = {}
    for r in rows:
        c = r.get(key)
        if not isinstance(c, str) or not c:
            raise Refused("cluster_key_missing")
        seen.setdefault(c, 0)
        seen[c] += 1
    if len(seen) < 2:
        raise Refused("single_cluster_no_uncertainty_estimate")
    return {c: n for c, n in sorted(seen.items())}
