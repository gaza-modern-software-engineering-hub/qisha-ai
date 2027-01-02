-- PR51: the dispatcher names an expired job by its whole key, because an id alone may exist in two
-- institutions, and it claims only the types that its process can perform.
-- Disposable profile only. Requires 055.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
DROP FUNCTION app.claim_next_job(bytea), app.expired_jobs(), app.reap_expired_job(uuid);
-- Lease the job that has been due longest, of the given types or, when none are given, of any type. A
-- process without a handler must leave the job to another one: failing it would end a valid request.
CREATE FUNCTION app.claim_next_job(proof_digest bytea, job_types text[] DEFAULT NULL)
RETURNS TABLE (job_id uuid, heartbeat_seconds double precision)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    due record;
BEGIN
    IF octet_length(proof_digest) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION 'Invalid lease proof' USING ERRCODE = '22023';
    END IF;
    SELECT job.tenant_id, job.id INTO due FROM core.job AS job
    WHERE job.state = 'ready' AND job.type IS NOT NULL AND job.run_after <= clock_timestamp()
      AND (job_types IS NULL OR job.type = ANY (job_types))
    ORDER BY job.run_after LIMIT 1 FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    PERFORM f05_03_private.claim_job(due.tenant_id, due.id, proof_digest);
    RETURN QUERY SELECT due.id, (extract(epoch FROM f05_03_private.lease_duration()) / 3)::double precision;
END;
$$;
CREATE FUNCTION app.expired_jobs() RETURNS TABLE (tenant_id uuid, job_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $$
    SELECT job.tenant_id, job.id FROM core.job AS job
    WHERE job.state = 'leased' AND job.type IS NOT NULL AND job.lease_expires_at <= clock_timestamp()
    ORDER BY job.lease_expires_at
$$;
-- No row means that the job is no longer expired, or that another transaction holds it.
CREATE FUNCTION app.reap_expired_job(job_tenant uuid, expired_job uuid) RETURNS TABLE (outcome text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
BEGIN
    PERFORM 1 FROM core.job AS job
    WHERE (job.tenant_id, job.id) = (job_tenant, expired_job) AND job.state = 'leased' AND job.type IS NOT NULL
      AND job.lease_expires_at <= clock_timestamp()
    FOR UPDATE SKIP LOCKED;
    IF FOUND THEN
        RETURN QUERY SELECT f05_03_private.expire_lease(job_tenant, expired_job);
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION app.claim_next_job(bytea, text[]), app.expired_jobs(), app.reap_expired_job(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.claim_next_job(bytea, text[]), app.expired_jobs(), app.reap_expired_job(uuid, uuid)
    TO qisha_dispatcher;
RESET ROLE;
