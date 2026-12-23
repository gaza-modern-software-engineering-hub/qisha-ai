"""v1.19: module-neutral features and within-module evaluation helpers. Standard library only.
A value is replaced by its rank among the learners of the SAME module at the same prediction day (no label is used; at deployment the whole course's day-28 values
are available together). Missing becomes the neutral 0 and no missing flag exists, so a course with nothing due cannot be recognised by an empty column."""
from collections import defaultdict


def rank_within(values, modules):
    """-> centred rank percentiles in (-0.5, 0.5); None -> 0.0; a module with one distinct value -> all 0.0."""
    if len(values) != len(modules):
        raise ValueError("length_mismatch")
    out = [0.0] * len(values)
    by = defaultdict(list)
    for i, (v, m) in enumerate(zip(values, modules)):
        if v is not None:
            by[m].append(i)
    for idx in by.values():
        idx.sort(key=lambda i: values[i])
        n, j = len(idx), 0
        while j < n:
            k = j
            while k + 1 < n and values[idx[k + 1]] == values[idx[j]]:
                k += 1
            for t in range(j, k + 1):
                out[idx[t]] = ((j + k) / 2 + 0.5) / n - 0.5
            j = k + 1
    return out


def weighted_by_positives(per_module):
    """{module: (value, positives)} -> mean weighted by positives."""
    total = sum(p for _v, p in per_module.values())
    if not total:
        raise ValueError("no_positives")
    return sum(v * p for v, p in per_module.values()) / total
