"""S1-BL-026 deterministic scoped measurement core (S1 thin cut).

Pure exact-rational computation over a committed snapshot: no DB, clock,
network or float. K (valid comparable pair) stays distinct from V (valid
post with approved applicable target, regardless of pre). Missing is never
zero; a true observed zero is a value. Threshold comparison uses the exact
unrounded value (79.995 < 80); rounding is display-only in M15.
Aggregation sums counts and numerators, never averages rates.
"""
from fractions import Fraction


def _exact(value):
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError("float_or_bool_refused")
    if isinstance(value, Fraction):
        if abs(value) > 10**6:
            raise ValueError("exact_value_out_of_bounds")
        return value
    if isinstance(value, int):
        if abs(value) > 10**6:
            raise ValueError("exact_value_out_of_bounds")
        parsed = Fraction(value)
        if abs(parsed) > 10**6:
            raise ValueError("exact_value_out_of_bounds")
        return parsed
    if isinstance(value, str):
        if len(value) > 32 or not all(c.isdigit() or c in "+-." for c in value):
            raise ValueError("invalid_exact_decimal")
        parsed = Fraction(value)
        if abs(parsed) > 10**6:
            raise ValueError("exact_value_out_of_bounds")
        return parsed
    raise TypeError("exact value required")


def compute(*, eligible, observations, target=None, bounds=("0", "100"),
            applicability=None, universal_applicability=False):
    """Compute E/K/V/A and exact metrics for one cohort x skill snapshot.

    ``observations`` items: member, occasion (pre/post), score (exact
    string/Fraction/int or None for missing), status. Only ``accepted``
    committed records count; quarantined/rejected never enter.
    ``applicability`` maps member -> True/False; absent means valid only
    when a target exists and no map is supplied (caller-resolved rule).
    """
    members = list(dict.fromkeys(eligible))
    member_set = set(members)
    scores = {}
    exclusions = {}
    for obs in observations:
        member, occasion = obs.get("member"), obs.get("occasion")
        if member not in member_set:
            exclusions["EX-NOT-ELIGIBLE"] = exclusions.get("EX-NOT-ELIGIBLE", 0) + 1
            continue
        if obs.get("status") != "accepted" or occasion not in ("pre", "post"):
            continue
        if obs.get("score") is None:
            continue
        try:
            value = _exact(obs["score"])
        except (TypeError, ValueError):
            exclusions["EX-INVALID-VALUE"] = exclusions.get("EX-INVALID-VALUE", 0) + 1
            continue
        kind = obs.get("value_kind")
        if kind is not None and kind not in ("raw", "normalized"):
            exclusions["EX-INVALID-VALUE"] = \
                exclusions.get("EX-INVALID-VALUE", 0) + 1
            continue
        key = (member, occasion)
        entry = (value, kind)
        if key in scores and scores[key] != entry:
            scores[key] = None  # conflicting duplicate: occasion quarantined
            exclusions["EX-CONFLICT-QUARANTINE"] = \
                exclusions.get("EX-CONFLICT-QUARANTINE", 0) + 1
        elif key not in scores:
            scores[key] = entry
    raw_only = bounds is None
    if raw_only:
        low = high = None
    else:
        low, high = _exact(bounds[0]), _exact(bounds[1])
        if high <= low:
            raise ValueError("invalid_bounds")

    def normalize(value):
        if raw_only:
            return value
        if not low <= value <= high:
            return None
        return 100 * (value - low) / (high - low)

    target_value = None if target is None else _exact(target)
    if target_value is not None and not 0 <= target_value <= 100:
        raise ValueError("invalid_target")
    pairs, posts = {}, {}
    for member in members:
        pre_entry = scores.get((member, "pre"))
        post_entry = scores.get((member, "post"))
        pre = pre_entry[0] if pre_entry else None
        post = post_entry[0] if post_entry else None
        pre_kind = pre_entry[1] if pre_entry else None
        post_kind = post_entry[1] if post_entry else None
        # AC-313: a raw-only pre and a normalized post are not a
        # comparable pair; the independent valid post is retained.
        incompatible_pair = (
            pre is not None and post is not None
            and pre_kind is not None and post_kind is not None
            and pre_kind != post_kind)
        if incompatible_pair:
            exclusions["EX-PRE-INCOMPATIBLE"] = \
                exclusions.get("EX-PRE-INCOMPATIBLE", 0) + 1
        pre_n = normalize(pre) if pre is not None \
            and not incompatible_pair else None
        post_n = normalize(post) if post is not None \
            and post_kind != "raw" else None
        if post is not None and post_kind == "raw" and not raw_only:
            exclusions["EX-INVALID-VALUE"] = \
                exclusions.get("EX-INVALID-VALUE", 0) + 1
        if pre is not None and pre_n is None:
            exclusions["EX-INVALID-RANGE"] = exclusions.get("EX-INVALID-RANGE", 0) + 1
        if post is not None and post_n is None:
            exclusions["EX-INVALID-RANGE"] = exclusions.get("EX-INVALID-RANGE", 0) + 1
        if pre_n is not None and post_n is not None:
            pairs[member] = post_n - pre_n
        if post_n is not None:
            posts[member] = post_n
        if pre_n is None and post_n is not None and not incompatible_pair:
            exclusions["EX-MISSING-PRE"] = exclusions.get("EX-MISSING-PRE", 0) + 1
        if post_n is None:
            exclusions["EX-MISSING-POST"] = exclusions.get("EX-MISSING-POST", 0) + 1
    E, K = len(members), len(pairs)
    if raw_only:
        status, V, A = "RAW_UNITS_ONLY", 0, 0
        valid_posts = {}
    elif target_value is None:
        status, V, A = "NO_APPROVED_TARGET", 0, 0
        valid_posts = {}
    else:
        status = "OK"
        valid_posts = {m: p for m, p in posts.items()
                       if (applicability or {}).get(m) is True
                       or (universal_applicability
                           and (applicability or {}).get(m) is not False)}
        for member in posts:
            if member not in valid_posts:
                code = ("EX-APPLICABILITY-INVALID"
                        if applicability and applicability.get(member) is False
                        else "EX-APPLICABILITY-MISSING")
                exclusions[code] = exclusions.get(code, 0) + 1
        V = len(valid_posts)
        A = sum(1 for p in valid_posts.values() if p >= target_value)
    sum_delta = sum(pairs.values(), Fraction(0))
    sum_post = sum(valid_posts.values(), Fraction(0))
    sum_gap = (sum((max(Fraction(0), target_value - p)
                    for p in valid_posts.values()), Fraction(0))
               if target_value is not None and not raw_only else Fraction(0))
    return {
        "status": status, "E": E, "K": K, "V": V, "A": A,
        "target": target_value, "bounds": None if raw_only else (low, high),
        "members": tuple(members),
        "sum_delta": sum_delta, "sum_post": sum_post, "sum_gap": sum_gap,
        "improvement_pp": (sum_delta / K if K and not raw_only else None),
        "improvement_raw": (sum_delta / K if K and raw_only else None),
        "pair_coverage_pct": (100 * Fraction(K, E) if E else None),
        "evidence_coverage_pct": (100 * Fraction(V, E) if E and status == "OK" else None),
        "attainment_pct": (100 * Fraction(A, V) if V else None),
        "mean_post_pct": (sum_post / V if V else None),
        "mean_gap_pp": (sum_gap / V if V else None),
        "missing_or_insufficient": E - V,
        "exclusions": exclusions,
    }


def aggregate(results):
    """Sum counts/numerators across disjoint compatible groups (BR-036)."""
    if not results or len({(r["status"], r.get("target"),
                             r.get("bounds")) for r in results}) != 1:
        raise ValueError("INCOMPATIBLE_GROUPS")
    seen = set()
    for result in results:
        overlap = seen & set(result["members"])
        if overlap:
            raise ValueError("EX-OVERLAPPING-GROUPS")
        seen |= set(result["members"])
    E = sum(r["E"] for r in results)
    K = sum(r["K"] for r in results)
    V = sum(r["V"] for r in results)
    A = sum(r["A"] for r in results)
    sum_delta = sum((r["sum_delta"] for r in results), Fraction(0))
    sum_post = sum((r["sum_post"] for r in results), Fraction(0))
    sum_gap = sum((r["sum_gap"] for r in results), Fraction(0))
    status = results[0]["status"]
    return {
        "status": status, "E": E, "K": K, "V": V, "A": A,
        "target": results[0].get("target"),
        "bounds": results[0].get("bounds"),
        "members": tuple(sorted(seen)),
        "sum_delta": sum_delta, "sum_post": sum_post, "sum_gap": sum_gap,
        "improvement_pp": sum_delta / K if K and status in ("OK", "NO_APPROVED_TARGET") else None,
        "improvement_raw": sum_delta / K if K and status == "RAW_UNITS_ONLY" else None,
        "pair_coverage_pct": 100 * Fraction(K, E) if E else None,
        "evidence_coverage_pct": 100 * Fraction(V, E) if E and status == "OK" else None,
        "attainment_pct": 100 * Fraction(A, V) if V else None,
        "mean_post_pct": sum_post / V if V else None,
        "mean_gap_pp": sum_gap / V if V else None,
        "missing_or_insufficient": E - V,
    }


def project(result, *, min_cell=5):
    """M11-facing projection: small cells are withheld, never exact.

    Functional unavailable (None metrics) stays distinct from privacy
    withheld. Counts below the floor and derived exact values are
    replaced by {"state": "withheld"} with no reason or denominator.
    """
    min_cell = max(min_cell, 5)
    out = {"status": result["status"]}
    for key in ("E", "K", "V", "A"):
        out[key] = result[key] if result[key] >= min_cell else {"state": "withheld"}
    for key in ("improvement_pp", "pair_coverage_pct",
                "evidence_coverage_pct", "attainment_pct",
                "mean_post_pct", "mean_gap_pp"):
        value = result.get(key)
        denom = {"improvement_pp": "K", "pair_coverage_pct": "E",
                 "evidence_coverage_pct": "E", "attainment_pct": "V",
                 "mean_post_pct": "V", "mean_gap_pp": "V"}[key]
        if value is None:
            out[key] = {"state": "unavailable"}
        elif (result[denom] < min_cell
              or {"pair_coverage_pct": "K", "evidence_coverage_pct": "V",
                  "attainment_pct": "A"}.get(key)
              and result[{"pair_coverage_pct": "K",
                          "evidence_coverage_pct": "V",
                          "attainment_pct": "A"}[key]] < min_cell):
            out[key] = {"state": "withheld"}
        else:
            out[key] = {"state": "available", "exact": str(value)}
    return out
