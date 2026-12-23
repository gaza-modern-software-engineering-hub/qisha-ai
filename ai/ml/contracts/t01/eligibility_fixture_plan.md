# Eligibility and day-28 fixture plan (ML-040-A; executed by ML-040-B, author-run)
| Fixture id | Scenario | Expected state |
|---|---|---|
| T01-F01 | registered day -3, active days 1..20, withdraws day 40 | ELIGIBLE_POSITIVE |
| T01-F02 | registered, no withdrawal, coverage to horizon verified | ELIGIBLE_NEGATIVE |
| T01-F03 | withdraws day 10 (verified) | EXCLUDED_WITHDREW_BEFORE_CUTOFF |
| T01-F04 | withdrawal at day 10 reported on day 60 (available_time > cutoff) | older snapshot unchanged; appears in later version only |
| T01-F05 | registration available_time null | UNKNOWN_ELIGIBILITY |
| T01-F06 | follow-up coverage unproven | UNKNOWN_LABEL |
| T01-F07 | activity event with available_time 30 (> cutoff) | excluded from features, snapshot unchanged |
| T01-F08 | grade without publication proof | rejected as feature |
| T01-F09 | final_result / tenant / InterventionReview field | REJECTED_DEFINITION |
| T01-F10 | F-T01-CTX offered as a model input | refused |
| T01-F11 | duplicate registration with new transport id | quarantined (ML-031 rule), no eligibility change |
| T01-F12 | opportunity denominator 0 or unknown | no ratio, typed reason |
| T01-F13 | learner appears in two presentations | not in two partitions |
All fixtures fictional and built inline in `tests/t01/test_t01_target.py` (F01–F13 each map to a named test).
