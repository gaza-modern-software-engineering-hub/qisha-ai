"""v1.20: target compatibility, model eligibility, QALE strategy availability and domain-shift indicators. Standard library only.

This module decides whether a prediction may be offered. It never produces a prediction and never activates a model. With the evidence of v1.20 every research model is ineligible,
and the answer says why. Thresholds that are an owner's business (minimum labelled rows and so on) are inputs, never defaults invented here."""
import math

STRATEGIES = ("B_INSTITUTION_ONLY", "A_PUBLIC_BASELINE_TRANSFER", "D_RECALIBRATED_PUBLIC_BASELINE", "C_PUBLIC_PLUS_INSTITUTION")  # names and order of pipeline/l2/adaptive/strategy.py

TARGETS = {
    "T01_WITHDRAWAL_AFTER_DAY28": {"semantics": "RESOLVED", "grain": "learner-course-presentation", "note": "formal withdrawal after day 28 of a presentation (OULAD definition)"},
    "UPV_INSTITUTIONAL_DROPOUT": {"semantics": "UNRESOLVED", "grain": "learner-year", "note": "label values A and B are not documented; polarity unknown; CONDITIONAL_TARGET_SEMANTICS"},
    "UCI697_ACADEMIC_PROGRESSION": {"semantics": "RESOLVED", "grain": "learner (one record)", "note": "dropout versus graduate at the end of the normal duration; enrolled = outcome pending"},
    "SKILL_GAIN_PAIRED": {"semantics": "RESOLVED", "grain": "learner-skill-instrument", "note": "post minus pre on one instrument; a measurement, not a prediction"},
    # v1.21: institution-level QALE targets (defined on the canonical outcome_event; the adverse outcome is the positive class)
    "qale21-target/withdrawal/1": {"semantics": "RESOLVED", "grain": "learner-course", "note": "outcome_event WITHDRAWAL true, matured, after the prediction time"},
    "qale21-target/non_completion/1": {"semantics": "RESOLVED", "grain": "learner-course", "note": "outcome_event COMPLETION false, matured, after the prediction time"},
    "qale21-target/non_progression/1": {"semantics": "RESOLVED", "grain": "learner-course", "note": "outcome_event PROGRESSION false, matured, after the prediction time"},
}


def target_compatibility(source_target, requested_target):
    s, r = TARGETS.get(source_target), TARGETS.get(requested_target)
    if s is None or r is None:
        return {"status": "UNKNOWN_TARGET", "reasons": ["target_not_registered"]}
    if s["semantics"] != "RESOLVED":
        return {"status": "UNRESOLVED_SEMANTICS", "reasons": ["source_target_semantics_unresolved"]}
    if source_target != requested_target:
        return {"status": "INCOMPATIBLE", "reasons": ["different_target_definition", "different_grain" if s["grain"] != r["grain"] else "same_grain_different_event"]}
    return {"status": "COMPATIBLE", "reasons": []}


ALLOWED_REGISTRY_STATES = ("CANDIDATE", "RESEARCH_ONLY")  # an explicit allow-list: any other value, including a typo or an absent field, is refused


def model_eligibility(card, requested_target, availability):
    """card: model_id, version, target_id, semantics_status, evaluation (NONE, DEVELOPMENT_ONLY, EXTERNAL_VALIDATION, INSTITUTION_HOLDOUT), calibration_evidence (bool),
    rights_cleared (bool), feature_ids (list), registry_state. availability: {feature_id: {"status": AVAILABLE|UNAVAILABLE}} for the institution."""
    reasons = []
    required_keys = ("model_id", "version", "target_id", "semantics_status", "evaluation", "calibration_evidence", "rights_cleared", "feature_ids", "registry_state")
    absent = [k for k in required_keys if k not in card]
    if absent:
        reasons.append("model_card_incomplete:" + ",".join(absent))
    if not card.get("feature_ids"):
        reasons.append("model_card_lists_no_features")
    if card.get("registry_state") not in ALLOWED_REGISTRY_STATES:
        reasons.append("registry_state_not_allowed:%s" % card.get("registry_state"))
    tc = target_compatibility(card.get("target_id"), requested_target)
    if tc["status"] != "COMPATIBLE":
        reasons.append("target:" + tc["status"])
    if card.get("semantics_status") != "RESOLVED":
        reasons.append("semantics_unresolved")
    if card.get("evaluation") not in ("EXTERNAL_VALIDATION", "INSTITUTION_HOLDOUT"):
        reasons.append("evaluation_not_independent:%s" % card.get("evaluation"))
    if not card.get("calibration_evidence"):
        reasons.append("no_calibration_evidence")
    if not card.get("rights_cleared"):
        reasons.append("rights_not_cleared")
    missing = [f for f in card.get("feature_ids", []) if availability.get(f, {}).get("status") != "AVAILABLE"]
    if missing:
        reasons.append("features_unavailable:" + ",".join(sorted(missing)))
    if "semantics_unresolved" in reasons or tc["status"] == "UNRESOLVED_SEMANTICS":
        state = "UNRESOLVED_SEMANTICS"
    elif reasons:
        state = "RESEARCH_ONLY" if card.get("evaluation") == "DEVELOPMENT_ONLY" and not missing and not absent and card.get("registry_state") in ALLOWED_REGISTRY_STATES else "MODEL_UNAVAILABLE"
    else:
        state = "ELIGIBLE"
    return {"eligible": not reasons, "state": state, "reasons": reasons, "never_activated_automatically": True}


def strategy_availability(baselines, tenant_outcomes, policy, institution_availability, requested_target, pooling_equivalence_documented=False):
    """baselines: list of model cards. tenant_outcomes: {"matured": n, "positives": n, "negatives": n}. policy: owner-supplied {"min_labelled", "min_positives", "min_negatives"} or None.
    Returns per strategy AVAILABLE or UNAVAILABLE with reasons, plus cold start when nothing is available."""
    eligible = [b for b in baselines if model_eligibility(b, requested_target, institution_availability)["eligible"]]
    out = {}
    enough, why = False, []
    if not policy:
        why.append("owner_support_limits_not_supplied")
    else:
        n, p, q = tenant_outcomes.get("matured", 0), tenant_outcomes.get("positives", 0), tenant_outcomes.get("negatives", 0)
        enough = n >= policy["min_labelled"] and p >= policy["min_positives"] and q >= policy["min_negatives"]
        if not enough:
            why.append("insufficient_matured_outcomes")
    out["B_INSTITUTION_ONLY"] = {"available": enough, "reasons": why}
    out["A_PUBLIC_BASELINE_TRANSFER"] = {"available": bool(eligible), "reasons": [] if eligible else ["no_eligible_public_baseline"]}
    out["D_RECALIBRATED_PUBLIC_BASELINE"] = {"available": bool(eligible) and enough, "reasons": ([] if eligible else ["no_eligible_public_baseline"]) + ([] if enough else ["insufficient_calibration_data"])}
    c_reasons = ([] if eligible else ["no_eligible_public_baseline"]) + ([] if enough else ["insufficient_institution_rows"]) + ([] if pooling_equivalence_documented else ["pooling_equivalence_not_documented"])
    out["C_PUBLIC_PLUS_INSTITUTION"] = {"available": not c_reasons, "reasons": c_reasons}
    out["cold_start"] = not any(v["available"] for k, v in out.items() if k in STRATEGIES)
    out["cold_start_behaviour"] = "deterministic measurement only; no prediction; no explanation" if out["cold_start"] else None
    out["cross_tenant_learning"] = False
    out["automatic_activation"] = False
    return out


def psi(reference, current, bins=10, eps=1e-4):
    """Population stability index of `current` against quantile bins of `reference`. None when either side is too small or constant. An indicator of distribution change, not of lost performance."""
    ref = sorted(v for v in reference if v is not None)
    cur = [v for v in current if v is not None]
    if len(ref) < 20 or len(cur) < 20 or ref[0] == ref[-1]:
        return None
    edges = sorted({ref[min(len(ref) - 1, int(len(ref) * i / bins))] for i in range(1, bins)})
    def share(vals):
        counts = [0] * (len(edges) + 1)
        for v in vals:
            k = 0
            while k < len(edges) and v > edges[k]:
                k += 1
            counts[k] += 1
        return [c / len(vals) + eps for c in counts]
    a, b = share(ref), share(cur)
    return sum((y - x) * math.log(y / x) for x, y in zip(a, b))


def shift_indicators(reference_features, current_features, reference_prevalence=None, current_prevalence=None):
    out = {"features": {}, "note": "indicators of change in the data; performance change needs outcome evidence"}
    for name in sorted(set(reference_features) & set(current_features)):
        out["features"][name] = {"psi": psi(reference_features[name], current_features[name]), "missing_share_reference": sum(v is None for v in reference_features[name]) / max(1, len(reference_features[name])),
                                 "missing_share_current": sum(v is None for v in current_features[name]) / max(1, len(current_features[name]))}
    if reference_prevalence is not None and current_prevalence is not None:
        out["prevalence_change"] = current_prevalence - reference_prevalence
    return out
