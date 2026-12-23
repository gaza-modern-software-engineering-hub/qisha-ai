# Delivery notes: repository-adapted delivery of v1.22

Source: the sealed release archive `QISHA_ML_Professional_MLOps_and_Model_Serving_v1.22.zip`. The former `ML_LOCAL/` directory is now `ai/ml/`. Release reports are under `docs/`. Where a report says `ML_LOCAL/`, read `ai/ml/`; statements that nothing had been published describe the time of the report. `Test_Evidence/` and other review records that the reports mention are not included.

This is a snapshot import. Earlier development had no Git history, and none is reconstructed.

## Changes after the release archive

These were made so that the repository checks pass. They have not been verified by running the test suite.

| File | Change |
|---|---|
| `docker/compose.yaml` | Database passwords moved from connection URLs to `PGPASSWORD` |
| `scripts/pg_local.py` | Connection URL assembled from joined credentials; same result |
| `tests/service/svc_testkit.py` | Test signing key generated per run instead of a literal |
| `tests/service/test_auth_api.py` | Placeholder password removed from an unreachable-database URL |
| `.gitattributes` | Added so that pinned SHA-256 values survive checkout |

## Held outside this repository

| Material | Reason |
|---|---|
| `planning/`, `verification/`, `env/environment-report.json`, `contracts/required-release-files.txt`, review and run evidence | ENGINEERING.md keeps private instructions, review artifacts and similar records local |
| `tests/measurement/`, `fixtures/synthetic/measurement/`, `contracts/measurement-contract.md`, `contracts/measurement-rules.tsv`, `contracts/open-measurement-questions.md` | Restricted measurement specification and material derived from it |
| Run logs, generated model files, datasets | Repository path policy and data governance |

`fixtures/synthetic/pipeline/*/data/` is also untracked (path policy); regenerate it with `tests/data_contract/make_fixtures.py`, which reproduces the pinned hashes.

## What depends on the excluded material

| Dependency | Code that needs it |
|---|---|
| `planning/decisions/` | `pipeline/l2/training/evidence_discovery.py` (without records, research gates stay closed), owner-template and real-data scripts, `tests/training` |
| `planning/adaptive/`, `planning/gates/` | `tests/training/test_adaptive_docs.py`, `test_gate.py` |
| `verification/` | research and table scripts, `tests/adaptive/test_qale.py`, `test_qa20_hardening.py`, `tests/qale21/test_adaptation_drift_v121.py`, `tests/training` |
| Measurement material | the five `tests/measurement` layers listed in `tests/run_all.py` (169 tests in the v1.22 author run), `tests/multidomain/test_skill_and_demo_v120.py` |
| Release file list, environment report | `scripts/build_release.py`, `scripts/verify_source_binding.py` |

The list comes from static references; the effect on individual tests has not been measured by running them.

## Restoring for an authorized run

1. Obtain the sealed v1.22 archive and its `.sha256` file from its authorized holder and verify the hash.
2. Copy the needed paths from its `ML_LOCAL/` folder into `ai/ml/`.
3. `ai/ml/.gitignore` keeps restored copies untracked. Do not force-add them.
