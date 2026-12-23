# Training jobs

`QUEUED → VALIDATING → RUNNING → EVALUATING → COMPLETED | FAILED`; `QUEUED → CANCELLED`; interrupted after something was consumed → `RECOVERY_REQUIRED`.

- Submit returns 202 at once; a separate worker process trains.
- Idempotency: one live or completed job per identical (tenant, kind, payload). Failed or cancelled requests may be submitted again.
- Claim: `FOR UPDATE SKIP LOCKED`; lease (`ML_LEASE_SECONDS`, default 30) renewed by a heartbeat thread on its own connection.
- Expired lease: the next worker takes the tenant lock (so it never recovers under a live holder), runs the platform's `recover`, then: reservation consumed or candidate registered → `RECOVERY_REQUIRED` (**never retried**); otherwise requeued, at most 3 attempts.
- A gate refusal (`Refused`/`Denied`) is final: no retry.
- Cancellation: queued jobs only. A running job cannot be cancelled.
- A new consumed cohort is needed to evaluate again after `RECOVERY_REQUIRED`.
- Nothing trains on ingestion; nothing activates without a reviewer.
