-- S4-BL-030 job reliability guards (disposable only).
-- Extends the existing core.job (migration 001) with retry/error
-- semantics. Production backup/restore/performance remain BLOCKED
-- pending institutional authorization.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
SET ROLE qisha_f05_03_owner;
ALTER TABLE core.job
    ADD COLUMN IF NOT EXISTS job_type text CHECK (job_type IS NULL OR
        job_type ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    ADD COLUMN IF NOT EXISTS resource_ref text CHECK (resource_ref IS NULL OR
        (resource_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND resource_ref !~ '^[0-9a-fA-F]{64}$')),
    ADD COLUMN IF NOT EXISTS actor_id text CHECK (actor_id IS NULL OR
        actor_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    ADD COLUMN IF NOT EXISTS idempotency_key text CHECK (idempotency_key IS NULL OR
        idempotency_key ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0
        CHECK (attempts >= 0),
    ADD COLUMN IF NOT EXISTS max_attempts integer NOT NULL DEFAULT 3
        CHECK (max_attempts BETWEEN 1 AND 10),
    ADD COLUMN IF NOT EXISTS last_error_code text CHECK (last_error_code IS NULL OR
        last_error_code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$');
ALTER TABLE core.job DROP CONSTRAINT IF EXISTS job_state_check;
ALTER TABLE core.job DROP CONSTRAINT IF EXISTS job_check;
ALTER TABLE core.job ADD CONSTRAINT job_lease_shape_check CHECK (
    (state IN ('ready','cancelled','failed','dead')
        AND lease_owner IS NULL AND lease_digest IS NULL
        AND lease_expires_at IS NULL AND completed_xid IS NULL)
    OR (state IN ('leased','succeeded') AND lease_epoch > 0
        AND lease_owner IS NOT NULL AND lease_digest IS NOT NULL
        AND lease_expires_at IS NOT NULL
        AND ((state = 'succeeded') = (completed_xid IS NOT NULL))));
ALTER TABLE core.job ADD CONSTRAINT job_state_check CHECK (state IN (
    'ready','leased','succeeded','failed','dead','cancelled'));
ALTER TABLE core.job ADD CONSTRAINT job_dead_attempts_check
    CHECK (state <> 'dead' OR attempts >= max_attempts);
UPDATE core.job SET last_error_code = state
    WHERE state IN ('failed','dead','cancelled')
      AND last_error_code IS NULL;
ALTER TABLE core.job ADD CONSTRAINT job_failure_reason_check
    CHECK (state NOT IN ('failed','dead','cancelled')
        OR last_error_code IS NOT NULL);
CREATE UNIQUE INDEX job_idempotency_grain ON core.job
    (tenant_id, actor_id, job_type, idempotency_key) NULLS NOT DISTINCT
    WHERE idempotency_key IS NOT NULL;
ALTER TABLE core.job ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.job FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS job_tenant ON core.job;
CREATE POLICY job_tenant ON core.job FOR SELECT
    TO qisha_app USING (tenant_id::text = app.current_tenant()::text);
GRANT USAGE ON SCHEMA core TO qisha_app;
GRANT SELECT (tenant_id, id, cohort_id, state, attempts,
    max_attempts, last_error_code, job_type, resource_ref)
    ON core.job TO qisha_app;
