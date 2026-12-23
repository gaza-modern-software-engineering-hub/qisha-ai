"""v1.20: integration-facing prediction response. Standard library only.

A score exists only when the model is eligible and the learner's required features are present. Otherwise the response says why and carries no score and no explanation.
Research answers are marked RESEARCH_ONLY and are not for production display."""
import math

import explain as xp

SCHEMA = "qisha-prediction-response/1"


def prediction_response(model_card, eligibility, learner_features, dictionary_version, score=None, factors=None, method="linear_shapley", provenance=None):
    """model_card: model_id, version, feature_ids. eligibility: result of model_eligibility. learner_features: {feature_id: {"value","state"}}."""
    required = model_card.get("feature_ids", [])
    missing = [f for f in required if learner_features.get(f, {}).get("state") not in ("OBSERVED", "OBSERVED_ZERO")]
    availability = {f: learner_features.get(f, {}).get("state", "UNAVAILABLE") for f in required}
    base = {"schema": SCHEMA, "model_version": "%s@%s" % (model_card["model_id"], model_card["version"]), "dictionary_version": dictionary_version, "feature_availability": availability,
            "provenance": provenance or {}, "limitations": ["research evidence is exploratory and development-only", "an explanation describes the model, not a cause"]}
    consistent = eligibility.get("eligible") is True and eligibility.get("state") == "ELIGIBLE" and not eligibility.get("reasons")
    if not consistent:
        # fail closed: anything other than a fully consistent "eligible" answer (state ELIGIBLE, no reasons) is treated as not eligible
        state = eligibility.get("state", "MODEL_UNAVAILABLE") if eligibility.get("eligible") is not True else "MODEL_UNAVAILABLE"
        return dict(base, model_available=False, model_state=state, score=None, abstention_reason="model_not_eligible", reasons=list(eligibility.get("reasons", [])) or ["eligibility_answer_inconsistent"],
                    explanation=xp.explanation_response(state, None, dictionary_version, provenance=provenance))
    if missing:
        return dict(base, model_available=True, model_state="ELIGIBLE", score=None, abstention_reason="required_features_missing:" + ",".join(sorted(missing)), reasons=[],
                    explanation=xp.explanation_response("ELIGIBLE", None, dictionary_version, provenance=provenance))
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0.0 <= score <= 1.0:
        reason = "score_not_supplied" if score is None else "score_not_a_probability"
        return dict(base, model_available=True, model_state="ELIGIBLE", score=None, abstention_reason=reason, reasons=[],
                    explanation=xp.explanation_response("ELIGIBLE", None, dictionary_version, provenance=provenance))
    return dict(base, model_available=True, model_state="ELIGIBLE", score=score, abstention_reason=None, reasons=[],
                explanation=xp.explanation_response("ELIGIBLE", score, dictionary_version, method, factors, availability, provenance=provenance))
