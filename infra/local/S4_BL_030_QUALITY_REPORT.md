# S4-BL-030 quality report — security, reliability, recovery readiness

Local L2 scope only. Production backup/restore, performance targets,
hosting and pilot remain BLOCKED pending institutional authorization
(OD-03/10/11/12/15/22); no operating figure is invented.

## Implemented locally

- API-M-10 `GET /api/v1/jobs/{id}` through HTTP and composition:
  job actor or same-scope permit, uniform 404 cross-tenant, safe
  projection without payload, request_id, AR/EN errors, no-store.
- Job semantics: idempotent enqueue per tenant/type/key, lease
  fencing, heartbeat, expired-lease reaper, bounded retries to
  `dead`, poison failure without retry, reauthorization before
  execution with `authorization_lost` cancellation, audit failure
  fails the operation with 503 and no state change. Job state is
  in-memory until the binder persists core.job in the same
  transaction; restart loses it until then (binder obligation).
- NFR-027 (partial): failed/dead/cancelled jobs project
  `result.state=unavailable` with a reason code; the
  calculation-result surface failure case is untested.
- AC-231: L3 gate refuses without a complete GOV-07 record and
  remains closed in this release even with one.
- NFR-021 / AC-274: formula neutralization and a secret-pattern
  scan run at the m11 report/export boundary; a secret-shaped
  projection or label fails closed, and the export denial audit
  never echoes the matched value.
  Evidence: tests/test_s4_batch2_verification.py.
- Migration 030 `core.job` forced tenant RLS, SELECT-only app role,
  state/attempt/error guards, unique idempotency grain.
- API-I-04, API-RT-04 and API-RP-04 were delivered in earlier cards
  within their authorizations and are not duplicated here.

## Readiness matrix (per NFR)

| NFR | Status | Basis |
| --- | --- | --- |
| NFR-020 | BLOCKED institutional | L3 encryption evidence before L3 gate |
| NFR-021 | Verified local | Formula + secret scan at report/export boundary, AC-274 |
| NFR-026 | Verified local | Job/import atomicity, AC-275 |
| NFR-027 | Partial local | Job unavailable+reason; calc-result surface untested, AC-276 |
| NFR-028 | BLOCKED institutional | Restore drill on staging, AC-259 |
| NFR-029 | BLOCKED institutional | Deletion-ledger replay after restore |
| NFR-032 | BLOCKED institutional | Performance targets TUA, AC-277 |
| NFR-033 | BLOCKED institutional | Capacity TUA |
| NFR-034 | BLOCKED institutional | Availability TUA |

## Authorized-later drill plan (not executed)

Restore/deletion-replay drill per TP-170 on isolated staging with
L2 data, deletion ledger stored outside backups, verification of
isolation/audit/versions, elapsed time recorded as observation only
(RPO/RTO stay TUA). Any drill losing the deletion ledger, failing
audit, or touching non-L2 data stops immediately.

## Frontend requirements for Ahmed

Recovery lifecycle and account-review states as text plus indicator,
safe failure presentation without values, no restore/backup trigger
control, no performance or SLA claim in UI copy.

Evidence: focused incl. actual HTTP 5/5, disposable PostgreSQL
18.7 1/1 as non-owner qisha_app (cluster cleaned), regression
recorded in the PR body. Preliminary Python 3.12.3.
