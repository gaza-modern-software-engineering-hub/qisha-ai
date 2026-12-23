"""v1.20: reusable explainability layer for ELIGIBLE RESEARCH models. Standard library only.

Everything here describes how a fitted model behaves on data. NOTHING here is a causal claim: a coefficient, a permutation drop or a Shapley value says what the model
uses, not what would change a learner's outcome. Explanations are computed on held-out evaluation partitions with background values taken from the training rows only.

Methods
- linear_contributions: exact Shapley values of a linear logit under the independent-features background (coefficient * (z - training mean of z)). Sum + base = logit.
- permutation_importance / grouped: drop in a metric when a column (or a group of columns jointly) is shuffled on HELD-OUT rows; optionally shuffled only within
  a stratum (for example a module) so that module-level information is kept and only learner-level information is destroyed.
- stability: rank correlation and top-k overlap of importance vectors across folds, sign stability of coefficients.
- correlated_groups: single-linkage groups of columns whose absolute Spearman correlation reaches a threshold.
- explanation_response: the integration-facing answer. An explanation is unavailable whenever the prediction is unavailable."""
import math
import random

METHODS = ("linear_logit_coefficients", "linear_shapley", "permutation_importance", "grouped_permutation_importance")
NON_CAUSAL_NOTE = "model-behaviour explanation, not a causal effect and not advice about a learner"


def _ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks, i = [0.0] * len(values), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return ranks


def spearman(a, b):
    """None when either side is constant (a rank correlation is undefined there)."""
    if len(a) != len(b) or len(a) < 2:
        return None
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    sa = math.sqrt(sum((x - ma) ** 2 for x in ra))
    sb = math.sqrt(sum((x - mb) ** 2 for x in rb))
    if sa == 0 or sb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / (sa * sb)


def top_k_overlap(a, b, k):
    """Jaccard overlap of the k largest entries (by absolute value) of two importance vectors over the same columns."""
    def top(v):
        return set(sorted(range(len(v)), key=lambda i: -abs(v[i]))[:k])
    ta, tb = top(a), top(b)
    return len(ta & tb) / len(ta | tb)


def stability(vectors, k=5):
    """Mean pairwise Spearman correlation and top-k Jaccard over folds. Pairs with an undefined correlation are skipped and counted."""
    rho, jac, skipped = [], [], 0
    for i in range(len(vectors)):
        for j in range(i + 1, len(vectors)):
            r = spearman([abs(x) for x in vectors[i]], [abs(x) for x in vectors[j]])
            if r is None:
                skipped += 1
            else:
                rho.append(r)
            jac.append(top_k_overlap(vectors[i], vectors[j], min(k, len(vectors[i]))))
    return {"mean_rank_correlation": (sum(rho) / len(rho)) if rho else None, "mean_top_k_overlap": (sum(jac) / len(jac)) if jac else None,
            "pairs": len(jac), "pairs_without_rank_correlation": skipped, "k": k}


def sign_stability(coefficient_rows, tolerance=0.0):
    """Per column: share of folds that agree with the majority sign, and whether the direction is unstable (any disagreement). Zeros do not vote."""
    out = []
    for j in range(len(coefficient_rows[0])):
        signs = [1 if row[j] > tolerance else -1 for row in coefficient_rows if abs(row[j]) > tolerance]
        if not signs:
            out.append({"agreement": None, "unstable": False, "folds_with_effect": 0})
            continue
        pos = sum(1 for s in signs if s > 0)
        agree = max(pos, len(signs) - pos) / len(signs)
        out.append({"agreement": agree, "unstable": agree < 1.0, "folds_with_effect": len(signs)})
    return out


def linear_contributions(coefficients, z_row, z_mean):
    """Exact Shapley values for a linear logit with independent features: phi_j = coef_j * (z_j - mean_j). base = intercept + coef . mean."""
    return [c * (z - m) for c, z, m in zip(coefficients, z_row, z_mean)]


def logit_to_probability(x):
    return 1.0 / (1.0 + math.exp(-x))


def coefficient_to_probability_effect(coefficients, intercept, z_rows, step=1.0):
    """Average change in predicted probability when each standardized column rises by `step` (one SD), others fixed. An odds ratio is exp(coef): they differ."""
    out = []
    for j in range(len(coefficients)):
        total = 0.0
        for z in z_rows:
            base = intercept + sum(c * v for c, v in zip(coefficients, z))
            total += logit_to_probability(base + coefficients[j] * step) - logit_to_probability(base)
        out.append(total / len(z_rows))
    return out


def _shuffled(values, rng, strata=None):
    out = list(values)
    if strata is None:
        rng.shuffle(out)
        return out
    where = {}
    for i, s in enumerate(strata):
        where.setdefault(s, []).append(i)
    for idx in where.values():
        vals = [values[i] for i in idx]
        rng.shuffle(vals)
        for i, v in zip(idx, vals):
            out[i] = v
    return out


def permutation_importance(predict, rows, y, metric, groups, repeats=3, seed=0, strata=None):
    """rows: list of lists (held-out). groups: {name: [column indexes]} (a single column is a group of one). predict(rows)->scores, metric(y, scores)->float (higher is better).
    Returns {name: {"drop": mean metric drop, "sd": sd, "repeats": n}}. The same row permutation is applied to all columns of a group, so correlated columns move together."""
    baseline = metric(y, predict(rows))
    out = {}
    for name, cols in groups.items():
        drops = []
        for r in range(repeats):
            rng = random.Random("%s|%s|%d" % (seed, name, r))
            perm = _shuffled(list(range(len(rows))), rng, strata)
            changed = [list(row) for row in rows]
            for c in cols:
                for i in range(len(rows)):
                    changed[i][c] = rows[perm[i]][c]
            drops.append(baseline - metric(y, predict(changed)))
        mean = sum(drops) / len(drops)
        sd = math.sqrt(sum((d - mean) ** 2 for d in drops) / (len(drops) - 1)) if len(drops) > 1 else 0.0
        out[name] = {"drop": mean, "sd": sd, "repeats": repeats}
    return out


def correlated_groups(columns, names, threshold=0.8):
    """columns: list of equal-length value lists (None allowed, skipped pairwise). Single-linkage groups with |Spearman| >= threshold. Singletons are kept."""
    parent = list(range(len(columns)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    pairs = []
    for i in range(len(columns)):
        for j in range(i + 1, len(columns)):
            keep = [k for k in range(len(columns[i])) if columns[i][k] is not None and columns[j][k] is not None]
            if len(keep) < 10:
                continue
            r = spearman([columns[i][k] for k in keep], [columns[j][k] for k in keep])
            if r is not None and abs(r) >= threshold:
                parent[find(i)] = find(j)
                pairs.append((names[i], names[j], round(r, 3)))
    groups = {}
    for i, n in enumerate(names):
        groups.setdefault(find(i), []).append(n)
    return {"groups": sorted(groups.values(), key=lambda g: (-len(g), g)), "linked_pairs": pairs, "threshold": threshold}


def explanation_response(model_state, prediction, dictionary_version, method=None, factors=None, feature_availability=None, limitations=None, provenance=None):
    """Integration-facing explanation answer. `model_state` is the registry state of the model ("MODEL_UNAVAILABLE", "RESEARCH_ONLY", "ELIGIBLE", ...).
    An explanation is available only when a prediction is available AND the model is eligible AND the method is known. Research explanations are marked as such."""
    limitations = list(limitations or []) + [NON_CAUSAL_NOTE]
    base = {"model_state": model_state, "dictionary_version": dictionary_version, "feature_availability": feature_availability or {}, "limitations": limitations,
            "provenance": provenance or {}, "explanation_method": method, "top_factors": [], "audience": "RESEARCH_ONLY"}
    if prediction is None or model_state in ("MODEL_UNAVAILABLE", "REJECTED", "UNRESOLVED_SEMANTICS"):
        reason = "prediction_unavailable" if prediction is None else "model_not_eligible:%s" % model_state
        return dict(base, available=False, prediction_available=False, reason=reason)
    if method not in METHODS:
        return dict(base, available=False, prediction_available=True, reason="unknown_method")
    ordered = sorted(factors or [], key=lambda f: -abs(f["contribution"]))[:5]
    return dict(base, available=True, prediction_available=True, reason=None, top_factors=[{"feature": f["feature"], "contribution": f["contribution"]} for f in ordered],
                audience="PRODUCTION_CANDIDATE" if model_state == "ELIGIBLE" else "RESEARCH_ONLY")
