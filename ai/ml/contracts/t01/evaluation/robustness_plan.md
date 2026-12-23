# T01-R robustness plan (ML-061-A, paper; scenarios R01–R10 are implemented synthetically by ML-061-B)
Hypotheses are stated before any run; each has a stop condition. No refit, no model, no real data; conclusions stay inside T01-R and give no readiness claim for the application.
| Id | Scenario | Hypothesis / expectation | Stop condition | Synthetic test |
|---|---|---|---|---|
| R01 | missing feature values | unknown stays unknown; affected rows abstain, others unchanged; never zero | any zero produced from missing | `R01_*` |
| R02 | unknown availability | values depending on unproven availability become unknown | a value computed without proven availability | `R02_*` |
| R03 | data distribution shift | descriptive exact mean difference per feature; NOT_ESTIMABLE under the support limit | a decision driven by shift | `R03_R04_*` |
| R04 | presentation shift | partition roles follow the proven calendar, not key order or input order | role depends on key string | `R03_R04_*` |
| R05 | class imbalance | support reported; metrics withheld below caller-set limits; no resampling | metric reported without support | `R05_*` |
| R06 | late withdrawal reporting | frozen X unchanged; label counts shown under named assumptions; flip reported | label silently changed in an older version | `R06_*` |
| R07 | duplicate records | identical replay adds nothing; quarantined duplicates make the feature unknown, not zero (taint) | silent zero after quarantine | `R07_*` |
| R08 | label maturity | label unavailable until its actual availability day; fit before availability refused | label used early | `R08_*` |
| R09 | invalid or revoked dataset/rights/binding | revoked version blocks use; changed content invalidates snapshot; no cross-version comparison of withheld numbers | revoked source used | `R09_*` |
| R10 | leakage and partition integrity | post-cutoff, first-visible-after-cutoff and future-withdrawal probes do not move X; in-window event does | any probe moves X | `R10_*` |
Sensitivity assumptions for late withdrawals must be approved before use: `as_known`, `unknown_positive`, `unknown_negative` (proposed). External transport and subgroup analyses are NOT RUN and need separate source authorization and support review.
