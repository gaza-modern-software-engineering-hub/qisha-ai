"""The QISHA ML HTTP service (FastAPI). Run:
    uvicorn --factory svc_api:create_app --app-dir pipeline/l2/service
The 22 operations of the v1.21 proposed contract keep their paths and operation ids; additions carry x-added-in."""
import contextlib
import hmac
import os
import json
import queue
import time
import uuid

import psycopg
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPBearer
from starlette.exceptions import HTTPException

import svc_paths  # noqa: F401
import svc_config
import svc_db as db
import svc_jobs as jobs
from svc_limits import BodyLimitMiddleware, RateLimiter, TooManyRequests
import svc_models as m
import svc_obs as obs
import canon_schema as cs
import q21_base as bs
import q21_objectives as ob
import q21_train as tr
from svc_auth import Identity, Unauthenticated, Verifier
from svc_platform import ServicePlatform
from svc_store import ArtifactError

BASE = "/v121/tenants/{tenant_id}"
ANY = "any authenticated role of the tenant"
REQ, REV = "institution_requester", "institution_reviewer or platform_reviewer"
REVIEWERS = ("institution_reviewer", "platform_reviewer")


class Pool:
    """Service units (connection + platform). A unit whose connection broke is discarded, never reused."""

    def __init__(self, settings, size=8):
        self.settings, self.items = settings, queue.LifoQueue()
        for _ in range(size):
            self.items.put(None)

    @contextlib.contextmanager
    def unit(self):
        try:
            u = self.items.get(timeout=15)
        except queue.Empty:
            raise db.Unavailable("service_busy") from None
        try:
            if u is None or u.conn.closed:
                u = self.build()
            yield u
        finally:
            if u is not None and (u.conn.closed or u.conn.broken):
                u = None
            elif u is not None:
                u.denials.clear()
            self.items.put(u)

    def build(self):
        conn = db.connect(self.settings.database_url, self.settings.lock_timeout_ms)
        try:
            if db.schema_version(conn) != db.SCHEMA_HEAD:
                raise db.Unavailable("schema_not_migrated")
            db.assert_restricted(conn)
            if conn.execute("SELECT 1 FROM qisha_ml.platform_documents WHERE doc_key = 'platform.json'").fetchone() is None:
                raise db.Unavailable("platform_not_initialised")
            return ServicePlatform(conn, self.settings)
        except BaseException:
            conn.close()
            raise

    def close(self):
        while not self.items.empty():
            u = self.items.get_nowait()
            if u is not None:
                u.conn.close()


def _error(request, status, category, code, message, retryable=False):
    cid = getattr(request.state, "correlation_id", "")
    request.state.error_code = code
    return JSONResponse({"error": {"code": code, "category": category, "message": message, "retryable": retryable, "correlation_id": cid}}, status_code=status,
                        headers={"X-Correlation-ID": cid, **({"Retry-After": "2"} if status == 503 else {}), **({"WWW-Authenticate": "Bearer"} if status == 401 else {})})


def create_app(settings=None, pool_size=8):
    settings = settings or svc_config.load()
    if not obs.log.handlers:
        obs.setup()
    verifier, pool, metrics = Verifier(settings), Pool(settings, pool_size), obs.Metrics()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        obs.event("service_started")
        yield
        pool.close()
        obs.event("service_stopped")

    limiter, ready_cache = RateLimiter(settings.rate_limit_per_minute), {}
    errors = {c: {"model": m.ErrorBody} for c in (401, 403, 404, 409, 422, 429, 503)}
    hidden = {"docs_url": None, "redoc_url": None, "openapi_url": None} if settings.environment == "production" else {}
    app = FastAPI(title="QISHA ML service", version=svc_config.SERVICE_VERSION, lifespan=lifespan, **hidden,
                  description="Institutional adaptive learning (QALE) over persisted canonical data. Tenant, principal and roles come only from the bearer token. No cross-tenant learning, "
                              "no automatic activation. With the default serving mode no model built from simulated evidence is ever served.")
    app.state.settings, app.state.pool, app.state.metrics = settings, pool, metrics
    bearer = HTTPBearer(auto_error=False, description="JWT from the institution's identity provider; carries the tenant and roles claims")

    # ---------------------------------------------------------------------------------------------------------------- middleware and errors
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)  # innermost: observe (below) still logs and counts a refusal
    @app.middleware("http")
    async def observe(request: Request, call_next):
        cid = request.headers.get("x-correlation-id", "")
        request.state.correlation_id = cid if bs.SAFE.match(cid) else uuid.uuid4().hex
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as err:  # never leak internals
            obs.event("unhandled_error", correlation_id=request.state.correlation_id, exception_type=type(err).__name__)
            response = _error(request, 500, "internal", "internal_error", "the request failed; see the service log with the correlation id")
        route = getattr(request.scope.get("route"), "path", "unmatched")
        seconds = time.perf_counter() - started
        metrics.observe_request(route, request.method if request.method in ("GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS") else "OTHER", response.status_code, seconds)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        response.headers["Cache-Control"] = "no-store"  # answers hold tenant and learner data
        response.headers["X-Content-Type-Options"] = "nosniff"
        obs.event("request", correlation_id=request.state.correlation_id, operation=route, method=request.method, status=response.status_code, duration_ms=round(seconds * 1000, 1),
                  error_code=getattr(request.state, "error_code", None))
        return response

    @app.exception_handler(Unauthenticated)
    async def on_unauthenticated(request, err):
        return _error(request, 401, "authentication", str(err), "a valid bearer token is required")

    @app.exception_handler(bs.Denied)
    async def on_denied(request, err):
        return _error(request, 403, "authorization", str(err)[:80], "denied")

    @app.exception_handler(bs.Refused)
    async def on_refused(request, err):
        text = str(err)
        if text.startswith("missing:"):
            return _error(request, 404, "not_found", "not_found", "no such resource for this tenant")
        return _error(request, 409, "refused", text.split(":")[0][:80], text[:400])

    @app.exception_handler(db.Unavailable)
    async def on_unavailable(request, err):
        return _error(request, 503, "unavailable", str(err), "temporarily unavailable; retry", True)

    @app.exception_handler(TooManyRequests)
    async def on_too_many(request, err):
        response = _error(request, 429, "rate_limit", str(err), "too many requests; retry later", True)
        response.headers["Retry-After"] = str(err.retry_after)
        return response

    @app.exception_handler(psycopg.DataError)
    async def on_data(request, err):  # for example a NUL character, which the database cannot hold
        return _error(request, 422, "validation", "invalid_request", "a value cannot be processed")

    @app.exception_handler(cs.SchemaError)
    async def on_schema(request, err):  # an identifier or value the canonical schema rejects, outside ingestion; submitted values are not echoed
        return _error(request, 422, "validation", "invalid_request", "a value does not satisfy the canonical schema")

    @app.exception_handler(psycopg.OperationalError)
    async def on_database(request, err):
        return _error(request, 503, "unavailable", "database_error", "temporarily unavailable; retry", True)

    @app.exception_handler(ArtifactError)
    async def on_artifact(request, err):
        return _error(request, 503, "unavailable", str(err), "artifact storage is unavailable", True)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request, err):
        where = sorted({".".join(str(p) for p in e["loc"]) + ":" + e["type"] for e in err.errors()})[:10]  # locations and types only, never submitted values
        return _error(request, 422, "validation", "invalid_request", "; ".join(where))

    @app.exception_handler(HTTPException)
    async def on_http(request, err):
        return _error(request, err.status_code, "http", "http_%d" % err.status_code, str(err.detail))

    # ---------------------------------------------------------------------------------------------------------------- one authenticated operation
    def identity_of(request):
        return verifier.verify(request.headers.get("authorization"))

    def audit(unit, who, tenant, operation, outcome, request):
        unit.conn.execute("INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id) VALUES (%s, %s, %s, %s, %s)",
                          (tenant, who.subject, operation, outcome[:120], request.state.correlation_id))

    def operate(request, tenant_id, fn, atomic=False, audit_as=None):
        """Authenticate, scope the connection to the token's tenant, refuse a different path tenant (audited), run fn(unit, ctx)."""
        who = identity_of(request)
        limiter.check(who.tenant)
        with pool.unit() as unit:
            outcome = "OK"
            known = False
            try:
                with unit.session(who.tenant, atomic=atomic):
                    ctx = unit.context(who.tenant, who.subject, who.roles)
                    known = True
                    with unit._ungated() if audit_as in ("deleteLearnerData", "revokeData") else contextlib.nullcontext():  # these bring a restored database up to date
                        unit._auth(ctx, tenant_id)
                    return fn(unit, ctx)
            except (bs.Refused, bs.Denied) as err:
                outcome = type(err).__name__ + ":" + str(err)
                raise
            except BaseException as err:
                outcome = "ERROR:" + type(err).__name__
                raise
            finally:
                denied = outcome.startswith("Denied")  # a missing permission is always audited, also on operations that are otherwise not
                if (audit_as or denied) and known and not unit.conn.closed and not unit.conn.broken:
                    name = audit_as or getattr(request.scope.get("route"), "operation_id", None) or "unknown_operation"
                    with unit.session(who.tenant):
                        audit(unit, who, who.tenant, name, outcome, request)

    def op(method, suffix, operation_id, role, added=False, **kw):
        extra = {"x-required-role": role, **({"x-added-in": added if isinstance(added, str) else "1.22.0"} if added else {})}
        return app.api_route(BASE + suffix, methods=[method], operation_id=operation_id, openapi_extra=extra, dependencies=[__import__("fastapi").Depends(bearer)], responses=errors,
                             tags=["qale"], **kw)

    def need(ctx, unit, *roles):
        unit._auth(ctx, None, roles)

    # ---------------------------------------------------------------------------------------------------------------- service endpoints (no tenant)
    @app.get("/health", operation_id="health", tags=["service"])
    def health():
        return {"status": "alive"}

    @app.get("/version", operation_id="version", tags=["service"])
    def version():
        return {"service_version": svc_config.SERVICE_VERSION, "schema_version": db.SCHEMA_HEAD, "domain_version": bs.VERSION, "environment": settings.environment,
                "serving_mode": settings.serving_mode, "policy_origin": settings.policy.get("policy_origin")}

    def dependencies():
        out = {"database": "unavailable", "schema": "unknown", "platform": "unknown", "artifacts": "unknown", "worker": "unknown"}
        try:
            with db.connect(settings.database_url, settings.lock_timeout_ms) as conn:
                out["database"] = "ok"
                out["schema"] = "ok" if db.schema_version(conn) == db.SCHEMA_HEAD else "not_migrated"
                if out["schema"] == "ok":
                    try:
                        db.assert_restricted(conn)  # what every request will demand: ready must not say otherwise
                    except db.Unavailable as err:
                        out["database"] = str(err)
                        raise
                    out["platform"] = "ok" if conn.execute("SELECT 1 FROM qisha_ml.platform_documents WHERE doc_key = 'platform.json'").fetchone() else "not_initialised"
                    alive = conn.execute("SELECT count(*) FROM qisha_ml.worker_heartbeats WHERE seen_at > now() - interval '60 seconds'").fetchone()[0]
                    out["worker"] = "ok" if alive else "none_seen"
        except (db.Unavailable, psycopg.Error):
            pass
        try:
            from svc_artifacts import LocalArtifactStore
            out["artifacts"] = "ok" if LocalArtifactStore(settings.artifact_root).writable() else "not_writable"
        except (ArtifactError, bs.Denied):
            out["artifacts"] = "not_writable"
        return out

    def restore_state():
        try:
            with pool.unit() as unit:
                for tenant in sorted({e["tenant"] for e in unit._entries()}):
                    with unit.session(tenant):
                        if unit.fs.read(("tenants", tenant, "identity.json")) is not None and unit.pending(tenant):
                            return "pending"
            return "ok"
        except (db.Unavailable, bs.Refused, psycopg.Error):
            return "unavailable"

    @app.get("/ready", operation_id="ready", tags=["service"])
    def ready():
        cached = ready_cache.get("answer")  # an unauthenticated probe must not cost a database connection every time
        if cached and time.monotonic() - cached[0] < settings.ready_cache_seconds:
            return JSONResponse(cached[1], status_code=cached[2])
        deps = dependencies()
        ok = all(deps[k] == "ok" for k in ("database", "schema", "platform", "artifacts"))
        if ok and os.environ.get("ML_DELETION_LEDGER_FILE"):
            deps["restore_reconciliation"] = restore_state()
            ok = deps["restore_reconciliation"] == "ok"
        ready_cache["answer"] = (time.monotonic(), {"ready": ok, "dependencies": deps}, 200 if ok else 503)
        return JSONResponse(ready_cache["answer"][1], status_code=ready_cache["answer"][2])

    @app.get("/metrics", operation_id="metrics", tags=["service"], response_class=PlainTextResponse)
    def read_metrics(request: Request):
        if settings.metrics_token:
            if not hmac.compare_digest(request.headers.get("authorization", "").encode("utf-8"), ("Bearer " + settings.metrics_token).encode("utf-8")):  # bytes: non-ASCII text raises
                raise Unauthenticated("metrics_token_required")
        elif settings.environment == "production":
            raise bs.Denied("metrics_disabled_without_ML_METRICS_TOKEN")
        gauges = [("qisha_ml_dependency_up", {"dependency": k}, 1.0 if v == "ok" else 0.0) for k, v in dependencies().items()]
        return metrics.render(gauges)

    # ---------------------------------------------------------------------------------------------------------------- configuration and data
    @op("PUT", "/config", "configureInstitution", REQ)
    def configure(tenant_id: str, body: m.InstitutionConfigIn, request: Request):
        return operate(request, tenant_id, lambda u, c: u.configure_institution(c, body.domains, body.objectives, body.prediction_offset_days), True, "configureInstitution")

    @op("GET", "/config", "getInstitutionConfig", ANY)
    def get_config(tenant_id: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.config(c))

    @op("POST", "/records", "ingestRecord", REQ, response_model=m.IngestOut)
    def ingest(tenant_id: str, body: m.RecordIn, request: Request):
        return operate(request, tenant_id, lambda u, c: {"result": u.ingest(c, body.entity, body.record)}, True, "ingestRecord")

    @op("POST", "/record-batches", "ingestRecordBatch", REQ, added=True, response_model=m.BatchOut)
    def ingest_batch(tenant_id: str, body: m.RecordBatchIn, request: Request):
        return operate(request, tenant_id, lambda u, c: {"counts": u.ingest_many(c, [(i.entity, i.record) for i in body.items])}, True, "ingestRecordBatch")

    @op("POST", "/outcomes", "ingestOutcome", REQ, response_model=m.IngestOut)
    def ingest_outcome(tenant_id: str, body: m.OutcomeIn, request: Request):
        return operate(request, tenant_id, lambda u, c: {"result": u.ingest(c, "outcome_event", body.record)}, True, "ingestOutcome")

    @op("GET", "/quarantine", "quarantineSummary", ANY)
    def quarantine(tenant_id: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.quarantine_summary(c))

    @op("GET", "/feature-compatibility", "getFeatureCompatibility", ANY)
    def compatibility(tenant_id: str, request: Request, as_of: float | None = Query(None, allow_inf_nan=False)):
        return operate(request, tenant_id, lambda u, c: u.feature_compatibility(c, as_of))

    @op("GET", "/data-quality", "getDataQuality", ANY, added=True)
    def data_quality(tenant_id: str, request: Request):
        def run(u, c):
            counts = dict(u.conn.execute("SELECT entity, count(*) FROM qisha_ml.canonical_records WHERE tenant_id = %s GROUP BY entity", (c.tenant,)).fetchall())
            coverage = dict(u.conn.execute("SELECT payload::jsonb ->> 'coverage_status', count(*) FROM qisha_ml.canonical_records WHERE tenant_id = %s AND payload::jsonb ? 'coverage_status' GROUP BY 1",
                                           (c.tenant,)).fetchall())
            delay = u.conn.execute("SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY d), percentile_cont(0.95) WITHIN GROUP (ORDER BY d) FROM (SELECT (payload::jsonb ->> 'availability_time')::float8 "
                                   "- (payload::jsonb ->> 'event_time')::float8 AS d FROM qisha_ml.canonical_records WHERE tenant_id = %s AND payload::jsonb ? 'event_time' AND payload::jsonb ? "
                                   "'availability_time') x", (c.tenant,)).fetchone()
            return {"records": counts, "coverage_status": coverage, "quarantined": u.quarantine_summary(c)["quarantined"],
                    "reporting_delay": {"observations": delay[0], "median": delay[1], "p95": delay[2], "unit": "platform time units"},
                    "note": "duplicates are ignored idempotently and reported per request; missing values are reported per feature by the measurement and compatibility operations"}
        return operate(request, tenant_id, run)

    @op("POST", "/measurements", "measure", ANY, added=True)
    def measure(tenant_id: str, body: m.LearnerQuery, request: Request):
        def run(u, c):
            out = u.measure(c, body.learner_id, body.course_id, body.as_of)
            states = {}
            for f in out["features"].values():
                states[f.get("state", "UNKNOWN")] = states.get(f.get("state", "UNKNOWN"), 0) + 1
            return dict(out, coverage_by_state=states)
        return operate(request, tenant_id, run)

    @op("GET", "/skills", "getSkillAnalytics", ANY, added=True)
    def skills(tenant_id: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.skill_measurement(c))

    # ---------------------------------------------------------------------------------------------------------------- datasets and readiness
    @op("POST", "/objectives/{objective}/datasets", "buildDataset", REQ, response_model=m.DatasetOut)
    def build_dataset(tenant_id: str, objective: str, body: m.DatasetIn, request: Request):
        return operate(request, tenant_id, lambda u, c: u.build_dataset(c, objective, body.offset_days, body.label_known_at), True, "buildDataset")

    @op("GET", "/objectives/{objective}/datasets", "listDatasets", ANY)
    def list_datasets(tenant_id: str, objective: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.datasets(c, objective))

    @op("GET", "/datasets/{dataset_id}/readiness", "getDatasetReadiness", ANY)
    def dataset_readiness(tenant_id: str, dataset_id: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.dataset_readiness(c, dataset_id))

    @op("GET", "/objectives/{objective}/readiness", "getObjectiveReadiness", ANY, response_model=m.ReadinessOut)
    def objective_readiness(tenant_id: str, objective: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.readiness(c, objective))

    @op("GET", "/objectives/{objective}/model-availability", "getModelAvailability", ANY, response_model=m.AvailabilityOut)
    def availability(tenant_id: str, objective: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.model_availability(c, objective))

    @op("GET", "/objectives/{objective}/retraining-eligibility", "getRetrainingEligibility", ANY)
    def retraining(tenant_id: str, objective: str, dataset_id: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.retraining_eligibility(c, objective, dataset_id))

    # ---------------------------------------------------------------------------------------------------------------- training jobs
    def check_datasets(u, c, objective, ids):
        for d in ids:
            if u._dataset(c.tenant, d)["manifest"]["objective"] != objective:
                raise bs.Refused("dataset_objective_differs")

    @op("POST", "/objectives/{objective}/training-requests", "requestTraining", REQ, status_code=202, response_model=m.JobOut)
    def request_training(tenant_id: str, objective: str, body: m.TrainingIn, request: Request):
        def run(u, c):
            need(c, u, "institution_requester")
            ob.prediction_objective(objective)
            u._cfg(c.tenant, objective)
            if body.strategy != "AUTO" and body.strategy not in tr.STRATEGIES:
                raise bs.Refused("strategy_unknown")
            check_datasets(u, c, objective, body.dataset_ids)
            payload = dict(body.model_dump(), objective=objective, partition=_numbers(body.partition))
            job, created = jobs.enqueue(u.conn, c.tenant, "train", payload, Identity(c.tenant, c.principal, c.roles), request.state.correlation_id, max_pending=settings.max_queued_jobs)
            return dict(jobs.public(job), replayed=not created)
        return operate(request, tenant_id, run, False, "requestTraining")  # one INSERT: it must not wait for a running job's tenant lock

    @op("POST", "/models/{version}/evaluations", "evaluateCandidate", REQ, added=True, status_code=202, response_model=m.JobOut)
    def evaluate(tenant_id: str, version: str, body: m.EvaluationIn, request: Request):
        def run(u, c):
            need(c, u, "institution_requester")
            rec = u._rec(c.tenant, version)
            if rec["state"] != "EVALUATION_REQUIRED":
                raise bs.Refused("candidate_not_awaiting_evaluation")
            payload = dict(version=version, objective=rec["objective"], dataset_ids=body.dataset_ids, partition=_numbers(body.partition))
            job, created = jobs.enqueue(u.conn, c.tenant, "evaluate", payload, Identity(c.tenant, c.principal, c.roles), request.state.correlation_id, max_pending=settings.max_queued_jobs)
            return dict(jobs.public(job), replayed=not created)
        return operate(request, tenant_id, run, False, "evaluateCandidate")

    def own_job(u, c, job_id):
        job = jobs.get(u.conn, job_id)
        if job is None or job["tenant_id"] != c.tenant:
            raise bs.Refused("missing:job")
        return job

    @op("GET", "/training-requests/{request_id}", "getTrainingStatus", ANY)
    def training_status(tenant_id: str, request_id: str, request: Request):
        def run(u, c):
            if request_id.startswith("J-"):
                return jobs.public(own_job(u, c, request_id))
            return u.training_status(c, request_id)
        return operate(request, tenant_id, run)

    @op("POST", "/training-requests/{request_id}/cancel", "cancelTraining", REQ, added=True, response_model=m.JobOut)
    def cancel(tenant_id: str, request_id: str, request: Request):
        def run(u, c):
            need(c, u, "institution_requester")
            own_job(u, c, request_id)
            return jobs.public(jobs.cancel(u.conn, request_id))
        return operate(request, tenant_id, run, False, "cancelTraining")

    @op("GET", "/experiments", "listExperiments", ANY, added=True)
    def experiments(tenant_id: str, request: Request):
        def run(u, c):
            rows = u.conn.execute("SELECT experiment_id, payload FROM qisha_ml.experiments WHERE tenant_id = %s ORDER BY created_at, experiment_id", (c.tenant,)).fetchall()
            return [dict(json.loads(p), experiment_id=i) for i, p in rows]
        return operate(request, tenant_id, run)

    # ---------------------------------------------------------------------------------------------------------------- model lifecycle
    @op("GET", "/objectives/{objective}/models", "listModelVersions", ANY)
    def list_models(tenant_id: str, objective: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.versions(c, objective))

    @op("GET", "/models/{version}", "getModelVersion", ANY)
    def model_version(tenant_id: str, version: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.model_version(c, version))

    @op("GET", "/models/{version}/comparison", "compareCandidate", ANY)
    def comparison(tenant_id: str, version: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.candidate_comparison(c, version))

    @op("POST", "/models/{version}/review", "reviewModel", REV, response_model=m.ReviewOut)
    def review(tenant_id: str, version: str, body: m.ReviewIn, request: Request):
        return operate(request, tenant_id, lambda u, c: u.review(c, version, body.decision, body.note), True, "reviewModel:" + body.decision)

    @op("POST", "/revocations", "revokeData", REV)
    def revoke(tenant_id: str, body: m.RevocationIn, request: Request):
        return operate(request, tenant_id, lambda u, c: u.revoke(c, body.scope, body.ids, body.reason), True, "revokeData")

    @op("POST", "/retention/deletions", "deleteLearnerData", "platform_reviewer", added="1.23.0")
    def delete_learner_data(tenant_id: str, body: m.DeletionIn, request: Request):
        """Governed deletion of the tenant's learner-level data with a verifiable receipt. The caller (the retention module) decides that the deletion is authorised."""
        return operate(request, tenant_id, lambda u, c: u.delete_learner_data(c, body.category, body.job_id, body.schedule_version_ref), True, "deleteLearnerData")

    @op("GET", "/lifecycle-events", "getLifecycleEvents", ANY)
    def events(tenant_id: str, request: Request):
        return operate(request, tenant_id, lambda u, c: u.lifecycle_events(c))

    # ---------------------------------------------------------------------------------------------------------------- serving and monitoring
    @op("POST", "/objectives/{objective}/predictions", "predict", REQ, response_model=m.PredictionOut)
    def predict(tenant_id: str, objective: str, body: m.LearnerQuery, request: Request):
        def run(u, c):
            out = u.predict(c, objective, body.learner_id, body.course_id, body.as_of)
            pred = out.get("prediction") or {}
            scored = pred.get("score") is not None
            metrics.inc("qisha_ml_predictions_total", result="scored" if scored else "abstained")
            if out.get("at_or_above_threshold"):
                metrics.inc("qisha_ml_alerts_total")
            out["measurement_snapshot_sha256"] = bs.sha(out["measurements"])
            return out
        return operate(request, tenant_id, run)

    @op("GET", "/objectives/{objective}/monitoring", "getMonitoring", "institution_requester or reviewer")
    def monitoring(tenant_id: str, objective: str, request: Request, now: float | None = Query(None, allow_inf_nan=False)):
        def run(u, c):
            out = u.monitor(c, objective, now)
            usage = u.conn.execute("SELECT count(*), avg(score), avg((score >= threshold)::int) FROM qisha_ml.prediction_log WHERE tenant_id = %s AND objective = %s", (c.tenant, objective)).fetchone()
            return dict(out, served_predictions={"count": usage[0], "mean_score": usage[1], "alert_rate": usage[2]})
        return operate(request, tenant_id, run)

    return app


def _numbers(partition):
    """Whole numbers stay integers, so that the same request has the same identity whether it arrives as 295 or 295.0."""
    return {k: int(v) if float(v).is_integer() else v for k, v in partition.model_dump().items()}
