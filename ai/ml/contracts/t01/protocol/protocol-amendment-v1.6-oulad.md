# T01-R protocol amendment v1.6 — OULAD retrospective portability design
**Status: `PROPOSED_FOR_PRODUCT_OWNER_ADOPTION` — NOT ADOPTED.** Every item below is a recommendation prepared by the ML engineer. It becomes part of the protocol only when the Product Owner records adoption in `planning/decisions/Owner_Decision_Sheet_v1.5.md` (section 3). It amends `contracts/t01/protocol/preregistration.md` (draft) and does not change `OutcomeSpec.md` or the approved feature dictionary v1.1 (a dictionary revision is requested separately, below). Nothing here authorizes data access, ingestion of real data, or training. Code: `pipeline/l2/oulad/season.py` (tests `tests/oulad/test_season_design.py`).

## 1. Scope and claims
- **Dataset:** OULAD (Open University Learning Analytics dataset, Sci Data 2017, doi 10.1038/sdata.2017.171; mirror UCI 349, DOI 10.24432/C5KK69).
- **Mode:** `retrospective_portability` only. The study asks whether the pipeline, features and label definition work on historical records under stated assumptions. It is **not** a prospective study and **not** production-validated prediction. No result may be described as evidence of operational performance, availability or fairness. `validate_protocol` refuses any other `mode`.
- **Target:** formal withdrawal after day 28 and no later than the end of the presentation (OutcomeSpec). Failure, non-completion and low activity are not the target. `final_result` and unpublished grades are never features, filters or substitutes for the label.

## 2. Temporal evaluation design (per season, B and J analysed separately; never pooled)
| Element | Rule |
|---|---|
| Development | the 2013 presentation of the season (e.g. 2013B), all modules pooled within that presentation code |
| Internal development | K learner-group-isolated folds inside 2013 (assignment by a seeded hash of the learner key; a learner is in exactly one fold) used for fitting, selection, calibration and thresholds |
| External temporal holdout | the 2014 presentation of the same season, untouched until the single final evaluation after the protocol lock |
| Learner isolation | learners present in the holdout are purged from development (logged); no learner in two folds |
| Claim limit | **two** independent temporal presentations per season exist. The study never claims three (train/dev/test) independent temporal presentations; the manifest states `independent_temporal_presentations = 2` |
| Rejection | the design is refused (no run, no result) if: support limits are unset or unmet (development, each fold, holdout); learner isolation fails or `id_student` consistency across presentations is unproven; calendar order, label availability or maturity is not established (`check_calendar`, `check_timeline`); a presentation outside the season is supplied |
Support limits (minimum positives and negatives per development, fold and holdout) are set by the Product Owner **before** the lock from aggregate counts only, never from model results (`TO_BE_SET_BY_OWNER`; no number is proposed here).

## 3. Availability (explicit research assumption, not fact)
OULAD documents event dates relative to the presentation start and says nothing about when a record became visible. The study therefore adopts **A0: availability time = event date + lag**, with primary lag 0, recorded as an *assumption* in every result and in the policy hash (`adapter.policy`; default policy assumes nothing and every feature stays unknown). **Predefined sensitivity tests (reporting delays):** the whole pipeline is re-run with availability lags of 7 and 14 days (owner may change the list before the lock), and with the late-withdrawal assumptions `as_known`, `unknown_positive`, `unknown_negative` from `sensitivity_register.tsv`; differences in cohort size, label counts and Average Precision are reported, never hidden. Results are valid only under the stated assumption.

## 4. Features (dictionary v1.1 preserved)
Admitted for this study: `F-T01-ACT-DAYS`, `F-T01-SUBMITTED`. `F-T01-ACT-EXPOSURE` is **excluded** because the documentation records no opportunity days (only planned `week_from/week_to` of materials), so a verified denominator cannot be established; it returns only through an approved dictionary revision. Never inputs: REG-DAY, ACT-OPP, CTX, GRADE, `final_result`, scores, demographics. **Open design point for the owner (decision D6):** `studentVle` only has rows for days with clicks, so "no rows" cannot be proven to mean zero activity; under the current dictionary rule such enrollments get `ACT-DAYS` unknown (a large, informative group). A dictionary revision may define zero activity under an explicit coverage assumption (all registered learners were logged); without it the analysis restricts to enrollments with at least one click and says so.

## 5. Evaluation and selection (as ML-051-A / ML-060-A)
Candidates: prevalence baseline, transparent rule baseline, logistic regression, decision tree, random forest, gradient boosting (only if justified by support and by the earlier candidates). Primary metric Average Precision; secondary precision, recall, F1, ROC-AUC (where estimable), confusion matrix, Brier score and calibration curve. Model, calibration and threshold are chosen on the validation folds of 2013 only; the 2014 holdout is scored once after the lock; uncertainty is learner-clustered; non-estimable quantities are reported as such. No threshold or achieved value is stated in this document.

## 6. Lock
The lock binds: protocol (including mode, season, features, support limits, availability policy hash), the design manifest, the holdout membership hash, the input binding, the calendar and the timeline (`season.lock`, `season.verify_lock`). Any change after the lock invalidates it; placeholders are refused.
