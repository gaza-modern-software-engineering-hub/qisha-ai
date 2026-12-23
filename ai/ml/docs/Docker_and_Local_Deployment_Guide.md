# Local deployment

## Verified path (Windows, no Docker)
Requirements: Python 3.13, PostgreSQL 17 binaries (portable zip under env/postgresql/, or `QISHA_PG_BIN`).

```powershell
py -3.13 -m venv env\service-venv
env\service-venv\Scripts\python.exe -m pip install -r pipeline\l2\service\requirements.lock -r pipeline\l2\service\requirements-dev.lock
env\service-venv\Scripts\python.exe -I -B scripts\service_demo.py
env\service-venv\Scripts\python.exe -I -B scripts\check.py
```

To run by hand: `scripts/pg_local.py start`, then `svc_admin.py migrate`, `create-logins`, `init`, `register-tenant`, `set-clock`; then `uvicorn --factory svc_api:create_app --app-dir pipeline/l2/service` and `python pipeline/l2/service/svc_jobs.py`. Environment variables: docker/env.template.

The **clock** is an operator-set logical time (`set-clock`), as in v1.21: until it is set, data dated after 0 is "in the future".

## Docker (NOT VERIFIED)
`docker/compose.yaml`, `docker/Dockerfile` were written but never built or run: Docker is not installed on this machine. Image size, start-up order and Linux behaviour are unknown. The lock file was produced on Windows.

## CI
`.github-proposed/ml-ci.yml` is a proposal, not installed and not pushed.
