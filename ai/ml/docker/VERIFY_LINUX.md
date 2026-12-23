# Verification inside Ubuntu (WSL2) - NOT YET EXECUTED
Run from a copy of this folder inside the Linux filesystem (not /mnt/c), after Docker Engine works. One step at a time; do not run builds and tests together.

1. `cp docker/env.template docker/.env`; fill random passwords and dev secret; `ML_ENV=development`, `ML_AUTH_MODE=dev`, `ML_AUTH_ISSUER=https://issuer.test`, `ML_SERVING_MODE=synthetic_demo`.
2. `sudo docker compose -f docker/compose.yaml up -d --build`
3. `curl -fsS http://127.0.0.1:8000/health` and `.../ready`; `sudo docker compose -f docker/compose.yaml ps`
4. `sudo docker compose -f docker/compose.yaml run --rm setup python pipeline/l2/service/svc_admin.py set-clock 395`
5. `sudo docker compose -f docker/compose.yaml run --rm -v "$PWD/docker:/e2e:ro" -e E2E_BASE_URL=http://api:8000 setup python /e2e/e2e_smoke.py`
6. Persistence: `... down` (no -v), `... up -d`, then check the model and versions are still there.
7. Crash recovery: `sudo docker compose -f docker/compose.yaml kill worker` during a job, start it again, confirm one result only.
8. Linux regression: a Python 3.13 virtual environment from `pipeline/l2/service/requirements.lock` plus PostgreSQL 17 binaries, then `python -I -B tests/run_all.py`.
