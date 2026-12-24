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

CREATE SCHEMA audit AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
REVOKE ALL ON SCHEMA audit FROM PUBLIC;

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
    request_digest bytea CHECK (octet_length(request_digest) = 32),
    resource_id uuid,
    expires_at timestamptz,
    CHECK ((request_digest IS NULL) = (resource_id IS NULL)
           AND (resource_id IS NULL) = (expires_at IS NULL)),
    UNIQUE NULLS NOT DISTINCT (tenant_id, actor_id, operation, parent_id, key_digest),
    CHECK ((operation = 'P-07') = (parent_id IS NOT NULL))
);

CREATE TABLE audit.program_create_event (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL UNIQUE,
    actor_id text NOT NULL,
    actor_role text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('P-02', 'P-07')),
    event_type text NOT NULL,
    resource_id uuid,
    occurred_at timestamptz NOT NULL,
    policy_version text NOT NULL,
    outcome text NOT NULL,
    reason_code text,
    stream text NOT NULL,
    seq bigint NOT NULL CHECK (seq > 0),
    prev_hash text NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    event_hash text NOT NULL CHECK (event_hash ~ '^[0-9a-f]{64}$'),
    content text NOT NULL,
    detail text NOT NULL,
    PRIMARY KEY (tenant_id, stream, seq),
    CHECK (
        (stream = 'success' AND outcome = 'succeeded' AND resource_id IS NOT NULL
         AND reason_code IS NULL AND (event_type = 'programs.create_replayed'
          OR (operation = 'P-02' AND event_type = 'program.created')
          OR (operation = 'P-07' AND event_type = 'cohort.created')))
        OR (stream = 'denial' AND outcome = 'denied' AND resource_id IS NULL
            AND reason_code IS NOT NULL AND event_type = 'programs.create_denied')
    )
);

CREATE FUNCTION app.reject_program_audit_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Audit events are append-only' USING ERRCODE = '42501';
END;
$$;

CREATE TRIGGER program_audit_immutable BEFORE UPDATE OR DELETE ON audit.program_create_event
    FOR EACH ROW EXECUTE FUNCTION app.reject_program_audit_change();

ALTER TABLE core.program_declared_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.program_declared_version FORCE ROW LEVEL SECURITY;
ALTER TABLE core.program_create_replay ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.program_create_replay FORCE ROW LEVEL SECURITY;
ALTER TABLE audit.program_create_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.program_create_event FORCE ROW LEVEL SECURITY;

CREATE POLICY program_app_create ON core.program FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY program_declared_version_app ON core.program_declared_version FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY program_create_replay_app_select ON core.program_create_replay FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY program_create_replay_app_insert ON core.program_create_replay FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY program_create_event_read ON audit.program_create_event FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY program_create_event_app ON audit.program_create_event FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant());

-- These routines lock only rows visible in the current transaction's tenant.
-- No application UPDATE privilege is needed to hold these row locks.
CREATE POLICY program_owner_lock ON core.program TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant());
CREATE POLICY cohort_owner_lock ON core.cohort TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant());
CREATE POLICY version_owner_lock ON core.program_declared_version TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant());
CREATE POLICY receipt_owner_expiry ON core.program_create_replay TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());

CREATE FUNCTION app.lock_program_create_row(is_cohort boolean, resource uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
BEGIN
    IF is_cohort THEN
        PERFORM 1 FROM core.cohort WHERE (tenant_id, id) = (tenant, resource) FOR SHARE;
    ELSE
        PERFORM 1 FROM core.program WHERE (tenant_id, id) = (tenant, resource) FOR SHARE;
    END IF;
    RETURN FOUND;
END;
$$;

CREATE FUNCTION app.lock_program_create_versions(resource uuid, versions uuid[]) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT count(*) = cardinality(versions) FROM (
        SELECT version_id FROM core.program_declared_version
        WHERE tenant_id = app.current_tenant() AND program_id = resource AND version_id = ANY(versions)
        ORDER BY version_id FOR SHARE
    ) AS evidence;
$$;

CREATE FUNCTION app.lock_program_create_grant() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    PERFORM 1 FROM f05_03_private.current_binding() AS binding
    JOIN f05_03_private.session_grant AS authority
       ON (authority.digest, authority.tenant_id) = (binding.digest, binding.tenant_id)
    WHERE authority.login_role = session_user AND binding.job_id IS NULL
      AND authority.revoked_at IS NULL AND authority.expires_at > clock_timestamp()
    FOR SHARE OF authority;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Invalid session authority' USING ERRCODE = '42501';
    END IF;
END;
$$;

CREATE FUNCTION app.lock_program_create_receipt(
    actor text, action_name text, parent uuid, keyed_digest bytea
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    PERFORM 1 FROM core.program_create_replay
    WHERE tenant_id = app.current_tenant() AND actor_id = actor AND operation = action_name
      AND parent_id IS NOT DISTINCT FROM parent AND key_digest = keyed_digest FOR SHARE;
END;
$$;

CREATE FUNCTION app.expire_program_create_receipt(
    actor text, action_name text, parent uuid, keyed_digest bytea, expected_expiry timestamptz
) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    UPDATE core.program_create_replay SET request_digest = NULL, resource_id = NULL, expires_at = NULL
    WHERE tenant_id = app.current_tenant() AND actor_id = actor AND operation = action_name
      AND parent_id IS NOT DISTINCT FROM parent AND key_digest = keyed_digest
      AND expires_at = expected_expiry AND expires_at <= clock_timestamp();
$$;

CREATE FUNCTION app.check_program_create_cohort() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_user = 'qisha_app' THEN
        PERFORM app.lock_program_create_row(false, NEW.program_id);
        IF NOT EXISTS (SELECT 1 FROM core.program WHERE
                (tenant_id, id, status) = (NEW.tenant_id, NEW.program_id, 'active'))
           OR NOT app.lock_program_create_versions(NEW.program_id, NEW.declared_versions) THEN
            RAISE EXCEPTION 'Invalid cohort evidence' USING ERRCODE = '23503';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER cohort_create_evidence BEFORE INSERT ON core.cohort
    FOR EACH ROW EXECUTE FUNCTION app.check_program_create_cohort();

GRANT INSERT (tenant_id, id, program_code, program_version, title_ar, title_en, purpose, type)
    ON core.program TO qisha_app;
GRANT INSERT (tenant_id, id, program_id, cohort_code, period, declared_versions)
    ON core.cohort TO qisha_app;
REVOKE UPDATE (tenant_id, program_id, cohort_code) ON core.cohort FROM qisha_app;
GRANT SELECT ON core.program_declared_version TO qisha_app;
GRANT SELECT, INSERT ON core.program_create_replay TO qisha_app;
GRANT USAGE ON SCHEMA audit TO qisha_app;
GRANT SELECT, INSERT ON audit.program_create_event TO qisha_app;
GRANT EXECUTE ON FUNCTION app.lock_program_create_row(boolean, uuid),
    app.lock_program_create_versions(uuid, uuid[]), app.lock_program_create_grant(),
    app.lock_program_create_receipt(text, text, uuid, bytea),
    app.expire_program_create_receipt(text, text, uuid, bytea, timestamptz) TO qisha_app;

RESET ROLE;
