# Concurrency and Crash Recovery Report (v1.22)

Author evidence: Windows 10, Python 3.13 service environment, PostgreSQL 17.12 (portable build), one machine. Linux was NOT run. All data is synthetic.

## Mechanisms

| Concern | Mechanism |
|---|---|
| One writer per tenant for domain operations | PostgreSQL session-level advisory lock `tenant:<id>` (re-entrant), taken by `ServicePlatform.session(atomic=True)` and by the worker for the whole of one job. A waiter gets 503 `tenant_busy` (retryable) after the lock timeout instead of hanging. |
| Atomic writes | Ingest, dataset build, configuration, review and revocation run in one database transaction. A failed request rolls back and the unit's in-memory canonical cache is reset (review finding C1, regression test below). |
| Training survives crashes | Training commits step by step, so the evaluation reservation and the candidate version are durable before anything irreversible happens. |
| Job queue | `FOR UPDATE SKIP LOCKED`; a tenant that already has an active job is skipped when claiming. Leases last 30 s and are renewed by a heartbeat on its own connection (it reconnects after a database error and stops only when the lease is gone). |
| Reaper | Takes the tenant lock with `pg_try_advisory_lock` (a busy tenant means the work is alive: skip, never recover under its feet), runs the platform recovery, then decides the job state from what the database holds (a consumed reservation or a registered candidate linked to the job's `request_id`). |
| Consumed evaluation is never retried | A reservation in `CONSUMED_INTERRUPTED` or a registered candidate gives `RECOVERY_REQUIRED`; a later request for the same window is refused by the domain gate (`evaluation_window_not_after_consumed_window`). |
| Bounded retry | Interruptions before anything was consumed requeue the job up to `max_attempts` (3); gate refusals are final. |
| Enqueue does not wait | `requestTraining` and `evaluateCandidate` take no tenant lock (one INSERT), so a running job cannot make them return 503. |
| Single active model | Partial unique index `one_active_model_per_objective`. |
| Idempotency | Unique index on `(tenant_id, idempotency_key)` for jobs not FAILED, CANCELLED or RECOVERY_REQUIRED. |

## Tests (tests/service/test_concurrency.py, test_lifecycle.py)

The crash tests start a **separate Python process** that is ended with `os._exit(77)` at a named point; a second, healthy worker then recovers.

- a worker killed after reserving the evaluation cohort: job becomes `RECOVERY_REQUIRED`, reservation `CONSUMED_INTERRUPTED`, a resubmission fails with an evaluation-window reason (never retried)
- a worker killed before anything was consumed: another worker retries once
- two worker processes: one job runs once
- only a QUEUED job can be cancelled
- concurrent identical requests and records do not duplicate
- concurrent reviews keep exactly one active model
- an unwritable artifact store fails without registering a model
- regression for review finding C1: a rejected batch, corrected and resent, is stored exactly once

Result of the last full run of these layers: see `Test_Evidence/` (RUN-V122). Anything not listed there as passed is not claimed.

## Known limits

- One machine; no network partitions, no database failover, no clock-skew tests.
- A heartbeat that cannot reconnect for longer than the lease lets another worker reclaim the job; the lock protocol then prevents two writers, but the first worker's job is lost to RECOVERY_REQUIRED or a retry.
- No load test: throughput and latency are unmeasured.
