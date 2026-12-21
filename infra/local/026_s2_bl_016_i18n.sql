-- S2-BL-016 i18n preferences (disposable only).
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
CREATE SCHEMA IF NOT EXISTS ref AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE ref.user_preference (
    tenant_id text NOT NULL,
    user_id text NOT NULL CHECK (user_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND user_id !~ '^[0-9a-fA-F]{64}$'),
    locale text NOT NULL CHECK (locale IN ('ar','en')),
    digits text NOT NULL CHECK (digits IN ('western','arabic_indic')),
    PRIMARY KEY (tenant_id, user_id)
);
ALTER TABLE ref.user_preference ENABLE ROW LEVEL SECURITY;
ALTER TABLE ref.user_preference FORCE ROW LEVEL SECURITY;
CREATE POLICY user_preference_tenant ON ref.user_preference
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
GRANT USAGE ON SCHEMA ref TO qisha_app;
GRANT SELECT, INSERT, UPDATE ON ref.user_preference TO qisha_app;
