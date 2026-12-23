# Integration handover for Amal (v1.22)

Status: a runnable local service. **Not** integrated with your application, not deployed, database compatibility not verified. Your repository and database were not touched.

## Start it
See `Docker_and_Local_Deployment_Guide.md`. Base URL in local runs: `http://127.0.0.1:8000`; configure it in the application as `QISHA_ML_BASE_URL`. Live OpenAPI: `/openapi.json`, `/docs`; packaged copy: `OpenAPI_v1.22_generated.json`; differences from v1.21: `OpenAPI_Comparison_v1.21_to_v1.22.md`. Replayable exchanges: `HTTP_Examples_v1.22.json`.

## What the application must provide
1. A token per call signed by your identity provider: `sub`, `tenant_id`, `roles`, `iss`, `aud`, `iat`, `exp` (short-lived). Give the service the public key or JWKS file. Map your users to `institution_requester`, `institution_reviewer`, `platform_reviewer`; the requester of a training run cannot approve it.
2. Tenant registration and data-rights context per institution (operator action, `svc_admin.py register-tenant`).
3. Canonical records (ids `[A-Za-z0-9_.:-]`, times as numbers in one logical unit per institution). Schema: `contracts/` and `pipeline/l2/canonical/canon_schema.py`. Every record names its `tenant_id`, which must equal the token's.
4. The operator clock (`set-clock`) in the same unit. **Open question for both of us:** the real time unit (for example epoch days) and who advances it.

## Flow
`PUT config` → `POST record-batches` (≤5000 per call; duplicates ignored, conflicts quarantined) → `POST datasets` → `POST training-requests` (202 + job) → poll `GET training-requests/{job_id}` → reviewer `POST models/{version}/review` APPROVE then ACTIVATE → `POST predictions`.

Measurements (`POST measurements`, `GET skills`, `GET data-quality`) work without any model.

## Model availability — what to show users
`MODEL_UNAVAILABLE` (and the other readiness states) are normal answers, HTTP 200, with `score: null` and reasons. **With the default serving mode every real prediction is unavailable today.** Do not show a placeholder number.

## Errors
`{error:{code,category,message,retryable,correlation_id}}`; send `X-Correlation-ID` to trace a call. 401 token, 403 tenant/role, 404 not found for this tenant, 409 a rule refused it, 411/413 body, 422 shape, 503 retry (`Retry-After`).

## Database ownership
The service owns schema `qisha_ml` (give it a database or a schema of its own and three logins: owner for migrations, API, worker). The application should not read or write those tables; use the API.

## Integration tests to write on your side (v1.23)
Token of tenant A against tenant B's path → 403; expired token → 401; repeated ingestion and training submit create nothing new; UI handles `MODEL_UNAVAILABLE`, 409 and 503; revocation removes predictions; service restart keeps state.

## Environment variables
`ML_ENV, ML_DATABASE_URL, ML_ARTIFACT_ROOT, ML_AUTH_MODE, ML_AUTH_ISSUER, ML_AUTH_AUDIENCE, ML_AUTH_JWKS_FILE | ML_AUTH_PUBLIC_KEY_FILE, ML_AUTH_ALGORITHMS, ML_AUTH_TENANT_CLAIM, ML_AUTH_ROLES_CLAIM, ML_SERVING_MODE, ML_POLICY_FILE, ML_LOCK_TIMEOUT_MS, ML_MAX_BODY_BYTES, ML_METRICS_TOKEN, ML_LEASE_SECONDS` (development: `ML_AUTH_DEV_SECRET`).
