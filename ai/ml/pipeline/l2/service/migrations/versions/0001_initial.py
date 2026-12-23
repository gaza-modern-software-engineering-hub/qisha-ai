"""Service-owned schema: typed document tables, canonical records, jobs, experiments, audit, roles and row-level security.

Every tenant table carries tenant_id (FK to tenants), is FORCE ROW LEVEL SECURITY, and is visible only when app.tenant_id names that tenant. Nothing here touches any other
application's tables: everything lives in schema qisha_ml."""
from alembic import op

revision = "0001"
down_revision = None

# table -> immutable after insert?  (all share: tenant_id, doc_key, payload, payload_sha256)
DOC_TABLES = {"institution_config": False, "rights_records": False, "revocation_records": False, "model_registry": False, "dataset_versions": True, "model_artifacts": True,
              "model_versions": False, "evaluation_decisions": True, "evaluation_reservations": False, "training_requests": False, "lifecycle_events": True, "monitoring_reports": False,
              "update_comparisons": False}
ENTITIES = ("institution", "learner", "program", "course", "cohort", "enrollment", "training_session", "attendance_event", "engagement_event", "assessment", "assessment_submission",
            "skill_assessment", "outcome_event", "feature_snapshot")


def run(*statements):
    for s in statements:
        op.execute(s)


def upgrade():
    run("CREATE SCHEMA IF NOT EXISTS qisha_ml",
        "DO $$ BEGIN CREATE ROLE qisha_app NOLOGIN NOBYPASSRLS; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$",
        "DO $$ BEGIN CREATE ROLE qisha_worker NOLOGIN NOBYPASSRLS; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$",
        "ALTER ROLE qisha_app NOSUPERUSER NOBYPASSRLS", "ALTER ROLE qisha_worker NOSUPERUSER NOBYPASSRLS",
        "CREATE FUNCTION qisha_ml.forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'immutable_record:%', TG_TABLE_NAME USING ERRCODE = 'integrity_constraint_violation'; END $$",
        "CREATE TABLE qisha_ml.platform_documents (doc_key text PRIMARY KEY, payload text NOT NULL, payload_sha256 text NOT NULL)",
        "CREATE TABLE qisha_ml.tenants (tenant_id text PRIMARY KEY CHECK (tenant_id ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$'), payload text NOT NULL, payload_sha256 text NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now())")
    tenant_tables = ["tenants"]
    for t, immutable in DOC_TABLES.items():
        extra = ""
        if t == "model_versions":
            extra = (", objective text GENERATED ALWAYS AS ((payload::jsonb) ->> 'objective') STORED NOT NULL, state text GENERATED ALWAYS AS ((payload::jsonb) ->> 'state') STORED NOT NULL"
                     ", artifact_key text GENERATED ALWAYS AS (doc_key) STORED, FOREIGN KEY (tenant_id, artifact_key) REFERENCES qisha_ml.model_artifacts (tenant_id, doc_key)")
        if t == "evaluation_decisions":
            extra = ", candidate text GENERATED ALWAYS AS ((payload::jsonb) ->> 'candidate') STORED NOT NULL, FOREIGN KEY (tenant_id, candidate) REFERENCES qisha_ml.model_versions (tenant_id, doc_key)"
        if t == "evaluation_reservations":
            extra = ", candidate text GENERATED ALWAYS AS ((payload::jsonb) ->> 'candidate') STORED NOT NULL, FOREIGN KEY (tenant_id, candidate) REFERENCES qisha_ml.model_versions (tenant_id, doc_key)"
        run("CREATE TABLE qisha_ml.%s (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, doc_key text NOT NULL, payload text NOT NULL, payload_sha256 text NOT NULL, "
            "created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, doc_key)%s)" % (t, extra))
        tenant_tables.append(t)
        if immutable:
            # deferred evaluations carry no independent evidence and may be recorded again for the same candidate
            when = "WHEN (OLD.doc_key NOT LIKE '%-deferred') " if t == "evaluation_decisions" else ""
            run("CREATE TRIGGER %s_immutable BEFORE UPDATE OR DELETE ON qisha_ml.%s FOR EACH ROW %sEXECUTE FUNCTION qisha_ml.forbid_change()" % (t, t, when))
    run("CREATE UNIQUE INDEX one_active_model_per_objective ON qisha_ml.model_versions (tenant_id, objective) WHERE state = 'ACTIVE'",
        "CREATE TRIGGER evaluation_reservations_keep BEFORE DELETE ON qisha_ml.evaluation_reservations FOR EACH ROW EXECUTE FUNCTION qisha_ml.forbid_change()",
        "CREATE FUNCTION qisha_ml.reservation_guard() RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE o jsonb := OLD.payload::jsonb; n jsonb := NEW.payload::jsonb; BEGIN "
        "IF (o - 'status' - 'evidence_id') <> (n - 'status' - 'evidence_id') OR o ->> 'status' <> 'RESERVED' THEN "
        "RAISE EXCEPTION 'consumed_reservation_is_final' USING ERRCODE = 'integrity_constraint_violation'; END IF; RETURN NEW; END $$",
        "CREATE TRIGGER evaluation_reservations_final BEFORE UPDATE ON qisha_ml.evaluation_reservations FOR EACH ROW EXECUTE FUNCTION qisha_ml.reservation_guard()",
        "CREATE TABLE qisha_ml.canonical_records (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, entity text NOT NULL CHECK (entity IN (%s)), ingest_key text NOT NULL, "
        "content_sha text NOT NULL, payload text NOT NULL, seq bigserial, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, entity, ingest_key))" % ",".join("'%s'" % e for e in ENTITIES),
        "CREATE INDEX canonical_records_sync ON qisha_ml.canonical_records (tenant_id, seq)",
        "CREATE TRIGGER canonical_records_immutable BEFORE UPDATE OR DELETE ON qisha_ml.canonical_records FOR EACH ROW EXECUTE FUNCTION qisha_ml.forbid_change()",
        "CREATE TABLE qisha_ml.quarantine (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, seq bigserial PRIMARY KEY, entity text NOT NULL, reason text NOT NULL, errors text NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now())",
        "CREATE TABLE qisha_ml.prediction_log (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, objective text NOT NULL, learner_id text NOT NULL, course_id text NOT NULL, "
        "as_of double precision NOT NULL, model_version text NOT NULL, score double precision NOT NULL, threshold double precision NOT NULL, tick double precision NOT NULL, seq bigserial, "
        "PRIMARY KEY (tenant_id, objective, learner_id, course_id, as_of, model_version), FOREIGN KEY (tenant_id, model_version) REFERENCES qisha_ml.model_versions (tenant_id, doc_key))",
        "CREATE TABLE qisha_ml.jobs (job_id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES qisha_ml.tenants, kind text NOT NULL CHECK (kind IN ('train', 'evaluate')), "
        "idempotency_key text NOT NULL, payload text NOT NULL, principal text NOT NULL, roles text NOT NULL, correlation_id text NOT NULL, "
        "state text NOT NULL CHECK (state IN ('QUEUED','VALIDATING','RUNNING','EVALUATING','COMPLETED','FAILED','CANCELLED','RECOVERY_REQUIRED')), "
        "request_id text, attempts int NOT NULL DEFAULT 0, max_attempts int NOT NULL DEFAULT 3, lease_owner text, lease_expires_at timestamptz, failure_reason text, result text, "
        "created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now())",
        # one live or successful job per identical request; failed and cancelled ones may be submitted again
        "CREATE UNIQUE INDEX jobs_idempotent ON qisha_ml.jobs (tenant_id, idempotency_key) WHERE state NOT IN ('FAILED', 'CANCELLED', 'RECOVERY_REQUIRED')",
        "CREATE INDEX jobs_claim ON qisha_ml.jobs (state, created_at)",
        "CREATE TABLE qisha_ml.worker_heartbeats (worker_id text PRIMARY KEY, seen_at timestamptz NOT NULL DEFAULT now())",
        "CREATE TABLE qisha_ml.experiments (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, experiment_id text NOT NULL, job_id text NOT NULL REFERENCES qisha_ml.jobs, "
        "request_id text NOT NULL, model_version text, payload text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, experiment_id))",
        "CREATE TRIGGER experiments_immutable BEFORE UPDATE OR DELETE ON qisha_ml.experiments FOR EACH ROW EXECUTE FUNCTION qisha_ml.forbid_change()",
        "CREATE TABLE qisha_ml.audit_log (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, seq bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), principal text NOT NULL, "
        "operation text NOT NULL, outcome text NOT NULL, correlation_id text NOT NULL, detail text NOT NULL DEFAULT '{}')",
        "CREATE TRIGGER audit_log_immutable BEFORE UPDATE OR DELETE ON qisha_ml.audit_log FOR EACH ROW EXECUTE FUNCTION qisha_ml.forbid_change()")
    tenant_tables += ["canonical_records", "quarantine", "prediction_log", "jobs", "experiments", "audit_log"]
    for t in tenant_tables:
        run("ALTER TABLE qisha_ml.%s ENABLE ROW LEVEL SECURITY" % t, "ALTER TABLE qisha_ml.%s FORCE ROW LEVEL SECURITY" % t,
            "CREATE POLICY %s_tenant ON qisha_ml.%s USING (tenant_id = current_setting('app.tenant_id', true)) WITH CHECK (tenant_id = current_setting('app.tenant_id', true))" % (t, t))
    run("CREATE POLICY jobs_worker ON qisha_ml.jobs TO qisha_worker USING (true) WITH CHECK (true)",  # the worker claims across tenants, then scopes itself to the job's tenant
        "GRANT USAGE ON SCHEMA qisha_ml TO qisha_app, qisha_worker",
        "GRANT SELECT ON qisha_ml.platform_documents, qisha_ml.tenants TO qisha_app",
        "GRANT INSERT, SELECT ON %s TO qisha_app" % ", ".join("qisha_ml." + t for t in [n for n, im in DOC_TABLES.items() if im] + ["canonical_records", "quarantine", "experiments", "audit_log", "prediction_log"]),
        "GRANT INSERT, SELECT, UPDATE ON %s TO qisha_app" % ", ".join("qisha_ml." + t for t in [n for n, im in DOC_TABLES.items() if not im] + ["jobs"]),
        "GRANT UPDATE ON qisha_ml.evaluation_decisions TO qisha_app",  # only the '-deferred' rows pass the trigger
        "GRANT SELECT ON qisha_ml.worker_heartbeats TO qisha_app",
        "GRANT SELECT, INSERT, UPDATE ON qisha_ml.worker_heartbeats TO qisha_worker",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA qisha_ml TO qisha_app",
        "GRANT SELECT ON public.alembic_version TO qisha_app")


def downgrade():
    run("DROP SCHEMA qisha_ml CASCADE",
        "REVOKE ALL ON public.alembic_version FROM qisha_app")
