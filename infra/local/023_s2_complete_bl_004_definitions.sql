-- S2-COMPLETE-BL-004 applicability assertions (disposable only).
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
CREATE SCHEMA IF NOT EXISTS defs AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE defs.applicability_assertion (
    tenant_id text NOT NULL,
    scope_ref text NOT NULL CHECK (scope_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND scope_ref !~ '^[0-9a-fA-F]{64}$'),
    target_version text NOT NULL CHECK (target_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    trainee_ref text NOT NULL CHECK (trainee_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND trainee_ref !~ '^[0-9a-fA-F]{64}$'),
    state text NOT NULL CHECK (state IN
        ('valid','missing','invalid','not_applicable')),
    PRIMARY KEY (tenant_id, scope_ref, target_version, trainee_ref)
);
ALTER TABLE defs.applicability_assertion ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.applicability_assertion FORCE ROW LEVEL SECURITY;
CREATE POLICY applicability_tenant ON defs.applicability_assertion
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY applicability_owner ON defs.applicability_assertion
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT USAGE ON SCHEMA defs TO qisha_app;
GRANT SELECT ON defs.applicability_assertion TO qisha_app;
RESET ROLE;
