# T01-R preregistration draft (ML-050-A) — NOT LOCKED, NOT AUTHORIZED FOR RESEARCH EXECUTION
Dictionary v1.1 pin: `contracts/feature-dictionary.tsv`; OutcomeSpec: `contracts/t01/OutcomeSpec.md`. Mode: exactly one of `prospective` / `retrospective_portability` — **chosen by owner before lock** (never both).
| Field | Draft entry |
|---|---|
| Hypothesis | Benefit over a named baseline for post-day-28 formal withdrawal, and calibration stability under presentation shift. Wording `TO_BE_SET_BY_OWNER` |
| Baseline | `TO_BE_SET_BY_OWNER` (named before lock) |
| Feature allow-list | F-T01-ACT-DAYS, F-T01-ACT-EXPOSURE, F-T01-SUBMITTED (conditional on proofs). Excluded: F-T01-REG-DAY, F-T01-ACT-OPP, F-T01-CTX, F-T01-GRADE |
| Split | latest presentation = test; previous = dev; earlier = train; learner isolation after joins with logged purge; censoring policy written before lock |
| Timeline | train labels mature ≤ fit < dev origin; dev mature ≤ lock < test origin; evaluation ≥ test maturity |
| Selection/calibration/threshold | on dev only; threshold fixed before lock; test used for scoring only |
| Metrics, thresholds, CPU budget, stopping rules | names `TO_BE_SET_BY_OWNER`; no operational numbers imposed here. Stop if any label is immature, a learner is shared, or test is touched before lock |
| Amendment rule | any protocol or partition change after lock invalidates the lock (hash-checked); a new version is required |
| Approvals needed | Ahmed (selection), independent reviewer (lock), data reviewer (timing), rights reviewer (purpose) — none obtained |
Blocked by: G-ML-02 (BLOCKED), G-ML-03/AI-R02/T01-R (NOT_AUTHORIZED).
