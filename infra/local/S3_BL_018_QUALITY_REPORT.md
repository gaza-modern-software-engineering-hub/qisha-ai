# S3-BL-018 quality report
- API-AS-01..07 bound through HTTP/composition; approved instrument (knowledge/observed_performance), occurrence, attempt policy, and purpose notice are server-derived; attempt_seq is server-assigned; locked/out-of-window submission refused 409 assessment_locked (AC-040); observations carry item/instrument versions and attempt_seq through the atomic commit_attempt binder (M06.ingest_committed obligation); assessor scores are separate per indicator and never averaged into competency.
- Frontend (Ahmed): textual panel UJ-09-A, open/locked states, purpose notice before answering, no client scores/weights, AR/EN locked wording.
- Production binder: frozen approved context source, current-session/R08 permit, CSRF, same-transaction audit+persistence+observation ingest.
- commit_attempt binder must be idempotent by attempt_id: a retry after binder commit must not duplicate observations.
