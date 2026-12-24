-- W04-05 section 10 (FR-107, NFR-026, NFR-027): bounded job attempts.
-- Disposable L2 only. Requires 008_s1_bl_025_import.sql.
-- An expired lease is one failed attempt. At the bound the job is dead: a dead
-- validation returns the batch to staged, a dead commit leaves commit_failed.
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
    ADD CONSTRAINT job_attempts_check CHECK (attempts >= 0 AND attempts <= max_attempts),
    DROP CONSTRAINT job_state_check,
    ADD CONSTRAINT job_state_check
        CHECK (state IN ('ready', 'leased', 'succeeded', 'cancelled', 'dead')),
    DROP CONSTRAINT job_check,
    ADD CONSTRAINT job_check CHECK (
        (state IN ('ready', 'cancelled', 'dead') AND lease_owner IS NULL AND lease_digest IS NULL
            AND lease_expires_at IS NULL AND completed_xid IS NULL)
        OR (state IN ('leased', 'succeeded') AND lease_epoch > 0 AND lease_owner IS NOT NULL
            AND lease_digest IS NOT NULL AND lease_expires_at IS NOT NULL
            AND ((state = 'succeeded') = (completed_xid IS NOT NULL)))
    ),
    ADD CONSTRAINT job_dead_check CHECK (
        state <> 'dead' OR (attempts = max_attempts AND last_error_code IS NOT NULL));
COMMENT ON COLUMN core.job.max_attempts IS
    'Interpretation: W04-05 section 10 requires a bound but gives no value; 3 is the configured default.';

-- The dispatcher claims ready work and expired leases. An exhausted job commits
-- as dead and grants no lease, so the supplied proof never binds.
CREATE OR REPLACE FUNCTION f05_03_private.claim_job(tenant uuid, job_id uuid, proof_digest bytea) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
    failed integer;
    bound integer;
BEGIN
    SELECT job.attempts + (job.state = 'leased')::integer, job.max_attempts INTO failed, bound
    FROM core.job AS job
    WHERE (job.tenant_id, job.id) = (tenant, job_id)
      AND (job.state = 'ready' OR (job.state = 'leased' AND job.lease_expires_at <= clock_timestamp()))
    FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Job is unavailable' USING ERRCODE = '42501';
    END IF;
    IF failed >= bound THEN
        UPDATE core.job AS job
        SET state = 'dead', attempts = bound, last_error_code = 'lease_expired',
            lease_owner = NULL, lease_digest = NULL, lease_expires_at = NULL
        WHERE (job.tenant_id, job.id) = (tenant, job_id);
        RAISE WARNING 'qisha.job.dead job=% attempts=%', job_id, bound;
        RETURN;
    END IF;
    UPDATE core.job AS job
    SET state = 'leased', attempts = failed, lease_owner = 'qisha_worker', lease_epoch = job.lease_epoch + 1,
        lease_digest = proof_digest, lease_expires_at = clock_timestamp() + interval '12 seconds'
    WHERE (job.tenant_id, job.id) = (tenant, job_id);
END;
$$;

-- These owner policies apply only inside a trigger of a dispatcher session.
CREATE POLICY dead_job_batch_read ON "import".import_batch FOR SELECT TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0
        AND session_user NOT IN ('qisha_app', 'qisha_worker', 'qisha_int001_m01')
        AND (tenant_id, job_id) IN (SELECT j.tenant_id, j.id FROM core.job j WHERE j.state = 'dead'));
CREATE POLICY dead_job_batch_update ON "import".import_batch FOR UPDATE TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0
        AND session_user NOT IN ('qisha_app', 'qisha_worker', 'qisha_int001_m01')
        AND (tenant_id, job_id) IN (SELECT j.tenant_id, j.id FROM core.job j WHERE j.state = 'dead'))
    WITH CHECK (state IN ('staged', 'commit_failed'));
CREATE POLICY dead_job_audit_head ON audit.audit_event FOR SELECT TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0
        AND session_user NOT IN ('qisha_app', 'qisha_worker', 'qisha_int001_m01'));
CREATE POLICY dead_job_audit ON audit.audit_event FOR INSERT TO qisha_f05_03_owner
    WITH CHECK (pg_trigger_depth() > 0
        AND session_user NOT IN ('qisha_app', 'qisha_worker', 'qisha_int001_m01')
        AND resource_type = 'R10' AND outcome = 'failed'
        AND event_type IN ('import.validation_failed', 'import.commit_failed'));

CREATE OR REPLACE FUNCTION "import".guard_change() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    -- A dispatcher session may only close the batch of a job that is dead.
    IF session_user NOT IN ('qisha_app','qisha_worker') AND NEW.version=OLD.version+1
       AND ((OLD.state='validating' AND NEW.state='staged')
            OR (OLD.state='commit_pending' AND NEW.state='commit_failed')) THEN
        PERFORM 1 FROM core.job j
        WHERE (j.tenant_id,j.id)=(OLD.tenant_id,OLD.job_id) AND j.state='dead';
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

CREATE FUNCTION "import".close_dead_job() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE
    batch record;
    event text;
    reason text;
    event_id text := gen_random_uuid()::text;
    previous text;
    detail text;
BEGIN
    -- A cancel holds the batch before the job. NOWAIT lets it win without a
    -- deadlock: this claim rolls back and the next one sees the outcome.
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
    IF NOT FOUND THEN RAISE EXCEPTION 'Dead job was not closed'; END IF;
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
REVOKE ALL ON FUNCTION "import".close_dead_job() FROM PUBLIC;
CREATE TRIGGER job_dead AFTER UPDATE ON core.job FOR EACH ROW
    WHEN (NEW.state='dead' AND OLD.state IS DISTINCT FROM 'dead')
    EXECUTE FUNCTION "import".close_dead_job();
RESET ROLE;
