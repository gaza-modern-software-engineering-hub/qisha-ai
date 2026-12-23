# QISHA ML (v1.22)

Predictive machine learning, the adaptive learning engine (QALE) and the model service of QISHA. This is a repository-adapted delivery of v1.22, not a byte-identical copy of the sealed release: see [docs/Delivery_Notes.md](docs/Delivery_Notes.md).

**Operational status: `MODEL_UNAVAILABLE`.** No predictive model is qualified for institutional use. All service tests and demonstrations use synthetic data.

## Scope

- Point-in-time feature processing and leakage controls.
- Predictive modelling and evaluation research on public datasets (development data only).
- Canonical multi-domain data model: university, vocational, face-to-face, online and hybrid settings.
- Explainability, skill measurement and robustness evaluation.
- QALE: tenant-scoped training, drift detection, review, activation, revocation and rollback.
- A model service: HTTP API, durable training jobs, model registry and PostgreSQL persistence.

The application backend calls this service over HTTP. This code is independent of the modular monolith under `backend/`, and does not read or write its database.

## Layout

| Path | Content |
|---|---|
| `pipeline/l2/canonical`, `normalize`, `snapshot`, `partition` | Canonical schema, ingestion, point-in-time snapshots |
| `pipeline/l2/training`, `evaluation`, `robustness`, `xai`, `skill` | Modelling, evaluation gates, explanation, skill measures |
| `pipeline/l2/oulad`, `upv`, `t01` | Dataset adapters and research pipelines |
| `pipeline/l2/adaptive`, `qale21`, `integration` | Adaptive learning engine |
| `pipeline/l2/service` | API, worker, authentication, persistence, migrations, lock files |
| `contracts` | Data, feature, target, API and research protocol contracts |
| `fixtures` | Synthetic fixtures |
| `scripts`, `tests`, `docker`, `env` | Tooling, test layers, container files, environment records |
| `docs` | Architecture, service, security and integration documents |

## Architecture

```
application backend --HTTPS + JWT--> API (FastAPI) ---> QALE domain
                                       |                    |
                                  jobs table <--claims--- worker
                                       \______ PostgreSQL (schema qisha_ml, row-level security) ______/
                                               content-addressed JSON artifacts
```

Details: [docs/MLOps_Architecture_v1.22.md](docs/MLOps_Architecture_v1.22.md). API contract: [docs/OpenAPI_v1.22_generated.json](docs/OpenAPI_v1.22_generated.json).

## Model lifecycle

Configuration, record ingestion, dataset build, training request, review by a second person, activation, prediction, revocation. A prediction without an active qualified model returns `MODEL_UNAVAILABLE` (or another readiness state) with `score: null`. In `ML_SERVING_MODE=real` a model built from simulated evidence is never served.

## Data governance

- Raw and learner-level data are never committed or packaged.
- Public datasets are used for research only, within the rights recorded by the team outside this repository. Their licences and attribution requirements apply.
- The OULAD 2014 holdout is consumed and must not be used as a new test set.
- Institutional use needs the institution's data, data-rights context, target definitions and policy thresholds, followed by a new protocol freeze. Current thresholds are synthetic configuration, not business rules.

## Setup

Python 3.13 and PostgreSQL 17. From `ai/ml/`:

```powershell
py -3.13 -m venv env\service-venv
env\service-venv\Scripts\python.exe -m pip install -r pipeline\l2\service\requirements.lock -r pipeline\l2\service\requirements-dev.lock
```

Set `QISHA_PG_BIN` to the PostgreSQL `bin` directory. On Windows, use a path without non-ASCII characters. Environment variables for a manual run are listed in `docker/env.template`.

Database migrations: `python pipeline/l2/service/svc_admin.py migrate` with `ML_ADMIN_DATABASE_URL` set, then `create-logins` and `init`.

## Testing

Two synthetic fixture directories are not tracked, because the repository path policy excludes `data/`. Generate them first; the output matches the pinned hashes in `fixtures/synthetic/pipeline/fixture-hashes.tsv`.

```powershell
python -I -B tests\data_contract\make_fixtures.py
env\service-venv\Scripts\python.exe -I -B tests\run_all.py
env\service-venv\Scripts\python.exe -I -B scripts\service_demo.py
```

Service tests skip when their dependencies or PostgreSQL are absent.

**The full suite does not pass from this repository alone.** Decision records, recorded evidence and restricted measurement material are held outside it, so the five `tests/measurement` layers are absent and some `adaptive`, `training`, `qale21` and `multidomain` tests cannot find their inputs. No test was edited to hide this. See [docs/Delivery_Notes.md](docs/Delivery_Notes.md).

## Verification status

| Level | Status |
|---|---|
| Windows author run of the full sealed v1.22 release (2026-12-15) | 1144 run, 1137 passed, 7 skipped, 0 failures |
| Clean extraction of the v1.22 archive | 1142 run, 1130 passed, 9 skipped, 3 errors (restricted references absent) |
| Tests of this adapted delivery | NOT_RUN |
| Linux | NOT_RUN |
| Docker and Compose | Written, not built or run |
| Integration with the application backend | NOT_DONE |
| Institutional data and external validation | None |
| Independent human review | None |

Changes made for this repository delivery are listed in [docs/Delivery_Notes.md](docs/Delivery_Notes.md).

## Security

JWT authentication with role and tenant binding, forced row-level security, restricted database logins, artifact integrity checks and no pickle loading. Known v1.22 limits, including request body size enforcement, are listed in [docs/Remaining_Blockers.md](docs/Remaining_Blockers.md). The service has not been load tested or deployed.
