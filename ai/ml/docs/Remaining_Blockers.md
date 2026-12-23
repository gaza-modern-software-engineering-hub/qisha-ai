# Remaining Blockers (v1.22)

Everything below was true at the time of the v1.22 verification run. Nothing here is hidden behind a pass.

| # | Blocker | Owner of the decision | Effect now |
|---|---|---|---|
| 1 | No qualified public baseline exists. OULAD, UPV and UCI 697 research models stay ineligible (see Research_Model_Eligibility_Register.tsv, unchanged from v1.21). The OULAD 2014 holdout is consumed and was not reopened. | Evidence, not a signature | `MODEL_UNAVAILABLE` is served for any objective without an approved model of the tenant's own. |
| 2 | No real institutional data. Every model and metric in the service tests and demo is SIMULATED. | Institutions / Ahmed | The service refuses to serve a simulated-evidence model when `ML_SERVING_MODE=real`. |
| 3 | Policy values are `SYNTHETIC_CONFIG_NOT_A_BUSINESS_RULE`. The tests and the demo use smaller synthetic thresholds so that small fictional cohorts can exercise the lifecycle. | Rand / owner | A real institution needs owner values and a new freeze. |
| 4 | Target definitions are synthetic registrations. | Ahmed (Product Owner) | No equivalences between targets exist. |
| 5 | Production identity provider: the service verifies asymmetric JWTs (public key file or JWKS), but no real issuer, key or audience exists. The shared-secret `dev` mode is refused when `ML_ENV=production` (unset counts as production). No production secret was invented. | Amal / platform | Integration test against the real issuer is v1.23 work. |
| 6 | **No Linux run.** The suite ran on Windows only; Linux CI is NOT_RUN. | Rand / CI | Author evidence is Windows. |
| 7 | **Docker was not available** on the author machine. `docker/Dockerfile`, `compose.yaml` and the env template are written but NOT VERIFIED. No image was built, no container started. | Rand / CI | Treat the Docker files as a proposal until built. |
| 8 | PostgreSQL 17.12 was verified as a portable Windows build only. Production PostgreSQL sizing, backups, TLS, connection limits and role provisioning are not verified. Migrations never ran against Amal's database (and must not without coordination). | Amal / platform | v1.23. |
| 9 | PostgreSQL on Windows could not initialise a cluster when the binaries lived under a folder with non-ASCII characters (the author's profile folder is Arabic). The tests therefore point `QISHA_PG_BIN` at an ASCII-path copy. | Rand | Documented in `scripts/pg_local.py`; not a service defect. |
| 10 | No independent human review. Two AI static reviews (security/database; jobs/serving) were done and their findings fixed or recorded in QA_Review_Resolution_v1.22.md. They are not human acceptance. Every approval in the demo is SIMULATED. | Reviewer to be named | Nothing is approved. |
| 11 | Link-refusal tests skip on a machine that cannot create links or junctions; W03 restricted-reference tests fail on a clean extraction because the restricted references are not packaged (3 expected errors, as in v1.21). | CI / Rand | Counted and reported in the test evidence. |
| 12 | Monitoring: metrics are exposed in Prometheus text format, but no alert thresholds were invented and no scraper/alert manager was run. | Platform | Operators must set thresholds from real traffic. |
| 13 | Scalability was not load-tested. The tests cover concurrency (several processes, one database) but not throughput or latency under production load. | Platform | No capacity claim. |
| 14 | Amal's repository was not read or changed and GitHub publication is postponed by Rand until final delivery. Nothing was pushed, no branch or pull request was created. `.github-proposed/ml-ci.yml` is a proposal only. | Amal / Rand | Integration is v1.23. |
| 15 | Body-size limit is enforced from the Content-Length header only; chunked requests without it are not capped. Put a reverse-proxy limit in front. `/metrics` is unauthenticated in development or test unless `ML_METRICS_TOKEN` is set (refused without the token in production). The worker ignores the result of its final state update when it has lost its lease (no log line). | Platform | Recorded, not fixed. |
