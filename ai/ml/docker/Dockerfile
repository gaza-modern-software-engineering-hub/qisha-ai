# NOT VERIFIED: Docker was not available on the build machine. Build from the project root:
#   docker compose -f docker/compose.yaml up --build
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pipeline/l2/service/requirements.lock ./requirements.lock
# colorama/tzdata are Windows-only extras; the lock was produced on Windows
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.lock
# source only: no datasets, evidence or restricted folders (see Dockerfile.dockerignore)
COPY pipeline ./pipeline
RUN useradd --system --uid 10001 qisha && mkdir -p /var/lib/qisha/artifacts && chown -R qisha /var/lib/qisha
USER qisha
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["uvicorn", "--factory", "svc_api:create_app", "--app-dir", "pipeline/l2/service", "--host", "0.0.0.0", "--port", "8000"]
