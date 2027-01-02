-- W04-05 section 10 (FR-107, NFR-026, NFR-027): bounded job attempts.
-- Disposable L2 only. Requires 008_s1_bl_025_import.sql.
-- An expired lease is one failed attempt. The job returns to ready after an
-- exponential backoff, or is dead at the bound. A validation that finally fails
-- returns the batch to staged; a commit that finally fails leaves commit_failed.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
-- Earlier attempts were not recorded, so existing jobs start a fresh bound.
ALTER TABLE core.job
    ADD COLUMN attempts integer NOT NULL DEFAULT 0,
    ADD COLUMN max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
    ADD COLUMN last_error_code text CHECK (last_error_code ~ '^[a-z_]{1,64}$'),
    ADD COLUMN run_after timestamptz NOT NULL DEFAULT clock_timestamp(),
    ADD COLUMN heartbeat_at timestamptz,
    ADD COLUMN leased_at timestamptz,
    ADD CONSTRAINT job_attempts_check CHECK (attempts >= 0 AND attempts <= max_attempts),
    DROP CONSTRAINT job_state_check,
    ADD CONSTRAINT job_state_check
        CHECK (state IN ('ready', 'leased', 'succeeded', 'failed', 'dead', 'cancelled')),
    DROP CONSTRAINT job_check,
    ADD CONSTRAINT job_check CHECK (
        (state IN ('ready', 'failed', 'dead', 'cancelled') AND lease_owner IS NULL AND lease_digest IS NULL
            AND lease_expires_at IS NULL AND completed_xid IS NULL)
        OR (state IN ('leased', 'succeeded') AND lease_epoch > 0 AND lease_owner IS NOT NULL
            AND lease_digest IS NOT NULL AND lease_expires_at IS NOT NULL
            AND ((state = 'succeeded') = (completed_xid IS NOT NULL)))
    ),
    ADD CONSTRAINT job_failure_check CHECK (state NOT IN ('failed', 'dead') OR last_error_code IS NOT NULL),
    ADD CONSTRAINT job_bound_check CHECK (state <> 'dead' OR attempts = max_attempts);
CREATE INDEX job_ready_idx ON core.job (run_after) WHERE state = 'ready';
CREATE INDEX job_lease_idx ON core.job (lease_expires_at) WHERE state = 'leased';
COMMENT ON COLUMN core.job.max_attempts IS
    'Interpretation: W04-05 section 10 requires a bound but gives no value; 3 is the configured default. '
    'The job is dead at the limit, as the W04-02 job row and its attempts <= max_attempts check require. '
    'W04-05 section 10 and W04-09 section 10.4 instead say attempts > max_attempts, which that check forbids.';

CREATE FUNCTION f05_03_private.lease_duration() RETURNS interval
LANGUAGE sql STABLE SET search_path = pg_catalog
AS $$ SELECT interval '12 seconds' $$;
COMMENT ON FUNCTION f05_03_private.lease_duration() IS
    'Interpretation: W04-05 section 10 requires a periodic heartbeat and exponential backoff but gives no values. '
    'This one setting drives all three: the lease, a heartbeat every third of it, and a backoff that starts at it and doubles.';

-- Without this limit the heartbeat of a stuck worker would hold a job for ever.
CREATE FUNCTION f05_03_private.execution_limit() RETURNS interval
LANGUAGE sql STABLE SET search_path = pg_catalog
AS $$ SELECT f05_03_private.lease_duration() * 50 $$;
COMMENT ON FUNCTION f05_03_private.execution_limit() IS
    'Interpretation: the contract gives no maximum execution time; one attempt may renew its lease for 50 lease periods.';

-- One expired lease becomes ready, dead, failed or cancelled. NULL means none applied.
CREATE FUNCTION f05_03_private.expire_lease(tenant uuid, job_id uuid) RETURNS text
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
    expired core.job%ROWTYPE;
    outcome text;
BEGIN
    SELECT * INTO expired FROM core.job AS job
    WHERE (job.tenant_id, job.id) = (tenant, job_id)
      AND job.state = 'leased' AND job.lease_expires_at <= clock_timestamp()
    FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- The worker may have reported why it stopped before it gave up the lease.
    outcome := CASE
        WHEN expired.last_error_code = 'authorization_lost' THEN 'cancelled'
        WHEN expired.last_error_code = 'non_retryable' THEN 'failed'
        WHEN expired.attempts + 1 >= expired.max_attempts THEN 'dead'
        ELSE 'ready' END;
    UPDATE core.job AS job
    SET state = outcome, attempts = expired.attempts + 1,
        last_error_code = coalesce(expired.last_error_code, 'lease_expired'),
        lease_owner = NULL, lease_digest = NULL, lease_expires_at = NULL,
        run_after = clock_timestamp() + f05_03_private.lease_duration() * power(2, least(expired.attempts, 10))
    WHERE (job.tenant_id, job.id) = (tenant, job_id);
    IF outcome = 'dead' THEN
        RAISE WARNING 'qisha.job.dead job=% attempts=%', job_id, expired.max_attempts;
    END IF;
    RETURN outcome;
END;
$$;

-- Lease one named job. The result is 'leased', or the final state of a job whose
-- expired lease could not be retried; no lease is granted then.
DROP FUNCTION f05_03_private.claim_job(uuid, uuid, bytea);
CREATE FUNCTION f05_03_private.claim_job(tenant uuid, job_id uuid, proof_digest bytea) RETURNS text
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
    outcome text := f05_03_private.expire_lease(tenant, job_id);
BEGIN
    IF outcome <> 'ready' THEN
        RETURN outcome;
    END IF;
    PERFORM 1 FROM core.job AS job
    WHERE (job.tenant_id, job.id) = (tenant, job_id) AND job.state = 'ready'
    FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Job is unavailable' USING ERRCODE = '42501';
    END IF;
    UPDATE core.job AS job
    SET state = 'leased', lease_owner = 'qisha_worker', lease_epoch = job.lease_epoch + 1,
        lease_digest = proof_digest, lease_expires_at = clock_timestamp() + f05_03_private.lease_duration(),
        leased_at = clock_timestamp(), heartbeat_at = NULL, last_error_code = NULL
    WHERE (job.tenant_id, job.id) = (tenant, job_id);
    RETURN 'leased';
END;
$$;

-- True for a job that this transaction closed; for any job of the tenant when no
-- job is named. The policies below use it only in a trigger of the dispatcher.
CREATE FUNCTION f05_03_private.job_closed_here(tenant uuid, closed_job uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog
AS $$
    SELECT EXISTS (
        SELECT FROM core.job AS job
        WHERE job.tenant_id = tenant AND (closed_job IS NULL OR job.id = closed_job)
          AND job.state IN ('failed', 'dead', 'cancelled') AND job.xmin = pg_current_xact_id()::xid)
$$;
CREATE POLICY closed_job_batch_read ON "import".import_batch FOR SELECT TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher'
        AND job_id IS NOT NULL AND f05_03_private.job_closed_here(tenant_id, job_id));
CREATE POLICY closed_job_batch_update ON "import".import_batch FOR UPDATE TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher'
        AND job_id IS NOT NULL AND f05_03_private.job_closed_here(tenant_id, job_id))
    WITH CHECK (state IN ('staged', 'commit_failed'));
CREATE POLICY closed_job_audit_head ON audit.audit_event FOR SELECT TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher'
        AND f05_03_private.job_closed_here(tenant_id, NULL));
-- The batch is visible here only through closed_job_batch_read.
CREATE POLICY closed_job_audit ON audit.audit_event FOR INSERT TO qisha_f05_03_owner
    WITH CHECK (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher'
        AND resource_type = 'R10' AND outcome = 'failed'
        AND event_type IN ('import.validation_failed', 'import.commit_failed')
        AND EXISTS (SELECT FROM "import".import_batch b
            WHERE b.tenant_id = audit_event.tenant_id AND b.id::text = audit_event.resource_id));

CREATE OR REPLACE FUNCTION "import".guard_change() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    -- The dispatcher login may only close the batch of a job that finally failed.
    IF session_user='qisha_dispatcher' AND NEW.version=OLD.version+1
       AND ((OLD.state='validating' AND NEW.state='staged')
            OR (OLD.state='commit_pending' AND NEW.state='commit_failed')) THEN
        PERFORM 1 FROM core.job j
        WHERE (j.tenant_id,j.id)=(OLD.tenant_id,OLD.job_id) AND j.state IN ('failed','dead','cancelled');
        IF FOUND THEN RETURN NEW; END IF;
    END IF;
    IF NEW.version<>OLD.version+1 OR NOT (
        (session_user='qisha_app' AND (
            (OLD.state='awaiting_upload' AND NEW.state IN ('staged','rejected')) OR
            (OLD.state IN ('awaiting_upload','staged','validating','validated','commit_failed','validation_failed')
                AND NEW.state='discarded') OR
            (OLD.state IN ('staged','validated','commit_failed','validation_failed') AND NEW.state='validating') OR
            (OLD.state='validated' AND NEW.state='commit_pending')))
        OR (session_user='qisha_worker' AND (
            (OLD.state='validating' AND NEW.state IN ('validated','validation_failed')) OR
            (OLD.state='commit_pending' AND NEW.state IN ('committed','commit_failed'))))
    ) THEN RAISE EXCEPTION 'Invalid import transition' USING ERRCODE='42501'; END IF;
    IF session_user='qisha_app' AND NEW.state IN ('validating','commit_pending') THEN
        SELECT session_id INTO NEW.requested_session
        FROM app.lock_int001_session(current_setting('qisha.import_session_proof', true))
        WHERE user_id=NEW.requested_by AND active_role='MEOfficer';
        IF NEW.requested_session IS NULL THEN
            RAISE EXCEPTION 'Import authority unavailable' USING ERRCODE='42501';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION "import".close_failed_job() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE
    batch record;
    event text;
    reason text;
    event_id text := gen_random_uuid()::text;
    previous text;
    detail text;
BEGIN
    IF session_user<>'qisha_dispatcher' THEN
        RAISE EXCEPTION 'Only the dispatcher closes a job' USING ERRCODE='42501';
    END IF;
    -- A savepoint hides the job from the policies; closing nothing would strand the batch.
    IF NOT f05_03_private.job_closed_here(NEW.tenant_id,NEW.id) THEN
        RAISE EXCEPTION 'Close a job outside any savepoint' USING ERRCODE='0A000';
    END IF;
    -- A cancel holds the batch before the job. NOWAIT lets it win without a
    -- deadlock: this pass rolls back and the next one sees the outcome.
    SELECT b.id,b.state,b.version,b.requested_by INTO batch FROM "import".import_batch b
    WHERE (b.tenant_id,b.job_id)=(NEW.tenant_id,NEW.id)
      AND b.state IN ('validating','commit_pending')
    FOR UPDATE NOWAIT;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF batch.state='validating' THEN
        event := 'import.validation_failed'; reason := 'validation_unavailable';
        -- Earlier results are not current for a batch that is staged again.
        UPDATE "import".import_batch b SET state='staged',version=b.version+1,validation=NULL
        WHERE (b.tenant_id,b.id)=(NEW.tenant_id,batch.id);
    ELSE
        event := 'import.commit_failed'; reason := NEW.last_error_code;
        UPDATE "import".import_batch b SET state='commit_failed',version=b.version+1
        WHERE (b.tenant_id,b.id)=(NEW.tenant_id,batch.id);
    END IF;
    IF NOT FOUND THEN RAISE EXCEPTION 'Failed job was not closed'; END IF;
    -- Same link and lock as the M12 import chain writer (import_chain_hash).
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.tenant_id::text || ':audit',12));
    SELECT e.event_hash INTO previous FROM audit.audit_event e
    WHERE e.tenant_id=NEW.tenant_id AND e.event_hash IS NOT NULL ORDER BY e.chain_seq DESC LIMIT 1;
    previous := coalesce(previous,repeat('0',64));
    detail := format('["%s","%s","%s","%s","%s","failed","%s",["%s"],null]',
        NEW.tenant_id,event_id,event,batch.requested_by,batch.id,reason,batch.version+1);
    INSERT INTO audit.audit_event
        (tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,resource_id,
         action,outcome,reason_code,versions,prev_hash,event_hash)
    VALUES (NEW.tenant_id,event_id,clock_timestamp(),event,batch.requested_by::text,'MEOfficer','R10',
        batch.id::text,event,'failed',reason,ARRAY[(batch.version+1)::text],previous,
        encode(sha256(decode(previous,'hex') || convert_to(detail,'UTF8')),'hex'));
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION "import".close_failed_job() FROM PUBLIC;
-- A cancellation by the requester already moved its batch; it is not a failure.
CREATE TRIGGER job_closed AFTER UPDATE ON core.job FOR EACH ROW
    WHEN (NEW.state IS DISTINCT FROM OLD.state AND (NEW.state IN ('failed','dead')
          OR (NEW.state='cancelled' AND NEW.last_error_code='authorization_lost'
              AND session_user='qisha_dispatcher')))
    EXECUTE FUNCTION "import".close_failed_job();

-- A job can succeed while its batch fails (stale preview, failed validation).
-- Keep that outcome on the job, because the batch may move to a later job.
CREATE FUNCTION "import".record_job_outcome() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
    UPDATE core.job j SET last_error_code=NEW.state WHERE (j.tenant_id,j.id)=(NEW.tenant_id,NEW.job_id);
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION "import".record_job_outcome() FROM PUBLIC;
CREATE TRIGGER job_outcome AFTER UPDATE ON "import".import_batch FOR EACH ROW
    WHEN (session_user='qisha_worker' AND NEW.state IN ('validation_failed','commit_failed'))
    EXECUTE FUNCTION "import".record_job_outcome();
RESET ROLE;
