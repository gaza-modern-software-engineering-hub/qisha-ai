# T01-R OutcomeSpec (ML-040-A, proposed, NOT AUTHORIZED, protocol not locked)
Scope: D07 OULAD only, L1_RESEARCH. ACCESS IT and D08 are separate descriptive candidates and are outside this spec; no label, scale or population is merged.

**Unit:** one enrollment = learner × module × presentation. **Cutoff:** end of day 28 of that enrollment's own presentation on a verified presentation clock. **Horizon:** end of the same presentation. **Target (positive):** a formal withdrawal event with verified event_time after the cutoff and on or before the horizon end. Failure, non-completion, low participation or low skill are NOT the target. `final_result` is never a feature, cohort filter or substitute for the target.

## Eligibility before label (as-of cutoff)
An enrollment is **eligible** only if: a registration event exists with verified event_time and available_time at or before the cutoff; no formal withdrawal with verified times at or before the cutoff; the presentation clock, start day and follow-up coverage to the horizon are verified.
| State | Condition | Role |
|---|---|---|
| ELIGIBLE_POSITIVE | eligible, verified withdrawal in (cutoff, horizon] | label 1 |
| ELIGIBLE_NEGATIVE | eligible, verified follow-up coverage to horizon, no withdrawal | label 0 |
| EXCLUDED_WITHDREW_BEFORE_CUTOFF | verified withdrawal ≤ cutoff | not in cohort (negative-before-cutoff) |
| UNKNOWN_ELIGIBILITY | registration or withdrawal time/availability unverified, or clock/coverage unproven | abstain; never defaulted to eligible or to a label |
| UNKNOWN_LABEL | eligible but follow-up coverage to horizon unproven | excluded from labelled set, recorded as unknown |
| REJECTED_DEFINITION | product tenant, roster or InterventionReview field present (L1), or a different target definition | refused |
A withdrawal that occurred before the cutoff but is reported after it never rewrites an older snapshot (it appears only in a later as-of version). A late valid event is recorded in a later version.

## Time-safe candidate features (dictionary v1.1, pin `cca87aca…9b267`)
Admitted, conditional: F-T01-ACT-DAYS, F-T01-ACT-EXPOSURE (ratio only with positive proven opportunity denominator), F-T01-SUBMITTED (actual verified submission events; due dates are not submissions). Never features: F-T01-REG-DAY (eligibility), F-T01-ACT-OPP (denominator), F-T01-CTX (diagnostics/split). Excluded: F-T01-GRADE (no publication proof). Every feature needs verified event_time **and** available_time ≤ cutoff; unknown stays unknown or abstains; zero only with verified opportunity and coverage.

## Leakage prevention (checklist, each maps to a planned fixture)
Label table separate from features; no post-cutoff event, grade, `final_result` or whole-presentation total; no click counts as days; no missing-indicator carrying later-time information; fitted transforms only inside the training fold; learner never in two partitions, newest presentation held out; duplicate grain or new transport ID never adds an event; no tenant/roster/intervention fields; NLP outside the allowlist.

## v1.4 amendment (ML-040-B, implemented `ml-040-b/2`; still NOT AUTHORIZED for research, protocol not locked)
**Four separate stages** (`pipeline/l2/t01/t01_target.py`): (1) `eligibility_at(as_of)` uses only events whose verified `available_time <= as_of`; (2) `features_at_cutoff` uses only events known at the cutoff and ignores withdrawals entirely; (3) `label_state(as_of)` is the future label; (4) `label_maturity` requires the horizon to have passed **and** the actual `label_available_day` (context field) to be reached — otherwise the label is unavailable, never defaulted.
**Snapshot rules:** an event with unknown/late availability never changes an earlier as-of snapshot; a late conflicting registration never rewrites a frozen cohort (it appears only in a later version); a late or unverified withdrawal never contaminates cutoff features; inconsistent events (duplicate grain with different content, time order, unknown type/keys, bool as number) are rejected by strict `validate_input`.
**Opportunity and coverage:** an opportunity `value` counts as a day only if it is a positive integer; 0 or None never forms a denominator; coverage flags must be True before ACT-DAYS or SUBMITTED may be non-None; unverified coverage stays unknown, never zero. **Taint:** a (enrollment, event_type) pair quarantined by ML-031-B (taint file) makes the affected feature unknown rather than a silent zero.
**Context** is a closed key set (adds `label_available_day`); no `final_result`, grade, tenant or roster key is accepted anywhere.

## v1.5 amendment (ml-040-b/3; integration)
**Versioned source grains.** Events of one source grain are versions ordered by their verified `available_time`. At an as-of day only the newest version available by then is in force (`as_of_view`); a late correction is invisible before its availability day and never rewrites a snapshot built earlier. Two versions with the same availability day and different content remain a conflict (quarantined by ML-031-B). The cohort is always frozen at the cutoff: an enrollment whose registration was first corrected after the cutoff stays in the cutoff cohort and appears in the label table as `ELIGIBILITY_RETRACTED_LATE_EVENT`.
**Taint end to end.** The taint file from ML-031-B is bound into the input binding (`taint_sha256`), is required to build snapshots and labels, and makes affected features and labels unknown (never zero) in every downstream table.
**Label maturity.** Each label is decided from knowledge at `max(horizon_day, label_available_day)`; a withdrawal first reported after that day is listed in `late_corrections` (applied=false), never written into the frozen label. The actual per-row `label_available_day` is bound into the partition hash and drives the fit/lock/evaluation timeline.

## v1.6 amendment (ml-040-b/4; ml-031-b/4; ml-032-b/4)
**Maturity applies to every label.** A positive label is as invisible as a negative one before the horizon has passed and the proven `label_available_day` has been reached; before that both are `UNKNOWN_LABEL` (`label_not_yet_observable` / `label_not_yet_available` / `label_availability_unproven`).
**Versioned label evidence.** Labels are built only from source evidence explicitly linked to one snapshot (`label_evidence`): sequence 0 is the evidence the snapshot was built from (all hashes must match); a later release is sequence n+1, names its parent and a new source version. Later evidence never changes frozen labels: differences are listed in `late_corrections`; relabeling needs an explicit request plus an authorization bound to the snapshot, the base labels and the new evidence.
**Registration versions.** Versions of the registration grain with different available_time are kept by ingestion (a different grain is still a conflict); the cohort stays frozen at the cutoff.
