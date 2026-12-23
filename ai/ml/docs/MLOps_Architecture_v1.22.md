# MLOps architecture (v1.22)

```
Full-Stack app --HTTPS + JWT--> API (FastAPI, svc_api) ---> QALE domain (qale21.Platform, unchanged rules)
                                      |                          |
                                      v                          v
                               jobs table  <---claims---  worker process (svc_jobs)
                                      \__________ PostgreSQL (schema qisha_ml, RLS) __________/
                                                      artifact directory (canonical JSON, content addressed)
```

| Layer | Module |
|---|---|
| API (typed bodies, errors, middleware) | svc_api, svc_models |
| Authentication and authorisation | svc_auth; role checks stay in qale21 |
| Application services (transactions, serving guard, audit) | svc_platform |
| Domain and ML logic | qale21, canonical, xai, skill, training (reused) |
| Persistence | svc_store, svc_db, migrations |
| Training execution | svc_jobs |
| Artifacts | svc_artifacts |
| Monitoring and logs | svc_obs, qale21 drift, data-quality operation |

## Choices and why
- **The v1.21 platform was not rewritten.** It addressed state through a small document-store interface and a canonical store; v1.22 implements both on PostgreSQL. The only edits to it are constructor parameters and two prediction-log methods.
- **Documents keep their canonical text and SHA-256.** Integrity checks are the v1.21 ones. Objective and state are database-generated columns, so constraints act on the real content.
- **No ORM, no external queue, no MLflow, no object storage.** A lease-based `jobs` table with `SKIP LOCKED` covers the scale; the registry and experiment records already bind what MLflow would, and adding it would create a second source of truth.
- **Commit model.** Ingestion, dataset build, configuration, review and revocation are one transaction each. Training commits step by step so that a consumed evaluation reservation survives a crash.
- **One tenant lock** (PostgreSQL advisory lock) serialises writes of a tenant across processes. Predictions and reads do not take it. A write waiting longer than `ML_LOCK_TIMEOUT_MS` gets 503 `tenant_busy` (retry).

## Known structural limits
- The API loads a tenant's canonical records into each service unit's memory. Fine for thousands of records; not sized or load-tested for large institutions.
- Datasets and registry state are JSON documents, not relational feature tables; analytical SQL over them is limited.
- The lifecycle event chain is re-counted on each append (linear in tenant history).
- Canonical entities have no foreign keys among themselves, because records may arrive in any order.
