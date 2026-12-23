"""v1.19 stage 2: fold-safe, module-robust transforms. Standard library only; no labels are ever read.
fit_edges(values, modules) learns per-module quantile edges from a REFERENCE set (training rows for inductive use; the available cohort for transductive use).
bin_value(...) maps one value to a coarse centred bin shared by all modules, so rows carry no module-specific grid of values. Missing -> 0.0 (neutral), no flag."""
from bisect import bisect_left, bisect_right


def fit_edges(values, modules, bins=5, min_reference=20):
    """Per module: the sorted observed REFERENCE values (None when fewer than `min_reference`). Despite the name these are reference lists, not cut points:
    cut points collapse when one value holds most of the mass (v1.19 stage 2 review), a tie-aware mid-rank does not."""
    if len(values) != len(modules):
        raise ValueError("length_mismatch")
    by = {}
    for v, m in zip(values, modules):
        if v is not None:
            by.setdefault(m, []).append(v)
    return {m: (sorted(by[m]) if len(by.get(m, [])) >= min_reference else None) for m in set(modules)}


def bin_value(v, module, edges, bins=5):
    ref = edges.get(module)
    if v is None or ref is None:
        return 0.0
    pct = (bisect_left(ref, v) + bisect_right(ref, v)) / 2 / len(ref)  # tie-aware mid-rank among the reference rows of the same module
    half = (bins - 1) / 2
    return (min(bins - 1, int(pct * bins)) - half) / half


def transform(values, modules, edges, bins=5):
    return [bin_value(v, m, edges, bins) for v, m in zip(values, modules)]


def holm(pvalues):
    """Holm step-down adjusted p-values, same order as the input."""
    n = len(pvalues)
    order = sorted(range(n), key=lambda i: pvalues[i])
    adj, running = [0.0] * n, 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (n - rank) * pvalues[i]))
        adj[i] = running
    return adj


def bootstrap_p(differences):
    """Two-sided bootstrap p-value of 'difference is 0' (percentile method, add-one correction)."""
    n = len(differences)
    return min(1.0, 2 * min((sum(d <= 0 for d in differences) + 1) / (n + 1), (sum(d >= 0 for d in differences) + 1) / (n + 1)))
