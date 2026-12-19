# S1-BL-025 Quality Report — Secure Import, Validation and Atomic Commit

Branch: `codex/s1-bl-025-secure-import` (over WIP `1e05ff2`, Batch 2 `b35093a`).
`main`, PR #29 and PR #30 were not modified.

## Approved decisions (2026-12-18)

1. **I-09 / R10 cancellation** — Cancel stays mapped to UPDATE in the M02
   R10 adapter (`backend/qisha/modules/m02/import_access.py`). R10 currently
   grants MEOfficer only CREATE/READ, so cancel is denied by default. The
   policy was **not** silently widened. This remains a pending decision for
   the module owner: either grant UPDATE for R10 cancel in policy, or change
   I-09 to a CREATE-class command.
2. **staged / OpenAPI** — The current OpenAPI contract is not broken.
   `staged` remains an internal state only; externally it is reported as
   `awaiting_upload` until validation starts
   (`storage._public_state`), and pre-validation records/diagnostics stay
   empty. The conflict is documented here until OpenAPI either adds
   `staged` or the internal state is renamed.
3. **M06 scope** — S1-BL-025 commits the secure linkage of committed rows
   only (`measurement.observation`: tenant/batch/locator/status). Writing
   detailed measurement values (member, instrument, score, timestamp) is
   explicitly out of scope for this card.

## Confirmed defects fixed in this pass

- Missing `import_access` R10 adapter (session, CSRF, scoped policy,
  step-up) implemented and committed (`b08eb38`).
- Composition wiring (`m05/composition.py`): access adapter, destination
  resolution, T-08 validation, storage, HTTP and worker are connected;
  the resolved destination is persisted on the batch
  (`destination`/`destination_digest`) and the worker validates against
  the persisted destination only.
- Tenant-wide advisory lock removed from upload body read and worker
  validation. Serialization is scoped to replay key, duplicate source, or
  batch. Cancelling an actively validating batch now wins; the worker
  publishes nothing (covered by `test_cancel_wins_during_validation`).
- Audit events are hash-chained per tenant (`prev_hash`/`event_hash` in
  `audit.audit_event`, short chain-head lock only) and denials are audited
  (`import.denied`, outcome `denied`, coded reason).
- Worker validation failure records `validation_failed` (revalidatable,
  cancellable) instead of wedging in `validating`.
- Diagnostics are deleted and rewritten on revalidation; stale reason
  codes do not survive.
- HTTP inputs bounded: 64 KiB JSON body cap, bounded cancel reason code,
  cancel `Idempotency-Key` honored when supplied.
- Re-review fixes: HTTP create resolves and persists the destination via
  the composition port; `validation_failed` is externally mapped to
  `commit_failed` (same OpenAPI-vocabulary rule as `staged`); worker audit
  chain-head reads go through a narrow SECURITY DEFINER function instead
  of tenant-wide audit SELECT; chain head is ordered by a monotonic
  `chain_seq`; denial audit also covers read/upload; the worker pins the
  phase-1 (state, version) and a validator permission failure records
  `validation_failed` instead of wedging.

## Residual documented limits

- The audit hash chain covers import events; other modules' unchained
  audit rows are outside it until M12 chaining is unified.
- The persisted validation spec is schema-checked at creation and bound
  by digest; deriving it mechanically from M04 versions/roster remains
  follow-up work for the destination owner.

## Known remaining limits

- Cancel remains denied until the I-09/R10 decision above is taken.
- Detailed M06 measurement values are out of scope (decision 3).
- Reference runtime Python 3.14.10 verification is still outstanding;
  local evidence uses Python 3.12.3 with PostgreSQL 18.7 disposable
  clusters and synthetic L2 data only.
