"""Weighted skill score and coverage (FR-112, BR-031, BR-032), engine S1-BL-026/4.

Self-contained so that a change to the total-score engine cannot alter a stored
weighted run. Paired change for a weighted skill has no approved definition, so
K and every value derived from it stay unavailable (None, never zero).
"""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from json import loads
from re import fullmatch

_ROW_FIELDS = {
    "member", "occasion", "item", "ratio", "assessed_at", "attempt_seq", "status",
    "source_record_id", "row_locator",
}
_DECIMAL = r"[0-9]+(?:\.[0-9]+)?"


def _approved_map(content):
    """Return weights and threshold, or None when the content cannot support a score."""
    if type(content) is not str:
        raise TypeError("canonical_skill_map_required")
    body = loads(content, parse_float=str)
    if type(body) is not dict:
        return None
    items, threshold = body.get("items"), body.get("coverage_threshold")
    if (type(items) is not list or not 1 <= len(items) <= 500
            or type(threshold) not in (int, str) or len(str(threshold)) > 40
            or not fullmatch(_DECIMAL, str(threshold))
            or not 0 <= Decimal(str(threshold)) <= 100):
        return None
    weights = {}
    for entry in items:
        if type(entry) is not dict or set(entry) != {"item_version_id", "weight"}:
            return None
        item, weight = entry["item_version_id"], entry["weight"]
        if (type(item) is not str or not item or item in weights
                or type(weight) is not str or len(weight) > 40
                or not fullmatch(_DECIMAL, weight) or not 0 < Decimal(weight) <= 10**12):
            return None
        weights[item] = Fraction(weight)
    return weights, Fraction(str(threshold))


def _ratio(value):
    if value is None:
        return None
    if type(value) not in (int, Fraction):
        raise TypeError("exact value required")
    value = Fraction(value)
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > 128:
        raise ValueError("exact_value_out_of_bounds")
    return value


def _score(ratios, weights, threshold, target):
    """Score one attempt. A missing item stays in the coverage denominator."""
    valid = {item: ratio for item, ratio in ratios.items() if ratio is not None}
    # One out-of-range ratio voids the member's evidence (frozen W03 reference).
    if any(not 0 <= ratio <= 1 for ratio in valid.values()):
        valid = {}
    valid_weight = sum((weights[item] for item in valid), Fraction(0))
    coverage = 100 * valid_weight / sum(weights.values())
    if not valid_weight or coverage < threshold:
        return _insufficient(coverage)
    score = 100 * sum(weights[item] * ratio for item, ratio in valid.items()) / valid_weight
    return {"status": "OK", "coverage_pct": coverage, "score": score,
            "gap_pp": max(Fraction(0), target - score), "attained": score >= target}


def _insufficient(coverage=None):
    return {"status": "INSUFFICIENT_EVIDENCE", "coverage_pct": coverage,
            "score": None, "gap_pp": None, "attained": None}


def compute(*, eligible, observations, skill_map, target=None, applicability=None,
            universal_applicability=False, policy_approved_at=None):
    """Calculate one skill in one scope from exact item ratios in [0, 1].

    The caller supplies the digest-checked content of the approved map and rows
    limited to the items it maps. Supplying a policy approval timestamp attests
    an approved first_valid policy.
    """
    members = tuple(sorted(set(eligible)))
    member_set = set(members)
    approved = _approved_map(skill_map)
    if target is not None:
        if type(target) not in (int, str, Fraction):
            raise TypeError("exact value required")
        target = Fraction(target)
        if not 0 <= target <= 100:
            raise ValueError("invalid_target")
    if policy_approved_at is not None and (
            not isinstance(policy_approved_at, datetime)
            or policy_approved_at.utcoffset() is None):
        raise ValueError("invalid_policy_approval_time")

    exclusions = Counter()
    recorded = {}
    attempts = defaultdict(set)
    first_result = None
    for row in observations:
        if set(row) - _ROW_FIELDS:
            raise ValueError("unauthorized_item_fields")
        member, occasion = row.get("member"), row.get("occasion")
        if member not in member_set:
            exclusions["EX-NOT-ELIGIBLE"] += 1
            continue
        if row.get("status") != "accepted" or occasion not in ("pre", "post"):
            continue
        item, ratio = row.get("item"), _ratio(row.get("ratio"))
        when, seq = row.get("assessed_at"), row.get("attempt_seq", 1)
        if ((when is not None and (not isinstance(when, datetime) or when.utcoffset() is None))
                or type(seq) is not int or not 1 <= seq <= 2**31 - 1):
            raise ValueError("invalid_attempt")
        if approved is not None and item not in approved[0]:
            raise ValueError("unmapped_item")
        if ratio is not None and when is not None and (first_result is None or when < first_result):
            first_result = when
        if recorded.setdefault((member, occasion, seq, item), (ratio, when)) != (ratio, when):
            raise ValueError("conflicting_item_evidence")
        if occasion == "post" and ratio is not None:
            attempts[member].add(seq)

    policy_effective = (policy_approved_at is not None and first_result is not None
                        and policy_approved_at < first_result)
    applicability = applicability if applicability is not None else {}
    if approved is None:
        status = "NO_APPROVED_MAPPING"
    else:
        status = "NO_APPROVED_TARGET" if target is None else "OK"
    if target is None:
        exclusions["EX-NO-TARGET"] += 1

    member_scores = {}
    for member in members if approved is not None else ():
        member_scores[member] = _insufficient()
        if target is None:
            continue
        if applicability.get(member, universal_applicability) is not True:
            exclusions["EX-APPLICABILITY-INVALID" if member in applicability
                       else "EX-APPLICABILITY-MISSING"] += 1
            continue
        seqs = attempts.get(member, set())
        if len(seqs) > 1:
            if policy_effective:
                # No source says when a partly answered attempt is the first valid one.
                raise ValueError("item_attempt_selection_undefined")
            exclusions["EX-NO-POLICY-MULTI-ATTEMPT"] += 1
            continue
        ratios = {item: recorded[member, "post", seq, item][0]
                  for seq in seqs for item in approved[0]
                  if (member, "post", seq, item) in recorded}
        member_scores[member] = _score(ratios, *approved, target)
        if member_scores[member]["status"] != "OK":
            exclusions["EX-SKILL-COVERAGE"] += 1

    scored = [entry for entry in member_scores.values() if entry["status"] == "OK"]
    E, V, A = len(members), len(scored), sum(entry["attained"] for entry in scored)
    sum_post = sum((entry["score"] for entry in scored), Fraction(0))
    sum_gap = sum((entry["gap_pp"] for entry in scored), Fraction(0))
    return {
        # No compatibility signature: combining weighted results is not defined.
        "status": status, "members": members, "compatibility": None, "target": target,
        "bounds": None, "raw_unit": None,
        "E": E, "K": None, "V": V, "A": A,
        "sum_delta": None, "sum_post": sum_post, "sum_gap": sum_gap,
        "exclusions": dict(sorted(exclusions.items())), "member_scores": member_scores,
        "improvement_pp": None, "improvement_raw": None, "pair_coverage_pct": None,
        "evidence_coverage_pct": Fraction(100 * V, E) if E else None,
        "attainment_pct": Fraction(100 * A, V) if V else None,
        "mean_post_pct": sum_post / V if V else None,
        "mean_gap_pp": sum_gap / V if V else None,
        "missing_or_insufficient": E - V,
    }
