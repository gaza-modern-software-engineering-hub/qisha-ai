# Retention and deletion: the ML side (v1.23)

Everything is SYNTHETIC. This is the ML service's own half of a governed-deletion contract. The retention module of the shared repository does not exist as running code yet (its architecture file says DESIGN_ONLY), so the other half is a MOCK in the tests.

## What it does
`POST /v121/tenants/{tenant_id}/retention/deletions` with `{category: "ml.learner_data", job_id, schedule_version_ref}`.
- Allowed only for role `platform_reviewer` of the same tenant (requester and institution reviewer are refused 403; a token of another tenant is refused 403).
- Deletes, for that tenant only: canonical records, quarantine rows, prediction log rows and dataset snapshots. Nothing else is deleted.
- Verifies that nothing of those four tables is left (otherwise the whole call rolls back), writes an immutable receipt and an audit row, and returns the receipt:
  `module_id` ("ml"), `tenant_id`, `category`, `job_id`, `schedule_version_ref`, `verification_ref` (a hash over request and counts), `deleted` (counts per table), `remaining` (0).
- A replay of the same (category, job, schedule) returns the same receipt with `replayed: true` and repeats nothing (no second audit row, no second lifecycle event).
- Models whose lineage includes a deleted dataset are REVOKED and serve nothing; the model record, the evaluation evidence, the consumed-evaluation reservations (so a consumed evaluation window can never be reused), the lifecycle events and the audit log are kept. **Correction (merge review):** reservations and the revocation list held raw learner identifiers; from migration `0003` they hold pseudonymous references. See `../v1.23-merge.md`.
- Other application units and processes drop their in-memory copy of the tenant at their next read (deletion receipts act as an epoch).

## How it is enforced in the database (migration 0002)
Learner-level rows can leave the database only through the function `qisha_ml.delete_learner_data(tenant, job, schedule)`. It runs as the NOLOGIN role `qisha_deleter`; the immutability trigger lets that role, and only that role, delete from the two immutable tables. The function refuses when the connection's tenant context differs from the tenant argument. Application and worker logins still have no DELETE right on anything; a spoofed session setting does not help (tested).

## What it does NOT decide (and must not)
- Whether a deletion is authorised: an approved retention schedule, the actor's right to ask, separation of duties. The caller (the retention module) owns that. The ML service verifies the tenant and the role, and records the schedule reference it was given.
- Deletion of the trained model parameters themselves. Models are revoked and unavailable, but their stored parameters (derived from the deleted data) remain in the artifact store and model records. **Open decision for the owner:** whether derived model content counts as personal data that must be removed or only retired, and after what period.
- Deletion of audit rows, lifecycle events and experiment records (they are kept as evidence).
- Backups and logs outside the database.
- Anything on the shared repository's side.

## Tests (tests/service/test_retention.py, 7 tests)
Only the platform role of the same tenant may ask; application logins cannot delete or borrow the deleter and the function refuses another tenant; deletion removes one tenant's rows and leaves another tenant's untouched, returns a receipt that a mocked retention module accepts only when tenant, category, job, schedule and owner match; another unit forgets the deleted records; the trained model becomes REVOKED; a replay returns the same receipt and repeats nothing; evidence and metadata survive and a receipt cannot be rewritten.
Result: see Test_Evidence/ for the final run. Not tested: Linux, the real retention module, a large tenant (time and lock duration of the delete), restore-from-backup replay.
