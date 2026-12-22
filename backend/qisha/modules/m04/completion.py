"""S2-COMPLETE-BL-004 applicability, weights, independent approval."""
from fractions import Fraction
from uuid import UUID


class DefinitionCompletionError(Exception):
    def __init__(self, status, code):
        super().__init__(code); self.status = status; self.code = code


def _err():
    raise DefinitionCompletionError(422, "validation_failed")


def _exact(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        _err()
    try:
        return Fraction(value)
    except Exception:
        _err()


def resolve_applicability(*, assertion=None, universal_rule=None,
                          scope=None, target_version=None):
    """Individual assertion wins; else approved universal rule same scope/target."""
    if not isinstance(scope, str) or not scope or \
            not isinstance(target_version, str) or not target_version:
        return {"applicable": False, "reason": "applicability_unbound"}
    if assertion is not None:
        if not isinstance(assertion, dict):
            _err()
        state = assertion.get("state")
        if state not in {"valid", "missing", "invalid", "not_applicable"}:
            _err()
        if assertion.get("status") != "approved" or \
                assertion.get("scope") != scope or \
                assertion.get("target_version") != target_version:
            return {"applicable": False, "reason": "applicability_scope_mismatch"}
        if state == "valid":
            return {"applicable": True, "reason": None}
        return {"applicable": False, "reason": f"applicability_{state}"}
    if universal_rule is None:
        return {"applicable": False, "reason": "applicability_missing"}
    if not isinstance(universal_rule, dict):
        _err()
    if universal_rule.get("status") != "approved" or \
            not universal_rule.get("version") or \
            universal_rule.get("scope") != scope or \
            universal_rule.get("target_version") != target_version:
        return {"applicable": False, "reason": "applicability_unapproved_rule"}
    return {"applicable": True, "reason": None}


def weighted_skill_score(items, *, coverage_threshold):
    """Exact weighted score; coverage denominator is all mapped weights."""
    if not isinstance(items, list):
        _err()
    threshold = _exact(coverage_threshold)
    if not 0 <= threshold <= 100:
        _err()
    if not items:
        # AC-312: no valid items is insufficient evidence, even at
        # coverage threshold 0; never a zero score or an exception.
        return {"state": "insufficient_evidence",
                "coverage_pct": Fraction(0)}
    total = Fraction(0); valid_w = Fraction(0); weighted = Fraction(0)
    seen = set()
    for item in items:
        if not isinstance(item, dict) or \
                set(item) - {"item_version_id", "weight", "ratio"}:
            _err()
        item_id = item.get("item_version_id")
        if not isinstance(item_id, str) or not item_id or item_id in seen:
            _err()
        seen.add(item_id)
        weight = _exact(item.get("weight"))
        if weight <= 0:
            _err()
        total += weight
        if "ratio" in item and item["ratio"] is not None:
            ratio = _exact(item["ratio"])
            if not 0 <= ratio <= 1:
                _err()
            valid_w += weight
            weighted += weight * ratio
    if total <= 0 or valid_w <= 0:
        return {"state": "insufficient_evidence", "coverage_pct": Fraction(0)}
    coverage = 100 * valid_w / total
    if coverage < threshold:
        return {"state": "insufficient_evidence", "coverage_pct": coverage}
    return {"state": "available", "coverage_pct": coverage,
            "score_pct": 100 * weighted / valid_w}


def _identity(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str) and value.strip():
        try:
            return str(UUID(value.strip()))
        except ValueError:
            return value.strip()
    return None


def independent_approval(*, drafter_id, approver_id, approver_role,
                         step_up):
    drafter = _identity(drafter_id)
    approver = _identity(approver_id)
    if approver_role != "ExpertApprover" or step_up is not True or \
            not drafter or not approver or drafter == approver:
        raise DefinitionCompletionError(403, "forbidden")
    return True


def instrument_claim(instrument):
    if not isinstance(instrument, dict):
        _err()
    kind = instrument.get("measurement_type")
    if kind not in {"knowledge", "observed_performance", "self_report",
                    "satisfaction", "unclassified"}:
        return {"state": "blocked", "reason": "unclassified_instrument"}
    if instrument.get("status") != "approved" or \
            not instrument.get("version"):
        return {"state": "blocked", "reason": "unapproved_instrument"}
    if kind in {"unclassified", "self_report", "satisfaction"}:
        return {"state": "blocked", "reason": "unsupported_claim"}
    return {"state": "available", "measurement_type": kind}
