-- F05-03 PostgreSQL schema for the disposable L2 exercise. Apply with psql -1.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

-- Role names are reserved for the dedicated local cluster. Existing roles stop setup.
CREATE ROLE qisha_f05_03_owner NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE qisha_app LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE qisha_worker LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

REVOKE CONNECT, TEMPORARY ON DATABASE qisha_f05_03_test FROM PUBLIC;
GRANT CONNECT ON DATABASE qisha_f05_03_test TO qisha_app, qisha_worker;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA core AUTHORIZATION qisha_f05_03_owner;
CREATE SCHEMA app AUTHORIZATION qisha_f05_03_owner;
CREATE SCHEMA f05_03_private AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

CREATE TABLE core.tenant (
    id uuid PRIMARY KEY,
    label text NOT NULL,
    data_level text NOT NULL CHECK (data_level = 'L2 SYNTHETIC')
);

CREATE TABLE core.program (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    program_code text NOT NULL,
    program_version integer NOT NULL CHECK (program_version > 0),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, program_code, program_version)
);

CREATE TABLE core.cohort (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_code text NOT NULL,
    period daterange NOT NULL CHECK (NOT isempty(period)),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, program_id, id),
    UNIQUE (tenant_id, program_id, cohort_code),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program(tenant_id, id)
);

CREATE TABLE core.job (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    state text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready', 'leased', 'succeeded', 'cancelled')),
    lease_epoch bigint NOT NULL DEFAULT 0 CHECK (lease_epoch >= 0),
    lease_owner name,
    lease_digest bytea UNIQUE,
    lease_expires_at timestamptz,
    completed_xid xid8,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, cohort_id) REFERENCES core.cohort(tenant_id, id),
    CHECK (
        (state IN ('ready', 'cancelled') AND lease_owner IS NULL AND lease_digest IS NULL
            AND lease_expires_at IS NULL AND completed_xid IS NULL)
        OR (state IN ('leased', 'succeeded') AND lease_epoch > 0 AND lease_owner IS NOT NULL
            AND lease_digest IS NOT NULL AND lease_expires_at IS NOT NULL
            AND ((state = 'succeeded') = (completed_xid IS NOT NULL)))
    )
);

-- The trusted local issuer owns these records. Runtime roles have no schema access.
CREATE TABLE f05_03_private.session_grant (
    digest bytea PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    login_role name NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);

CREATE TABLE f05_03_private.binding (
    backend_pid integer PRIMARY KEY,
    transaction_id xid8 NOT NULL,
    login_role name NOT NULL,
    tenant_id uuid NOT NULL,
    digest bytea NOT NULL,
    job_id uuid,
    lease_epoch bigint,
    CHECK ((job_id IS NULL) = (lease_epoch IS NULL))
);

ALTER TABLE f05_03_private.session_grant ENABLE ROW LEVEL SECURITY;
ALTER TABLE f05_03_private.session_grant FORCE ROW LEVEL SECURITY;
CREATE POLICY session_issuer ON f05_03_private.session_grant TO qisha_f05_03_owner
    USING (true) WITH CHECK (true);
ALTER TABLE f05_03_private.binding ENABLE ROW LEVEL SECURITY;
ALTER TABLE f05_03_private.binding FORCE ROW LEVEL SECURITY;
CREATE POLICY binding_broker ON f05_03_private.binding TO qisha_f05_03_owner
    USING (true) WITH CHECK (true);

ALTER TABLE core.tenant ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.tenant FORCE ROW LEVEL SECURITY;
ALTER TABLE core.program ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.program FORCE ROW LEVEL SECURITY;
ALTER TABLE core.cohort ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.cohort FORCE ROW LEVEL SECURITY;
ALTER TABLE core.job ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.job FORCE ROW LEVEL SECURITY;

-- The non-login owner mediates the private queue. Runtime roles have separate policies.
CREATE POLICY job_dispatcher ON core.job TO qisha_f05_03_owner USING (true) WITH CHECK (true);

CREATE FUNCTION f05_03_private.save_binding(
    tenant uuid, proof_digest bytea, job uuid DEFAULT NULL, epoch bigint DEFAULT NULL
) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Read committed is required for scoped transactions' USING ERRCODE = '42501';
    END IF;
    INSERT INTO f05_03_private.binding AS previous
        (backend_pid, transaction_id, login_role, tenant_id, digest, job_id, lease_epoch)
    VALUES (pg_backend_pid(), pg_current_xact_id(), session_user, tenant, proof_digest, job, epoch)
    ON CONFLICT (backend_pid) DO UPDATE
        SET transaction_id = excluded.transaction_id, login_role = excluded.login_role,
            tenant_id = excluded.tenant_id, digest = excluded.digest,
            job_id = excluded.job_id, lease_epoch = excluded.lease_epoch
        WHERE previous.transaction_id <> excluded.transaction_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Transaction already has a scope binding' USING ERRCODE = '42501';
    END IF;
END;
$$;

CREATE FUNCTION app.bind_session(proof text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    scope f05_03_private.session_grant%ROWTYPE;
BEGIN
    SELECT * INTO scope FROM f05_03_private.session_grant AS grant_row
    WHERE grant_row.digest = sha256(convert_to(proof, 'UTF8'))
      AND grant_row.login_role = session_user AND grant_row.revoked_at IS NULL
      AND grant_row.expires_at > clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Invalid session authority' USING ERRCODE = '42501';
    END IF;
    PERFORM f05_03_private.save_binding(scope.tenant_id, scope.digest);
END;
$$;

CREATE FUNCTION app.bind_worker_lease(proof text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    lease core.job%ROWTYPE;
BEGIN
    SELECT * INTO lease FROM core.job AS job
    WHERE job.lease_digest = sha256(convert_to(proof, 'UTF8'))
      AND job.lease_owner = session_user AND job.state = 'leased'
      AND job.lease_expires_at > clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Invalid worker authority' USING ERRCODE = '42501';
    END IF;
    PERFORM f05_03_private.save_binding(lease.tenant_id, lease.lease_digest, lease.id, lease.lease_epoch);
END;
$$;

CREATE FUNCTION f05_03_private.current_binding() RETURNS f05_03_private.binding
LANGUAGE sql VOLATILE SET search_path = pg_catalog
AS $$
    SELECT binding.* FROM f05_03_private.binding AS binding
    WHERE binding.backend_pid = pg_backend_pid()
      AND binding.transaction_id = pg_current_xact_id_if_assigned()
      AND binding.login_role = session_user
      AND current_setting('transaction_isolation') = 'read committed';
$$;

CREATE FUNCTION f05_03_private.bound_job() RETURNS core.job
LANGUAGE sql VOLATILE SET search_path = pg_catalog
AS $$
    SELECT job.* FROM f05_03_private.current_binding() AS binding
    JOIN core.job AS job ON (job.tenant_id, job.id) = (binding.tenant_id, binding.job_id)
    WHERE job.lease_epoch = binding.lease_epoch AND job.lease_digest = binding.digest
      AND job.lease_owner = session_user AND job.lease_expires_at > clock_timestamp();
$$;

CREATE FUNCTION app.current_tenant() RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog
AS $$
BEGIN
    IF session_user = 'qisha_worker' THEN
        RETURN (SELECT job.tenant_id FROM f05_03_private.bound_job() AS job WHERE job.state = 'leased');
    END IF;
    RETURN (
        SELECT grant_row.tenant_id FROM f05_03_private.current_binding() AS binding
        JOIN f05_03_private.session_grant AS grant_row
            ON (grant_row.digest, grant_row.tenant_id) = (binding.digest, binding.tenant_id)
        WHERE binding.job_id IS NULL AND grant_row.login_role = session_user
          AND grant_row.revoked_at IS NULL AND grant_row.expires_at > clock_timestamp()
    );
END;
$$;

CREATE FUNCTION app.current_worker_target() RETURNS TABLE (tenant_id uuid, job_id uuid, cohort_id uuid)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog
AS $$
    SELECT job.tenant_id, job.id, job.cohort_id FROM f05_03_private.bound_job() AS job
    WHERE job.state = 'leased';
$$;

CREATE POLICY tenant_app ON core.tenant FOR SELECT TO qisha_app USING (id = app.current_tenant());
CREATE POLICY program_app ON core.program FOR SELECT TO qisha_app USING (tenant_id = app.current_tenant());
CREATE POLICY cohort_app ON core.cohort TO qisha_app
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY cohort_worker ON core.cohort TO qisha_worker
    USING ((tenant_id, id) IN (SELECT tenant_id, cohort_id FROM app.current_worker_target()))
    WITH CHECK ((tenant_id, id) IN (SELECT tenant_id, cohort_id FROM app.current_worker_target()));
CREATE POLICY job_worker ON core.job FOR SELECT TO qisha_worker
    USING ((tenant_id, id) IN (SELECT tenant_id, job_id FROM app.current_worker_target()));

-- The trusted dispatcher serializes claims and rotates the lease epoch on each claim.
CREATE FUNCTION f05_03_private.claim_job(tenant uuid, job_id uuid, proof_digest bytea) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    PERFORM 1 FROM core.job AS job
    WHERE (job.tenant_id, job.id) = (tenant, job_id)
      AND (job.state = 'ready' OR (job.state = 'leased' AND job.lease_expires_at <= clock_timestamp()))
    FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Job is unavailable' USING ERRCODE = '42501';
    END IF;
    UPDATE core.job AS job
    SET state = 'leased', lease_owner = 'qisha_worker', lease_epoch = job.lease_epoch + 1,
        lease_digest = proof_digest, lease_expires_at = clock_timestamp() + interval '12 seconds'
    WHERE (job.tenant_id, job.id) = (tenant, job_id);
END;
$$;

CREATE FUNCTION app.complete_job(job_id uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    scope f05_03_private.binding := f05_03_private.current_binding();
BEGIN
    IF scope.job_id IS DISTINCT FROM job_id OR scope.job_id IS NULL THEN
        RAISE EXCEPTION 'Worker lease lost' USING ERRCODE = '42501';
    END IF;
    -- Acquire the authoritative row lock before checking the wall clock and epoch.
    PERFORM 1 FROM core.job AS job WHERE (job.tenant_id, job.id) = (scope.tenant_id, scope.job_id)
    FOR UPDATE;
    UPDATE core.job AS job SET state = 'succeeded', completed_xid = scope.transaction_id
    WHERE (job.tenant_id, job.id) = (scope.tenant_id, scope.job_id) AND job.state = 'leased'
      AND job.lease_epoch = scope.lease_epoch AND job.lease_digest = scope.digest
      AND job.lease_owner = session_user AND job.lease_expires_at > clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Worker lease lost' USING ERRCODE = '42501';
    END IF;
END;
$$;

CREATE FUNCTION f05_03_private.check_worker_effect() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
BEGIN
    -- A worker cannot publish a cohort effect without completing this job in this transaction.
    IF NOT EXISTS (
        SELECT 1 FROM f05_03_private.bound_job() AS job
        WHERE (job.tenant_id, job.cohort_id) = (NEW.tenant_id, NEW.id)
          AND job.state = 'succeeded' AND job.completed_xid = pg_current_xact_id_if_assigned()
    ) THEN
        RAISE EXCEPTION 'Worker effect requires fenced completion' USING ERRCODE = '42501';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER worker_effect_requires_completion
AFTER UPDATE ON core.cohort DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
WHEN (session_user = 'qisha_worker')
EXECUTE FUNCTION f05_03_private.check_worker_effect();

GRANT USAGE ON SCHEMA core, app TO qisha_app, qisha_worker;
GRANT SELECT ON core.tenant, core.program, core.cohort TO qisha_app;
GRANT UPDATE (tenant_id, program_id, cohort_code) ON core.cohort TO qisha_app;
GRANT SELECT ON core.cohort TO qisha_worker;
GRANT UPDATE (cohort_code) ON core.cohort TO qisha_worker;
GRANT SELECT (id, lease_expires_at) ON core.job TO qisha_worker;
GRANT EXECUTE ON FUNCTION app.bind_session(text), app.current_tenant() TO qisha_app;
GRANT EXECUTE ON FUNCTION app.bind_worker_lease(text), app.complete_job(uuid),
    app.current_tenant(), app.current_worker_target() TO qisha_worker;
RESET ROLE;
