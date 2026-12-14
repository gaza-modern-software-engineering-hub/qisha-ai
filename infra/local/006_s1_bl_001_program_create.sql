-- S1-BL-001 local L2 creation schema. Apply with psql -1 to the disposable fixture database.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

SET ROLE qisha_f05_03_owner;

-- The P-02 contract has string version labels. Preserve existing numeric labels.
ALTER TABLE core.program
    DROP CONSTRAINT program_program_version_check,
    ALTER COLUMN program_version TYPE text USING program_version::text,
    ADD CHECK (length(program_version) BETWEEN 1 AND 20),
    ADD COLUMN IF NOT EXISTS title_ar text,
    ADD COLUMN IF NOT EXISTS title_en text,
    ADD COLUMN IF NOT EXISTS status text CHECK (status IN ('active', 'archived')),
    ALTER COLUMN status SET DEFAULT 'active',
    ADD COLUMN purpose text,
    ADD COLUMN type text,
    ADD COLUMN version integer NOT NULL DEFAULT 1;
ALTER TABLE core.cohort
    ADD COLUMN declared_versions uuid[] NOT NULL DEFAULT '{}',
    ADD COLUMN version integer NOT NULL DEFAULT 1;

-- Synthetic catalog entries are seeded by the test administrator.
CREATE TABLE core.program_declared_version (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    version_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, program_id, version_id),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program(tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE core.program_create_replay (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id) ON DELETE CASCADE,
    actor_id text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('P-02', 'P-07')),
    parent_id uuid,
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    resource_id uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    UNIQUE NULLS NOT DISTINCT (tenant_id, actor_id, operation, parent_id, key_digest),
    CHECK ((operation = 'P-07') = (parent_id IS NOT NULL))
);

CREATE TABLE core.program_create_event (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id) ON DELETE CASCADE,
    id uuid NOT NULL,
    actor_id text NOT NULL,
    actor_role text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('P-02', 'P-07')),
    event_type text NOT NULL CHECK (
        (operation = 'P-02' AND event_type = 'program.created')
        OR (operation = 'P-07' AND event_type = 'cohort.created')
    ),
    resource_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    policy_version text NOT NULL,
    PRIMARY KEY (tenant_id, id)
);

ALTER TABLE core.program_declared_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.program_declared_version FORCE ROW LEVEL SECURITY;
ALTER TABLE core.program_create_replay ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.program_create_replay FORCE ROW LEVEL SECURITY;
ALTER TABLE core.program_create_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.program_create_event FORCE ROW LEVEL SECURITY;

CREATE POLICY program_app_create ON core.program FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY program_declared_version_app ON core.program_declared_version FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY program_create_replay_app_select ON core.program_create_replay FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY program_create_replay_app_insert ON core.program_create_replay FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY program_create_event_app ON core.program_create_event FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant());

GRANT INSERT (tenant_id, id, program_code, program_version, title_ar, title_en, purpose, type)
    ON core.program TO qisha_app;
GRANT INSERT (tenant_id, id, program_id, cohort_code, period, declared_versions)
    ON core.cohort TO qisha_app;
GRANT SELECT ON core.program_declared_version TO qisha_app;
GRANT SELECT, INSERT ON core.program_create_replay TO qisha_app;
GRANT INSERT ON core.program_create_event TO qisha_app;

RESET ROLE;
