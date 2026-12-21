-- S2-COMPLETE-BL-028 rights/retention lifecycle (disposable only).
-- Periods remain unapproved: proposals may record a period but are
-- never effective, and no automatic deletion is authorized.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
CREATE SCHEMA IF NOT EXISTS gov AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE gov.retention_schedule (
    tenant_id text NOT NULL,
    category text NOT NULL CHECK (category IN (
        'source_record','staging_uncommitted','rejection_receipts',
        'import_diagnostics','idempotency_keys','correction','results',
        'feedback_text','audit','grants','sessions',
        'redaction_review_evidence','recovery_proof_evidence')),
    period interval,
    state text NOT NULL CHECK (state IN ('not_approved','proposed')),
    automatic_deletion boolean NOT NULL CHECK (automatic_deletion = false),
    justification_ref text CHECK (justification_ref IS NULL OR (
        justification_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND justification_ref !~ '^[0-9a-fA-F]{64}$')),
    CHECK (state <> 'proposed' OR justification_ref IS NOT NULL),
    CHECK (state <> 'not_approved' OR period IS NULL),
    CHECK (period IS NULL OR period > interval '0'),
    schedule_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY
);
CREATE TABLE gov.deletion_job (
    tenant_id text NOT NULL,
    job_id text NOT NULL CHECK (job_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND job_id !~ '^[0-9a-fA-F]{64}$'),
    category text NOT NULL CHECK (category IN (
        'source_record','staging_uncommitted','rejection_receipts',
        'import_diagnostics','idempotency_keys','correction','results',
        'feedback_text','audit','grants','sessions',
        'redaction_review_evidence','recovery_proof_evidence')),
    state text NOT NULL CHECK (state IN (
        'pending','running','completed','failed',
        'blocked_no_authorization')),
    PRIMARY KEY (tenant_id, job_id)
);
CREATE FUNCTION gov.canon_identity(value text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN regexp_replace(lower(btrim(value)),
               '^(urn:uuid:)|[{}-]', '', 'g') ~ '^[0-9a-f]{32}$'
        THEN regexp_replace(lower(btrim(value)),
               '^(urn:uuid:)|[{}-]', '', 'g')
        ELSE btrim(value) END
$$;
CREATE TABLE gov.rights_registry_entry (
    tenant_id text NOT NULL,
    entry_id text NOT NULL CHECK (entry_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND entry_id !~ '^[0-9a-fA-F]{64}$'),
    source_ref text NOT NULL CHECK (source_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND source_ref !~ '^[0-9a-fA-F]{64}$'),
    purpose_ref text NOT NULL CHECK (purpose_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND purpose_ref !~ '^[0-9a-fA-F]{64}$'),
    data_level text NOT NULL CHECK (data_level IN ('L1','L2')),
    state text NOT NULL CHECK (state IN ('draft','approved')),
    drafted_by text NOT NULL CHECK (drafted_by ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND drafted_by !~ '^[0-9a-fA-F]{64}$'),
    approved_by text CHECK (approved_by IS NULL OR (approved_by ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND approved_by !~ '^[0-9a-fA-F]{64}$')),
    CHECK ((state = 'draft' AND approved_by IS NULL) OR (state = 'approved' AND approved_by IS NOT NULL
        AND gov.canon_identity(approved_by) <> gov.canon_identity(drafted_by))),
    PRIMARY KEY (tenant_id, entry_id)
);
ALTER TABLE gov.retention_schedule ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.retention_schedule FORCE ROW LEVEL SECURITY;
ALTER TABLE gov.deletion_job ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.deletion_job FORCE ROW LEVEL SECURITY;
ALTER TABLE gov.rights_registry_entry ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.rights_registry_entry FORCE ROW LEVEL SECURITY;
CREATE POLICY retention_tenant ON gov.retention_schedule
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY deletion_tenant ON gov.deletion_job
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY rights_tenant ON gov.rights_registry_entry
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
GRANT USAGE ON SCHEMA gov TO qisha_app;
GRANT SELECT ON gov.retention_schedule TO qisha_app;
GRANT SELECT ON gov.deletion_job TO qisha_app;
GRANT SELECT ON gov.rights_registry_entry TO qisha_app;
