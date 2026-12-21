-- Disposable L2 only. Requires the roster and committed import profiles.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

CREATE SCHEMA measure AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

ALTER TABLE "import".import_batch ADD UNIQUE (tenant_id, program_id, cohort_id, id);

CREATE TABLE measure.calculation_run (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid NOT NULL,
    roster_version_id uuid NOT NULL,
    id uuid NOT NULL,
    batch_id uuid NOT NULL,
    input_manifest_sha256 text NOT NULL CHECK (input_manifest_sha256 ~ '^[a-f0-9]{64}$'),
    snapshot_payload text NOT NULL,
    result_payload text NOT NULL,
    finished_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    FOREIGN KEY (tenant_id, group_id, roster_version_id)
        REFERENCES core.roster_version (tenant_id, group_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, batch_id)
        REFERENCES "import".import_batch (tenant_id, program_id, cohort_id, id)
);

CREATE TABLE measure.result_status_event (
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    state text NOT NULL CHECK (state = 'stale'),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (tenant_id, run_id, state),
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run (tenant_id, id)
);

ALTER TABLE measure.calculation_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE measure.calculation_run FORCE ROW LEVEL SECURITY;
ALTER TABLE measure.result_status_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE measure.result_status_event FORCE ROW LEVEL SECURITY;

CREATE POLICY internal_calculation_run ON measure.calculation_run
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE POLICY internal_run_status_event ON measure.result_status_event
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);

CREATE FUNCTION measure.reject_history_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Measurement history is append-only';
END $$;
REVOKE ALL ON FUNCTION measure.reject_history_change() FROM PUBLIC;

CREATE TRIGGER protect_calculation_run BEFORE UPDATE OR DELETE ON measure.calculation_run
    FOR EACH ROW EXECUTE FUNCTION measure.reject_history_change();
CREATE TRIGGER protect_result_status BEFORE UPDATE OR DELETE ON measure.result_status_event
    FOR EACH ROW EXECUTE FUNCTION measure.reject_history_change();
RESET ROLE;
