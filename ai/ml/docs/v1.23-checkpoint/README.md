# INCOMPLETE — DEVELOPMENT CHECKPOINT — MODEL_UNAVAILABLE

v1.23 infrastructure hardening on top of the v1.22 delivery. This is not a release.

- Verified on Windows only, before this repository adaptation. Tests of this branch: NOT_RUN.
- Docker, Linux and full-stack integration: not verified. Review: self-review only.
- Detailed evidence records are held outside this repository.

## The two v1.23 lines

Common base: the sealed v1.22 release. They are preserved as separate branches; a merge is on `feat/ml-v1.23-merge` (see `../v1.23-merge.md`).

| | `backup/ml-v1.23-checkpoint` | `backup/ml-v1.23-retention` |
|---|---|---|
| Purpose | Infrastructure hardening | Retention and governed deletion |
| Changes | request limits, artifact reconciliation, worker fencing, JWKS and security checks, HTTP rollback, container files | migration `0002_retention_deletion`, deletion API and store, `test_retention.py` |
| Evidence | Windows: service layer 101/101 in one run; the last full run was not clean | one interrupted run; NOT VERIFIED |

Files changed by both: `svc_api.py`, `svc_config.py`, `svc_db.py`, `svc_platform.py`, `svc_store.py` (under `pipeline/l2/service/`). Merging needs a manual reconciliation of these files, a decision on the migration order and a new test run. Neither has been done.

## Resuming
Run tests per `ai/ml/README.md`. Container steps are in `ai/ml/docker/VERIFY_LINUX.md` and have not been executed.
