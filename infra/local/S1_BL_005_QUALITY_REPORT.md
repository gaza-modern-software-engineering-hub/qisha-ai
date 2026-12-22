# S1-BL-005 quality report

## Card 24 foundation

The internal aggregate candidate places E/K/V/A exclusively in CountCells.
The local floor is five or higher. Complementary suppression covers E-K,
E-V and V-A and suppresses their dependent metrics. The projection holds
all slots when releasing context, means or gaps could reveal withheld
values. Unknown statuses, invalid denominators and raw or no-target
aggregate contexts receive the same fixed hold. Functional unavailability
is distinct from a genuine observed zero.

The formatter preserves exact rational values and rounds display half
away from zero. Arabic and English share numeric values and units. Pair
coverage and evidence coverage use separate slots. The provenance entry
point requires a current run and an exact reproduction match under the
existing lifecycle lock. Its output excludes participant data and
provenance metadata.

## Activation dependencies

- M11 must prove the joint release against accessible dashboard, report
  and export history and current and historical floors. Bind proof to
  the authorized scope, current source, formula, exact value, unit,
  deterministic display and approved field. E-V and BR-045 exclusion
  counts require their respective affirmative proofs.
- PR45 supplies exact completion and compatibility checks. PR46 supplies
  the S2 completeness candidate and API-M-02/M-03/M-04 foundation.
  Card 24 HTTP activation requires canonical session and R13 authorization,
  actual-cohort rechecks, persisted tenant-scoped runs and history-aware
  proof. Close S2-COMPLETE-BL-005 before BL-011, including the floor on
  protected zero CountCells.
- Reject stale, superseded or reproduction-mismatched sources across
  metrics and reports. PR46 needs this guard on metric reads. PR47 needs
  durable atomic publication blocking and a current-source recheck on
  existing report reads. Card 23 and TP-027 remain open.
- AC-263 requires Arabic and English to render the same persisted result
  through the bound UI with byte-identical exact numeric values.

This PR supplies the internal formatter and guarded candidate entry point.
Production exposure remains disabled pending these bindings and proofs.
