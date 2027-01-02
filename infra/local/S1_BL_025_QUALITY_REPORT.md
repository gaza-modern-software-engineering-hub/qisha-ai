# S1-BL-025 Secure Import integration

PR #31 integrates main at `768384d7388349d1b43f6d9aec27e984d22fa2b0`.
The inherited PR29 and PR30 protections and their guarded database profiles
come from that main revision.

## Controlled decisions

- I-09 is the existing R10 CREATE lifecycle command for the assigned MEOfficer
  who created the batch. The recorded PR31 decision adopts the API-I-09
  pre-commit state list. The R10 role matrix continues to grant MEOfficer
  CREATE and READ. Commit retains fresh step-up.
- M15 release 1.1.0 binds `import_cancelled_by_request` to I-09 and
  `import_confirmation_recorded` to the optional I-08 reason. Audit stores
  the selected code and an opaque reference to any restricted justification.
- The accepted OpenAPI includes `staged`. The internal `validation_failed`
  state projects as `commit_failed`. Records and diagnostics stay hidden
  until validation has produced current evidence.
- M06 receives the committed row linkage. Detailed measurement values and
  M12 audit unification are outside S1-BL-025.

## Verification points

- The storage transaction resolves the current M01 session, exact cohort
  staff duty and role under the existing INT-001 fence. The worker checks
  the requesting session and assignment again under the same authority
  fence and the active job lease.
- The import profile derives instrument, version, bounds and items from
  approved M04 definitions and the eligible pseudonym membership index from
  the exact frozen M03 roster. The profile requires transaction-bound
  readers and controlled assessment context. It verifies the frozen
  destination against those readers before the worker publishes.
- Cancellation wins against in-flight validation. A replay with the same
  reason is idempotent. Successful mutation, audit provenance and restricted
  justification share the transaction.
- The guard runs PR31 with `-Imports` and includes PR29/PR30 and the full
  applicable reference suites with `-Imports -Full`.

The end-to-end deployment binding for the profile's assessment context and
transaction-bound destination readers still needs environment evidence.
Existing independent human review and module-owner review apply before merge.
