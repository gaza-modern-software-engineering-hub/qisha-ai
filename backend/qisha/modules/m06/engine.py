"""Exact measurement over a frozen roster and resolved comparable inputs."""
from collections import Counter, defaultdict
from datetime import datetime
from fractions import Fraction
from re import fullmatch

from .completion import attainment, coverage

_MAX_VALUE = 10**6
_MAX_COMPONENT_BITS = (10**32).bit_length()
# Escaped so that a wrong code page cannot corrupt it again.
_ARABIC_DECIMAL = "\u066b"


def _exact(value, *, separator="."):
    if type(value) is str:
        if len(value) > 32 or separator not in (".", ",", _ARABIC_DECIMAL):
            raise ValueError("invalid_exact_decimal")
        # The import boundary already checks digit script and declared separator.
        if not fullmatch(r"[+-]?\d+(?:[.,\u066b]\d+)?", value):
            raise ValueError("invalid_exact_decimal")
        if any(mark in value and mark not in (separator, _ARABIC_DECIMAL) for mark in ".,"):
            raise ValueError("invalid_exact_decimal")
        value = Fraction(value.replace(separator, ".").replace(_ARABIC_DECIMAL, "."))
    elif type(value) is int:
        if abs(value) > _MAX_VALUE:
            raise ValueError("exact_value_out_of_bounds")
        value = Fraction(value)
    elif type(value) is not Fraction:
        raise TypeError("exact value required")
    if (value.numerator.bit_length() > _MAX_COMPONENT_BITS
            or value.denominator.bit_length() > _MAX_COMPONENT_BITS
            or abs(value) > _MAX_VALUE):
        raise ValueError("exact_value_out_of_bounds")
    return value


def _select(attempts, policy_approved_at, exclusions):
    if not attempts:
        return None
    if len(attempts) > 1 and (policy_approved_at is None
                              or any(when is None for when, _ in attempts)):
        exclusions["EX-NO-POLICY-MULTI-ATTEMPT"] += 1
        return None
    first = attempts[min(attempts)]
    if len(first) != 1:
        exclusions["EX-ATTEMPT-TIE-SUSPENDED"] += 1
        return None
    return next(iter(first))


def compute(*, eligible, observations, target=None, bounds=("0", "100"),
            applicability=None, universal_applicability=False,
            policy_approved_at=None, compatibility=None, raw_unit=None):
    """Calculate a single scope from trusted roster and approved definition inputs.

    Attempt timestamps are aware datetimes. Supplying a policy approval timestamp
    attests that the approved, applicable policy uses first_valid.
    """
    members = tuple(sorted(set(eligible)))
    member_set = set(members)
    raw_only = bounds is None
    if not raw_only:
        low, high = map(_exact, bounds)
        if high <= low:
            raise ValueError("invalid_bounds")
        bounds = low, high
    target = None if target is None else _exact(target)
    if target is not None and not 0 <= target <= 100:
        raise ValueError("invalid_target")
    if raw_only:
        if not isinstance(raw_unit, str) or not raw_unit.strip():
            raise ValueError("raw_unit_required")
        target = None
    elif raw_unit is not None:
        raise ValueError("unexpected_raw_unit")
    if policy_approved_at is not None and (
            not isinstance(policy_approved_at, datetime)
            or policy_approved_at.utcoffset() is None):
        raise ValueError("invalid_policy_approval_time")

    exclusions = Counter()
    first_result = None
    raw_pre = set()
    attempts = defaultdict(lambda: defaultdict(set))
    for obs in observations:
        member, occasion = obs.get("member"), obs.get("occasion")
        if member not in member_set:
            exclusions["EX-NOT-ELIGIBLE"] += 1
            continue
        if obs.get("status") != "accepted" or occasion not in ("pre", "post"):
            continue
        if obs.get("score") is None:
            continue
        value = _exact(obs["score"], separator=obs.get("separator", "."))
        kind = obs.get("value_kind")
        if kind not in (None, "raw", "normalized"):
            raise ValueError("invalid_value_kind")
        if not raw_only and kind == "raw":
            if occasion == "pre":
                raw_pre.add(member)
                exclusions["EX-PRE-INCOMPATIBLE"] += 1
            else:
                exclusions["EX-NO-BOUNDS"] += 1
            continue
        if raw_only and kind == "normalized":
            exclusions["EX-PRE-INCOMPATIBLE" if occasion == "pre"
                       else "EX-POST-VERSION-MISMATCH"] += 1
            continue
        when, seq = obs.get("assessed_at"), obs.get("attempt_seq", 1)
        if ((when is not None and (not isinstance(when, datetime) or when.utcoffset() is None))
                or type(seq) is not int or not 1 <= seq <= 2**31 - 1):
            raise ValueError("invalid_attempt")
        if when is not None and (first_result is None or when < first_result):
            first_result = when
        if not raw_only and not (0 <= value <= 100 if kind == "normalized" else low <= value <= high):
            exclusions["EX-INVALID-RANGE"] += 1
            continue
        normalized = value if raw_only or kind == "normalized" else 100 * (value - low) / (high - low)
        attempts[member, occasion][when, seq].add(normalized)

    if first_result is None or (policy_approved_at is not None
                                and policy_approved_at >= first_result):
        policy_approved_at = None
    pairs, posts = [], []
    applicability = applicability if applicability is not None else {}
    for member in members:
        pre = _select(attempts.get((member, "pre")), policy_approved_at, exclusions)
        post = _select(attempts.get((member, "post")), policy_approved_at, exclusions)
        if post is None:
            if (member, "post") not in attempts:
                exclusions["EX-MISSING-POST"] += 1
            continue
        if pre is not None:
            pairs.append(post - pre)
        elif member not in raw_pre and (member, "pre") not in attempts:
            exclusions["EX-MISSING-PRE"] += 1
        if target is not None:
            valid = applicability.get(member, universal_applicability)
            if valid is True:
                posts.append(post)
            else:
                code = ("EX-APPLICABILITY-INVALID" if member in applicability
                        else "EX-APPLICABILITY-MISSING")
                exclusions[code] += 1

    if raw_only:
        status = "RAW_UNITS_ONLY"
    else:
        status = "NO_APPROVED_TARGET" if target is None else "OK"
    return _metrics(
        status=status, members=members, compatibility=compatibility,
        target=target, bounds=bounds, raw_unit=raw_unit, E=len(members), K=len(pairs), V=len(posts),
        A=sum(attainment(post, target)["met"] for post in posts),
        sum_delta=sum(pairs, Fraction(0)), sum_post=sum(posts, Fraction(0)),
        sum_gap=sum((max(0, target - post) for post in posts), Fraction(0)),
        exclusions=dict(sorted(exclusions.items())),
    )


def _metrics(**result):
    E, K, V, A = (result[key] for key in ("E", "K", "V", "A"))
    raw = result["status"] == "RAW_UNITS_ONLY"
    delta = result["sum_delta"] / K if K else None
    return {
        **result,
        "improvement_pp": delta if not raw else None,
        "improvement_raw": delta if raw else None,
        "pair_coverage_pct": 100 * coverage(E, K).get("value") if E else None,
        "evidence_coverage_pct": 100 * coverage(E, V).get("value") if E and not raw else None,
        "attainment_pct": 100 * coverage(V, A).get("value") if V else None,
        "mean_post_pct": result["sum_post"] / V if V else None,
        "mean_gap_pp": result["sum_gap"] / V if V else None,
        "missing_or_insufficient": None if raw else E - V,
    }


def aggregate(results):
    """Combine disjoint, definition-compatible results from authorized scopes."""
    results = tuple(results)
    keys = ("status", "target", "bounds", "raw_unit", "compatibility")
    signatures = {tuple(result[key] for key in keys) for result in results}
    if len(signatures) != 1 or results[0]["compatibility"] is None:
        raise ValueError("INCOMPATIBLE_GROUPS")
    seen = set()
    exclusions = Counter()
    for result in results:
        if not seen.isdisjoint(result["members"]):
            raise ValueError("EX-OVERLAPPING-GROUPS")
        seen.update(result["members"])
        exclusions.update(result["exclusions"])
    return _metrics(
        **dict(zip(keys, next(iter(signatures)))),
        members=tuple(sorted(seen)), exclusions=dict(sorted(exclusions.items())),
        **{key: sum(result[key] for result in results)
           for key in ("E", "K", "V", "A", "sum_delta", "sum_post", "sum_gap")},
    )


def _hidden_count_cells(result, min_cell):
    if type(min_cell) is not int or min_cell < 5:
        raise ValueError("floor_below_5_refused")
    hidden = {key for key in ("E", "K", "V", "A") if result[key] < min_cell}
    for parent, child in (("E", "K"), ("E", "V"), ("V", "A")):
        if result[parent] - result[child] < min_cell or parent in hidden:
            hidden.add(child)
    return hidden


def project(result, *, min_cell=5):
    """Apply the local cell floor to fixed slots before any release proof."""
    hidden = _hidden_count_cells(result, min_cell)
    withheld = {"state": "withheld"}
    out = {key: withheld.copy() if key in hidden else result[key]
           for key in ("E", "K", "V", "A")}
    populations = {
        "improvement_pp": ("K",), "improvement_raw": ("K",),
        "pair_coverage_pct": ("K", "E"), "evidence_coverage_pct": ("V", "E"),
        "attainment_pct": ("A", "V"), "mean_post_pct": ("V",), "mean_gap_pp": ("V",),
    }
    for key, required in populations.items():
        value = result[key]
        if value is None:
            out[key] = {"state": "unavailable"}
        elif hidden.intersection(required):
            out[key] = withheld.copy()
        else:
            out[key] = {"state": "available", "exact": str(value)}
    return out
