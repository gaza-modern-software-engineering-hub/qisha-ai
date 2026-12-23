"""v1.21: objectives, targets, feature profiles, semantic signatures and model routing. Standard library only.

Each objective is a SEPARATE target. A model is bound to exactly one objective/target; it is never reused for another target unless an explicit, documented equivalence
(with its evidence id) is registered by the platform operator. Measurement objectives (skill improvement, engagement analytics) never have a model: their deterministic
measurement is always available, whatever the state of any model."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
for _sub in ("", "../canonical", "../xai", "../skill", "../training"):
    sys.path.insert(0, os.path.normpath(os.path.join(_HERE, _sub)))
import canon_profiles as pf  # noqa: E402
import canon_readiness as rd  # noqa: E402
from q21_base import Refused  # noqa: E402

OBJECTIVES = {
    "WITHDRAWAL_RISK": {"kind": "PREDICTION", "outcome_type": "WITHDRAWAL", "adverse_value": True, "target_id": "qale21-target/withdrawal/1",
                        "definition": "the learner formally withdraws from the course after the prediction time (adverse outcome = positive class)"},
    "NON_COMPLETION_RISK": {"kind": "PREDICTION", "outcome_type": "COMPLETION", "adverse_value": False, "target_id": "qale21-target/non_completion/1",
                            "definition": "the learner does not complete the training course (training completion objective)"},
    "NON_PROGRESSION_RISK": {"kind": "PREDICTION", "outcome_type": "PROGRESSION", "adverse_value": False, "target_id": "qale21-target/non_progression/1",
                             "definition": "the learner does not progress academically (academic progression objective)"},
    "SKILL_IMPROVEMENT": {"kind": "MEASUREMENT", "target_id": None, "definition": "observed paired pre/post skill change; a measurement, never a prediction"},
    "ENGAGEMENT_ANALYTICS": {"kind": "MEASUREMENT", "target_id": None, "definition": "descriptive engagement and participation features; never a prediction"},
}
READINESS_STATES = ("MODEL_UNAVAILABLE", "INSUFFICIENT_DATA", "INSUFFICIENT_MATURE_OUTCOMES", "INCOMPATIBLE_FEATURE_PROFILE", "INCOMPATIBLE_TARGET", "EVALUATION_REQUIRED",
                    "CANDIDATE_AVAILABLE", "MODEL_ELIGIBLE")
META_FEATURES = ("C-COVERAGE-SHARE",)  # a report about the snapshot, never a model input


def objective(name):
    if name not in OBJECTIVES:
        raise Refused("objective_unknown")
    return OBJECTIVES[name]


def prediction_objective(name):
    o = objective(name)
    if o["kind"] != "PREDICTION":
        raise Refused("objective_is_measurement_only")
    return o


def target_route(model_target_id, objective_name, equivalences=None):
    """COMPATIBLE only for the objective's own target, or an operator-registered equivalence {(model_target, objective): evidence_id}. Unresolved semantics never route."""
    want = prediction_objective(objective_name)["target_id"]
    t = rd.TARGETS.get(model_target_id)
    if t is None:
        return {"status": "UNKNOWN_TARGET", "reasons": ["target_not_registered"]}
    if t["semantics"] != "RESOLVED":
        return {"status": "UNRESOLVED_SEMANTICS", "reasons": ["target_semantics_unresolved"]}
    if model_target_id == want:
        return {"status": "COMPATIBLE", "reasons": []}
    ev = (equivalences or {}).get("%s>%s" % (model_target_id, objective_name))
    if ev:
        return {"status": "COMPATIBLE_BY_DOCUMENTED_EQUIVALENCE", "reasons": [], "evidence_id": ev}
    return {"status": "INCOMPATIBLE", "reasons": ["different_target_definition:%s_vs_%s" % (model_target_id, want)]}


def usable_features(domains):
    """Feature ids of the selected domain profiles, minus snapshot meta features."""
    return [f for p in pf.select_profiles(domains) for f in pf.PROFILES[p] if f not in META_FEATURES]


def semantic_signatures(view, as_of=None):
    """What each feature MEANS at this tenant. The common participation feature mixes sources: two tenants whose source mixes differ do not measure the same quantity."""
    if hasattr(view, "_visibility"):
        vis = view._visibility()["entity"]
        present = {e: vis.get(e) is not None and (as_of is None or vis[e] <= as_of) for e in ("engagement_event", "attendance_event")}
    else:
        present = {e: bool(view.records(e, available_at=as_of)) for e in ("engagement_event", "attendance_event")}
    mix = "+".join(k.split("_")[0] for k in sorted(present) if present[k]) or "none"
    sig = {}
    for fid, f in pf.FEATURES.items():
        sig[fid] = "participation_sources=" + mix if fid.startswith("C-PARTICIPATION") else ("modality=" + f["modality"] if "modality" in f else "std")
    return sig


def make_profile(required, optional, dictionary_version, signatures, offset_days, excluded=None):
    return {"required": sorted(required), "optional": sorted(optional), "excluded": excluded or {}, "dictionary_version": dictionary_version,
            "observation_window": {"cutoff_rule": "ENROLMENT_PLUS_OFFSET_DAYS", "offset_days": offset_days, "event_time_at_or_before_cutoff": True, "availability_time_at_or_before_cutoff": True},
            "missing_behaviour": {"required": "ABSTAIN_NO_SCORE", "optional": "MODEL_MISSING_INDICATOR_NOT_ZERO"},
            "semantic_signatures": {f: signatures.get(f, "std") for f in sorted(set(required) | set(optional))}}


def profile_compatibility(profile, availability, signatures):
    """Is a model's feature profile usable at a tenant NOW? Reasons are explicit; nothing is assumed equivalent."""
    why = []
    if profile.get("dictionary_version") != pf.DICTIONARY_VERSION:
        why.append("dictionary_version_differs")
    for f in profile["required"]:
        if availability.get(f, {}).get("status") != "AVAILABLE":
            why.append("required_feature_unavailable:" + f)
    for f, s in profile["semantic_signatures"].items():
        if f in profile["required"] or availability.get(f, {}).get("status") == "AVAILABLE":
            if signatures.get(f, "std") != s:
                why.append("semantic_signature_differs:%s:%s_vs_%s" % (f, s, signatures.get(f, "std")))
    return {"compatible": not why, "reasons": why}


def feature_compatibility_table(tenant_views):
    """For the Institutional_Feature_Compatibility report: per tenant, per feature, AVAILABLE/UNAVAILABLE with reasons and the semantic signature."""
    rows = []
    for tenant, (view, domains) in sorted(tenant_views.items()):
        profiles = pf.select_profiles(domains)
        av = pf.availability(view, profiles)
        sg = semantic_signatures(view)
        for fid, a in sorted(av.items()):
            rows.append({"tenant": tenant, "domains": "+".join(domains), "feature": fid, "profile": a["profile"], "status": a["status"], "reasons": ",".join(a["reasons"]), "signature": sg[fid]})
    return rows
