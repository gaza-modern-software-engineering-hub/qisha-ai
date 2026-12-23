"""v1.17 PROPOSAL (not wired into any pipeline; historical v1.16 semantics are unchanged): what a missing activity row means for one enrollment.
Zero OBSERVED activity is never claimed to be zero engagement. The coverage level is an owner decision, so it has no default."""

POSITIVE = "POSITIVE_OBSERVED_ACTIVITY"
ZERO = "ZERO_OBSERVED_ACTIVITY"
UNCERTAIN = "COVERAGE_UNCERTAIN"
NOT_APPLICABLE = "NOT_APPLICABLE"
UNKNOWN = "UNKNOWN"


def activity_state(eligible, visible_active_days, module_coverage, min_coverage):
    """-> (state, model value). eligible: True / False / None (registration unknown). visible_active_days: days visible by the cutoff, None when the activity
    source is absent. module_coverage: share of the module-presentation's learners with any activity row, None when no coverage statement exists."""
    if eligible is None:
        return UNKNOWN, None
    if not eligible:
        return NOT_APPLICABLE, None
    if visible_active_days is None:
        return UNKNOWN, None
    if visible_active_days < 0:
        raise ValueError("negative_active_days")
    if visible_active_days > 0:
        return POSITIVE, visible_active_days
    if module_coverage is None or module_coverage < min_coverage:
        return UNCERTAIN, None
    return ZERO, 0
