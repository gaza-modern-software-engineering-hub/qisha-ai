-- W04-05 section 10, ADR-009 (NFR-026, NFR-027): dispatcher login, claim, reaper,
-- heartbeat and job status. Disposable L2 only. Requires 054_m05_job_attempt_bound.sql.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
    -- The dispatcher owns nothing and reads no table; it only calls three functions.
    IF to_regrole('qisha_dispatcher') IS NULL THEN
        CREATE ROLE qisha_dispatcher LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
END $$;
GRANT CONNECT ON DATABASE qisha_f05_03_test TO qisha_dispatcher;
SET ROLE qisha_f05_03_owner;
GRANT USAGE ON SCHEMA app TO qisha_dispatcher;

ALTER TABLE core.job ADD COLUMN type text CHECK (type IN ('import.validate', 'import.commit'));
COMMENT ON COLUMN core.job.type IS 'NULL marks a job that no dispatcher may claim.';
-- Label existing jobs where the type follows from the records: the current job of
-- a batch from its state; an older or cancelled job when the batch never requested
-- a commit, or the job was cancelled, which only a validation can be. Else NULL.
CREATE POLICY job_type_batch ON "import".import_batch FOR SELECT TO qisha_f05_03_owner USING (true);
CREATE POLICY job_type_command ON "import".command FOR SELECT TO qisha_f05_03_owner USING (true);
CREATE POLICY job_type_audit ON audit.audit_event FOR SELECT TO qisha_f05_03_owner USING (true);
UPDATE core.job j SET type = CASE WHEN b.state IN ('commit_pending', 'committed', 'commit_failed')
                                  THEN 'import.commit' ELSE 'import.validate' END
FROM "import".import_batch b WHERE (b.tenant_id, b.job_id) = (j.tenant_id, j.id);
UPDATE core.job j SET type = 'import.validate'
FROM "import".command c WHERE (c.tenant_id, c.job_id) = (j.tenant_id, j.id) AND j.type IS NULL
  AND ((j.state = 'cancelled' AND j.last_error_code IS NULL) OR NOT EXISTS (
    SELECT FROM audit.audit_event e WHERE e.tenant_id = c.tenant_id
      AND e.resource_id = c.batch_id::text AND e.event_type = 'import.commit_requested'));
DROP POLICY job_type_batch ON "import".import_batch;
DROP POLICY job_type_command ON "import".command;
DROP POLICY job_type_audit ON audit.audit_event;
GRANT INSERT (type) ON core.job TO qisha_app;
ALTER POLICY enqueue_import ON core.job WITH CHECK (
    tenant_id = app.current_tenant() AND app.import_actor() IS NOT NULL AND state = 'ready' AND type IS NOT NULL);

-- Lease the job that has been due longest. The caller supplies only a digest, so
-- the proof itself reaches the database from the worker login alone.
CREATE FUNCTION app.claim_next_job(proof_digest bytea) RETURNS TABLE (job_id uuid, heartbeat_seconds double precision)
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
    ORDER BY job.run_after LIMIT 1 FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    PERFORM f05_03_private.claim_job(due.tenant_id, due.id, proof_digest);
    RETURN QUERY SELECT due.id, (extract(epoch FROM f05_03_private.lease_duration()) / 3)::double precision;
END;
$$;

-- The dispatcher handles each expired lease in its own transaction, so a locked
-- or failing job never holds back the others.
CREATE FUNCTION app.expired_jobs() RETURNS TABLE (job_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $$
    SELECT job.id FROM core.job AS job
    WHERE job.state = 'leased' AND job.type IS NOT NULL AND job.lease_expires_at <= clock_timestamp()
    ORDER BY job.lease_expires_at
$$;
CREATE FUNCTION app.reap_expired_job(expired_job uuid) RETURNS TABLE (outcome text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    expired record;
BEGIN
    SELECT job.tenant_id, job.id INTO expired FROM core.job AS job
    WHERE job.id = expired_job AND job.state = 'leased' AND job.type IS NOT NULL
      AND job.lease_expires_at <= clock_timestamp()
    LIMIT 1 FOR UPDATE SKIP LOCKED;
    IF FOUND THEN
        RETURN QUERY SELECT f05_03_private.expire_lease(expired.tenant_id, expired.id);
    END IF;
END;
$$;

-- Each claim rotates the digest with the epoch, so a proof names one epoch. Lock
-- the row before reading the clock; a wait must not revive an expired lease.
CREATE FUNCTION f05_03_private.lock_current_lease(proof text) RETURNS core.job
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
    lease core.job%ROWTYPE;
BEGIN
    SELECT * INTO lease FROM core.job AS job
    WHERE job.lease_digest = sha256(convert_to(proof, 'UTF8')) AND job.lease_owner = session_user
      AND job.state = 'leased' FOR UPDATE;
    IF lease.lease_expires_at > clock_timestamp() THEN
        RETURN lease;
    END IF;
    RETURN NULL;
END;
$$;
CREATE FUNCTION app.heartbeat_job(proof text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    lease core.job := f05_03_private.lock_current_lease(proof);
BEGIN
    UPDATE core.job AS job
    SET heartbeat_at = clock_timestamp(),
        lease_expires_at = least(clock_timestamp() + f05_03_private.lease_duration(),
                                 job.leased_at + f05_03_private.execution_limit())
    WHERE (job.tenant_id, job.id, job.lease_epoch) = (lease.tenant_id, lease.id, lease.lease_epoch)
      AND job.leased_at + f05_03_private.execution_limit() > clock_timestamp();
    RETURN FOUND;
END;
$$;
-- The worker states why it stopped and gives up its lease. The reaper closes the
-- job, so a worker login never writes a final state without a fenced completion.
CREATE FUNCTION app.report_job_failure(proof text, code text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    lease core.job := f05_03_private.lock_current_lease(proof);
BEGIN
    IF code IS NULL OR code NOT IN ('non_retryable', 'authorization_lost') THEN
        RAISE EXCEPTION 'Unknown failure code' USING ERRCODE = '22023';
    END IF;
    UPDATE core.job AS job SET last_error_code = code, lease_expires_at = clock_timestamp()
    WHERE (job.tenant_id, job.id, job.lease_epoch) = (lease.tenant_id, lease.id, lease.lease_epoch);
    RETURN FOUND;
END;
$$;

-- API-M-10. An expired lease is reported with its reason, not as work in progress.
CREATE FUNCTION app.import_job_status(job_id uuid)
RETURNS TABLE (type text, state text, attempts integer, max_attempts integer, outcome_code text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $$
    SELECT job.type, job.state, job.attempts, job.max_attempts,
           CASE WHEN job.state = 'leased' AND job.lease_expires_at <= clock_timestamp()
                THEN coalesce(job.last_error_code, 'lease_expired') ELSE job.last_error_code END
    FROM core.job AS job WHERE job.tenant_id = app.current_tenant() AND job.id = import_job_status.job_id
$$;
REVOKE ALL ON FUNCTION app.claim_next_job(bytea), app.expired_jobs(), app.reap_expired_job(uuid), app.heartbeat_job(text),
    app.report_job_failure(text, text), app.import_job_status(uuid),
    f05_03_private.lock_current_lease(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.claim_next_job(bytea), app.expired_jobs(), app.reap_expired_job(uuid) TO qisha_dispatcher;
GRANT EXECUTE ON FUNCTION app.heartbeat_job(text), app.report_job_failure(text, text) TO qisha_worker;
GRANT EXECUTE ON FUNCTION app.import_job_status(uuid) TO qisha_app;
RESET ROLE;
