"""Governed deletion of learner-level data, with a verifiable receipt (the ML side of a retention-and-rights hook).

One function, qisha_ml.delete_learner_data(tenant, job, schedule), is the ONLY way learner-level rows leave the database. It runs as the NOLOGIN role qisha_deleter (SECURITY DEFINER),
refuses unless the caller's tenant context equals the tenant, deletes canonical records, quarantine rows, prediction log rows and dataset snapshots of that tenant only, checks that
nothing is left, writes a receipt and an audit row, and returns the same receipt on a replay. The immutability trigger lets exactly this role delete exactly those tables; application
and worker logins still cannot delete anything. Authorization (an approved retention schedule, who may ask) is NOT decided here: the caller owns that decision."""
from alembic import op

revision = "0002"
down_revision = "0001"

DELETABLE = ("canonical_records", "quarantine", "prediction_log", "dataset_versions")
ALLOWED_IN_TRIGGER = "('canonical_records', 'dataset_versions')"  # the two tables that carry an immutability trigger and hold learner-level rows


def run(*statements):
    for s in statements:
        op.execute(s)


FUNCTION = """
CREATE FUNCTION qisha_ml.delete_learner_data(p_tenant text, p_job text, p_schedule text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, qisha_ml AS $$
DECLARE
  existing text; n_records bigint; n_quarantine bigint; n_predictions bigint; n_datasets bigint; left_over bigint; body text; ref text;
BEGIN
  IF p_tenant IS NULL OR p_tenant <> coalesce(current_setting('app.tenant_id', true), '') THEN
    RAISE EXCEPTION 'tenant_context_mismatch' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_job IS NULL OR p_job = '' OR p_schedule IS NULL OR p_schedule = '' THEN
    RAISE EXCEPTION 'deletion_request_incomplete' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  SELECT receipt INTO existing FROM qisha_ml.deletion_receipts
   WHERE tenant_id = p_tenant AND category = 'ml.learner_data' AND job_id = p_job AND schedule_version_ref = p_schedule;
  IF FOUND THEN RETURN existing; END IF;
  DELETE FROM qisha_ml.prediction_log WHERE tenant_id = p_tenant;  GET DIAGNOSTICS n_predictions = ROW_COUNT;
  DELETE FROM qisha_ml.quarantine WHERE tenant_id = p_tenant;      GET DIAGNOSTICS n_quarantine = ROW_COUNT;
  DELETE FROM qisha_ml.dataset_versions WHERE tenant_id = p_tenant; GET DIAGNOSTICS n_datasets = ROW_COUNT;
  DELETE FROM qisha_ml.canonical_records WHERE tenant_id = p_tenant; GET DIAGNOSTICS n_records = ROW_COUNT;
  SELECT (SELECT count(*) FROM qisha_ml.canonical_records WHERE tenant_id = p_tenant) + (SELECT count(*) FROM qisha_ml.quarantine WHERE tenant_id = p_tenant)
       + (SELECT count(*) FROM qisha_ml.prediction_log WHERE tenant_id = p_tenant) + (SELECT count(*) FROM qisha_ml.dataset_versions WHERE tenant_id = p_tenant) INTO left_over;
  IF left_over <> 0 THEN RAISE EXCEPTION 'deletion_not_verified' USING ERRCODE = 'integrity_constraint_violation'; END IF;
  ref := 'ml-del-' || encode(sha256(convert_to(p_tenant || '|' || p_job || '|' || p_schedule || '|' || n_records || '|' || n_quarantine || '|' || n_predictions || '|' || n_datasets, 'UTF8')), 'hex');
  body := jsonb_build_object('module_id', 'ml', 'tenant_id', p_tenant, 'category', 'ml.learner_data', 'job_id', p_job, 'schedule_version_ref', p_schedule,
                             'verification_ref', ref, 'deleted', jsonb_build_object('canonical_records', n_records, 'quarantine', n_quarantine, 'prediction_log', n_predictions,
                             'dataset_versions', n_datasets), 'remaining', left_over)::text;
  INSERT INTO qisha_ml.deletion_receipts (tenant_id, category, job_id, schedule_version_ref, receipt) VALUES (p_tenant, 'ml.learner_data', p_job, p_schedule, body);
  INSERT INTO qisha_ml.audit_log (tenant_id, principal, operation, outcome, correlation_id, detail) VALUES (p_tenant, 'retention', 'deleteLearnerData', 'DELETED', p_job, jsonb_build_object('verification_ref', ref)::text);
  RETURN body;
END $$
"""


def upgrade():
    run("DO $$ BEGIN CREATE ROLE qisha_deleter NOLOGIN NOBYPASSRLS; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$",
        "ALTER ROLE qisha_deleter NOSUPERUSER NOBYPASSRLS",
        "CREATE TABLE qisha_ml.deletion_receipts (tenant_id text NOT NULL REFERENCES qisha_ml.tenants, category text NOT NULL, job_id text NOT NULL, schedule_version_ref text NOT NULL, "
        "receipt text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, category, job_id, schedule_version_ref))",
        "CREATE TRIGGER deletion_receipts_immutable BEFORE UPDATE OR DELETE ON qisha_ml.deletion_receipts FOR EACH ROW EXECUTE FUNCTION qisha_ml.forbid_change()",
        "ALTER TABLE qisha_ml.deletion_receipts ENABLE ROW LEVEL SECURITY", "ALTER TABLE qisha_ml.deletion_receipts FORCE ROW LEVEL SECURITY",
        "CREATE POLICY deletion_receipts_tenant ON qisha_ml.deletion_receipts USING (tenant_id = current_setting('app.tenant_id', true)) WITH CHECK (tenant_id = current_setting('app.tenant_id', true))",
        "CREATE OR REPLACE FUNCTION qisha_ml.forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        "IF TG_OP = 'DELETE' AND current_user = 'qisha_deleter' AND TG_TABLE_NAME IN %s THEN RETURN OLD; END IF; "
        "RAISE EXCEPTION 'immutable_record:%%', TG_TABLE_NAME USING ERRCODE = 'integrity_constraint_violation'; END $$" % ALLOWED_IN_TRIGGER,
        "GRANT USAGE ON SCHEMA qisha_ml TO qisha_deleter, qisha_app",
        "GRANT SELECT, DELETE ON %s TO qisha_deleter" % ", ".join("qisha_ml." + t for t in DELETABLE),
        "GRANT SELECT, INSERT ON qisha_ml.deletion_receipts, qisha_ml.audit_log TO qisha_deleter",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA qisha_ml TO qisha_deleter",
        "GRANT SELECT ON qisha_ml.deletion_receipts TO qisha_app")
    for t in DELETABLE + ("deletion_receipts", "audit_log"):
        run("CREATE POLICY %s_deleter ON qisha_ml.%s TO qisha_deleter USING (true) WITH CHECK (true)" % (t, t))
    run(FUNCTION,
        "GRANT CREATE ON SCHEMA qisha_ml TO qisha_deleter",
        "ALTER FUNCTION qisha_ml.delete_learner_data(text, text, text) OWNER TO qisha_deleter",
        "REVOKE CREATE ON SCHEMA qisha_ml FROM qisha_deleter",
        "REVOKE ALL ON FUNCTION qisha_ml.delete_learner_data(text, text, text) FROM PUBLIC",
        "GRANT EXECUTE ON FUNCTION qisha_ml.delete_learner_data(text, text, text) TO qisha_app")


def downgrade():
    run("DROP FUNCTION IF EXISTS qisha_ml.delete_learner_data(text, text, text)")
    for t in DELETABLE + ("audit_log",):
        run("DROP POLICY IF EXISTS %s_deleter ON qisha_ml.%s" % (t, t))
    run("DROP TABLE IF EXISTS qisha_ml.deletion_receipts",
        "CREATE OR REPLACE FUNCTION qisha_ml.forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'immutable_record:%', TG_TABLE_NAME USING ERRCODE = 'integrity_constraint_violation'; END $$",
        "REVOKE ALL ON ALL TABLES IN SCHEMA qisha_ml FROM qisha_deleter",
        "REVOKE ALL ON ALL SEQUENCES IN SCHEMA qisha_ml FROM qisha_deleter",
        "REVOKE ALL ON SCHEMA qisha_ml FROM qisha_deleter")
