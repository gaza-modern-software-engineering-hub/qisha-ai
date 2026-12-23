# Monitoring and observability

| Kind | Where |
|---|---|
| Liveness, readiness (database, schema, identity, artifact store, worker heartbeat) | `/health`, `/ready` |
| Requests, latency, status codes, scored vs abstained predictions, alerts | `/metrics` (Prometheus text; per API process; no tenant or learner labels) |
| Job states, failures | jobs API and structured logs |
| Missingness, coverage, quarantine, reporting delay | `GET .../data-quality`, feature-compatibility |
| Distribution drift and, with mature outcomes, performance | `GET .../monitoring` (reported separately; recommends, never acts) |
| Accumulation, retraining eligibility, candidates, lifecycle | datasets, retraining-eligibility, lifecycle-events |

Logs are JSON lines with correlation id, operation template, status, duration, job id and error category. Tokens, record contents, feature values and learner ids are never logged (tested). In production `/metrics` requires `ML_METRICS_TOKEN`. No alert thresholds, dashboards or external collector are provided; drift alpha is a synthetic policy value.

In development or test `/metrics` is unauthenticated unless `ML_METRICS_TOKEN` is set; in production it is refused without the token.
