# S1-BL-003 trainee statuses and quarantine

PR #32 integrates main at `33662fc2718c5cf75228c194dc94379f0dc38fb0`. The
integration carries the S1-BL-003 delta over the merged PR29–PR31 code and
its guarded PostgreSQL profiles.

## Scope and contract

- Validation records the five-state vocabulary. `duplicate_collapsed`
  stays diagnostic-only. Missing measurements stay missing and a valid
  record for another occasion remains eligible. Quarantined rows stay
  outside measurement linkage. The S1 worker does not create corrections.
- M15 release 1.1.0 preserves the import command reason bindings in PR31.
  Validation uses the existing W04 import diagnostics, including
  `EX-CONFLICT-QUARANTINE`, `EX-MISSING-PRE` and `EX-MISSING-POST`.
- I-10 gives assigned Training Managers case status only. Assigned ME
  Officers receive the case projection. I-11 returns the scoped case,
  involved opaque record IDs, the conceptual-key digest and an ETag.
  An Expert case read requires the escalated S2 workflow.
- P-15 returns the OpenAPI pseudonymous identity fields from frozen
  rosters in the current scope. The closed TraineeInProgram schema has no
  fields for status counts, occasions or eligibility. Import status
  and diagnostics remain available through their scoped import reads.
  Publishing a trainee summary on P-15 requires a contract extension.
- I-12 resolution and escalation stay in S2 after BL-008. AC-109 remains
  tracked there under the existing separation-of-duties and step-up rules.

## Integration review

- New reads check the canonical session and exact staff duty in the
  database transaction. Scope comes from trusted bindings and is checked
  against the resource. Case and trainee lists use bounded keyset reads.
- Validation events, case links and audit publish together under the
  PR31 worker lease and state/version fences. Revalidation replaces the
  pre-commit generation. Prior case IDs no longer resolve. Commit keeps
  cases open and refuses prior conflict evidence without case links.
- Existing committed history stays immutable. The migration adds no
  app write grants on quarantine tables and no worker update grant.
- The guarded import profile includes the status tests and applies
  migration 009 after 008. See the PR description for run results.

## Follow-ups and gates

The M03 roster read still uses a local SQL join. A module port is follow-up
work. Reconciliation compares rows within the current batch. The PR31
linkage model has no persisted normalized observation key/value comparison
across batches. Close that part of BR-055/056 before claiming full coverage.

Two qualified independent human reviews, including the responsible module
owner, remain required. The inherited PR31 destination readers and
assessment-context deployment verification remain activation gates.
