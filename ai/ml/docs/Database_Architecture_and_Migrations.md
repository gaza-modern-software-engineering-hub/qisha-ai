# Database architecture and migrations

PostgreSQL 17. Everything is in schema `qisha_ml`, owned by the ML service. Alembic revision `0001` (pipeline/l2/service/migrations).

## Ownership boundary (assumption, not verified)
The Full-Stack schema was not available. The ML service owns `qisha_ml` and nothing else; it neither reads nor writes application tables. Tenant, learner and course identifiers are the application's identifiers, passed through the canonical records. Compatibility with Amal's database is **not** verified.

## Tables
| Required entity | Where |
|---|---|
| Tenant | tenants |
| Institution, domain, learner, program, course, cohort, enrollment, events, feature snapshots, versioned outcomes | canonical_records (column `entity`), insert-only |
| Invalid / conflicting input | quarantine |
| Dataset manifests and rows | dataset_versions (immutable) |
| Feature profiles | inside model_versions |
| Training requests / jobs | training_requests / jobs |
| Experiments | experiments (immutable) |
| Evaluation reservations / decisions | evaluation_reservations (final once consumed) / evaluation_decisions |
| Model versions, registry pointer | model_versions, model_registry, model_artifacts |
| Lifecycle and drift events | lifecycle_events (immutable, hash chained), monitoring_reports |
| Rights, revocations | rights_records, revocation_records |
| Audit | audit_log (immutable) |

## Integrity
Foreign keys to tenants (and model → artifact, evaluation → model); tenant-scoped primary keys; unique index for one ACTIVE model per tenant and objective; unique index for one live job per identical request; triggers that refuse change of immutable rows and of consumed reservations; duplicate ingestion is ignored by natural key; a corrected outcome is a new version and old snapshots stay.

## Commands (ML_ADMIN_DATABASE_URL = owner connection)
`svc_admin.py migrate` · `create-logins` (needs ML_API_DB_PASSWORD, ML_WORKER_DB_PASSWORD) · `init` · `register-tenant <id> --rights SYNTHETIC_ONLY` · `set-clock <n>` · `downgrade` (drops schema `qisha_ml` and all its data: development only).

There is one revision, so "upgrade" means empty database → head. No data migration from the v1.21 file store is provided (it held synthetic prototype state only).
